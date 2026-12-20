"""Shared security, discovery, and runtime helpers for CLI coding harnesses.

Subscription CLI providers (`chatgpt`, `antigravity`, `gemini-cli`, `opencode`,
and future harnesses) run the user's own local coding CLI instead of calling an
API with a key. They share one strict security model:

- Trusted executable lookup only (`~/.local/bin`, `/opt/homebrew/bin`,
  `/usr/local/bin`, optional tool-specific install dirs, then absolute PATH
  entries excluding cwd, or explicit `<harness>_bin` / `FREEFALL_*_BIN`). Every
  candidate and symlink target must pass `trusted_executable`.
- Never installs or downloads a CLI, and never reads, copies, or forwards
  credential files.
- Trimmed child environment (`trimmed_cli_env`): strips API keys so the CLI uses
  only its own subscription state.
- Each turn runs in a fresh `0700` temp directory with `0600` frame files
  (`.png`, or `.jpg` when Pillow is unavailable), timed stdin/stdout/stderr
  handling, redacted `ProviderError` messages, and cleanup in `finally:`.
"""
from __future__ import annotations

import asyncio
import importlib
import os
import shutil
import subprocess
import tempfile
from collections import deque
from dataclasses import dataclass
from glob import glob
from io import BytesIO
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Sequence

from ..redact import redact_provider_text
from .base import Frame, Message, ProviderError, StreamTiming, ToolSpec

# Groups whose members can already act as root (macOS): a folder they may write
# to is as trusted as a root-owned one. Homebrew's /opt/homebrew/bin is admin-writable.
TRUSTED_GIDS = frozenset({0, 80})  # wheel, admin
SYSTEM_PATH: tuple[str, ...] = ("/usr/bin", "/bin", "/usr/sbin", "/sbin")

DEFAULT_ENV_KEEP = frozenset({
    "HOME",
    "USER",
    "LOGNAME",
    "SHELL",
    "TMPDIR",
    "LANG",
    "TERM",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "HTTPS_PROXY",
    "HTTP_PROXY",
    "NO_PROXY",
    "ALL_PROXY",
    "https_proxy",
    "http_proxy",
    "no_proxy",
    "all_proxy",
    "__CF_USER_TEXT_ENCODING",
})

DEFAULT_STDERR_REASONS: tuple[tuple[str, str], ...] = (
    ("not signed in", "not signed in"),
    ("not logged in", "not signed in"),
    ("unauthenticated", "not signed in"),
    ("quota reached", "quota reached"),
    ("resource_exhausted", "quota reached"),
    ("rate limit", "rate limit exceeded"),
    ("timed out", "timed out"),
    ("timeout", "timed out"),
    ("permission denied", "permission denied"),
)

BUILTIN_HARNESS_MODULES: tuple[str, ...] = (
    "chatgpt",
    "antigravity",
    "gemini_cli",
    "opencode",
)


# ------------------------------------------------------------ ownership & lookup
def ownership_issue(display_name: str = "CLI") -> str | None:
    """Windows needs a native ownership check before we can trust a CLI."""
    if not hasattr(os, "getuid"):
        return (
            f"Freefall could not find a trusted {display_name} because file ownership checks "
            "are unavailable on this platform. Choose another provider."
        )
    return None


def safe_owner(path: Path) -> bool:
    """Owned by root or this user, not writable by others (or a non-wheel/admin group)."""
    if ownership_issue():
        return False
    try:
        st = path.stat()
    except OSError:
        return False
    if st.st_uid not in (0, os.getuid()) or st.st_mode & 0o002:
        return False
    return not (st.st_mode & 0o020) or st.st_gid in TRUSTED_GIDS


def trusted_executable(path: str | Path) -> str | None:
    """`path` itself (absolute, unresolved) when it is an executable file that
    nobody but root, admins, or this user can replace: the file, its folder,
    and the file and folder a symlink points to. Else None."""
    p = Path(path)
    if not p.is_absolute():
        return None
    try:
        real = p.resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    if not real.is_file() or not os.access(real, os.X_OK):
        return None
    if all(safe_owner(x) for x in {p.parent, real, real.parent}):
        return str(p)
    return None


def path_dirs(env: dict[str, str]) -> list[str]:
    """PATH folders that may be searched: absolute only, never empty, relative, or cwd."""
    try:
        cwd = os.path.realpath(os.getcwd())
    except OSError:
        cwd = None
    out: list[str] = []
    for entry in env.get("PATH", "").split(os.pathsep):
        if not entry or not os.path.isabs(entry) or os.path.realpath(entry) == cwd:
            continue
        out.append(entry)
    return out


def node_candidate_dirs(home: Path) -> list[str]:
    """Common install folders for Node/Bun/Volta/Cargo/nvm-installed CLIs."""
    dirs = [
        str(home / ".npm-global/bin"),
        str(home / ".bun/bin"),
        str(home / ".volta/bin"),
        str(home / ".cargo/bin"),
    ]
    dirs += sorted(glob(str(home / ".nvm/versions/node/*/bin")), reverse=True)
    return dirs


def candidate_dirs(home: Path, extra_dirs: Sequence[str] = ()) -> list[str]:
    """Standard install folders searched before PATH, plus optional `extra_dirs`."""
    dirs: list[str] = []
    for folder in (
        str(home / ".local/bin"),
        "/opt/homebrew/bin",
        "/usr/local/bin",
        *extra_dirs,
    ):
        if folder and folder not in dirs:
            dirs.append(folder)
    return dirs


def find_cli_binary(
    binary: str,
    explicit_path: str = "",
    env_var: str = "",
    extra_dirs: Sequence[str] = (),
    *,
    config: Any = None,
    config_attr: str = "",
    env: dict[str, str] | None = None,
    home: Path | None = None,
) -> str | None:
    """Absolute path to a trusted user-installed CLI binary, or None.

    An explicit path (passed directly, from `config.<config_attr>`, or from
    `env[env_var]`) must be absolute and pass `trusted_executable`; nothing else
    is tried when an explicit path is set. Otherwise standard candidate folders
    are checked before absolute PATH folders (excluding cwd).
    """
    if ownership_issue():
        return None
    env = os.environ if env is None else env
    explicit = (
        explicit_path
        or (getattr(config, config_attr, "") if config is not None and config_attr else "")
        or (env.get(env_var, "") if env_var else "")
        or ""
    ).strip()
    if explicit:
        p = os.path.expanduser(explicit)
        return trusted_executable(p) if os.path.isabs(p) else None
    seen: set[str] = set()
    resolved_home = home or Path.home()
    for folder in [*candidate_dirs(resolved_home, extra_dirs), *path_dirs(env)]:
        if folder in seen or not safe_owner(Path(folder)):
            continue
        seen.add(folder)
        found = trusted_executable(os.path.join(folder, binary))
        if found:
            return found
    return None


def trimmed_cli_env(
    binary_path: str = "",
    *,
    extra_keep: Sequence[str] | set[str] | frozenset[str] = (),
    env: dict[str, str] | None = None,
    home: Path | None = None,
    extra_dirs: Sequence[str] = (),
) -> dict[str, str]:
    """A trimmed environment for a CLI harness: no API keys, trusted PATH only."""
    env = os.environ if env is None else env
    keep = DEFAULT_ENV_KEEP | frozenset(extra_keep)
    out = {k: v for k, v in env.items() if k in keep or k.startswith("LC_")}
    folders: list[str] = []
    if binary_path:
        folders.extend([
            os.path.dirname(binary_path),
            os.path.dirname(os.path.realpath(binary_path)),
        ])
    folders.extend(candidate_dirs(home or Path.home(), extra_dirs))
    folders.extend(SYSTEM_PATH)
    path: list[str] = []
    for folder in folders:
        if folder and folder not in path and os.path.isdir(folder) and safe_owner(Path(folder)):
            path.append(folder)
    out["PATH"] = os.pathsep.join(path)
    return out


def run_cli_check(
    argv: list[str],
    *,
    timeout: float = 15.0,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess | None:
    """Run a CLI check command with a trimmed environment and home cwd."""
    try:
        return subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            env=trimmed_cli_env(argv[0]) if env is None else env,
            cwd=str(Path.home()),
        )
    except (OSError, subprocess.SubprocessError):
        return None


def cli_login_status(
    binary_path: str,
    status_args: Sequence[str],
    *,
    timeout_s: float = 15.0,
    classify: Callable[[Any], str] | None = None,
    env: dict[str, str] | None = None,
    run: Callable[..., Any] | None = None,
) -> str:
    """Check a CLI's sign-in state without exposing raw output or credentials.

    Returns a category such as `'signed-in'`, `'signed-out'`, or `'unknown'`.
    When `status_args` is empty, returns `'unknown'` without running the CLI.
    """
    if not status_args:
        return "unknown"
    argv = [binary_path, *status_args]
    if run is not None:
        r = run(argv)
    else:
        r = run_cli_check(argv, timeout=timeout_s, env=env)
    if r is None:
        return "unknown"
    if classify is not None:
        return classify(r)
    return "signed-in" if r.returncode == 0 else "signed-out"


# ----------------------------------------------------------- frames & prompts
def frame_to_png(frame: Frame) -> tuple[bytes, str]:
    """Convert a Frame's image bytes to PNG; return `(bytes, extension)`.

    When Pillow is unavailable or cannot decode the frame, keep the raw bytes
    with a `.jpg` extension so raw JPEG bytes are never written to a `.png` file.
    """
    if frame.jpeg.startswith(b"\x89PNG\r\n\x1a\n"):
        return frame.jpeg, ".png"
    try:
        from PIL import Image

        with Image.open(BytesIO(frame.jpeg)) as im:
            buf = BytesIO()
            im.save(buf, format="PNG")
            return buf.getvalue(), ".png"
    except Exception:
        return frame.jpeg, ".jpg"


def write_turn_frames(frames: Sequence[Frame], tmpdir: str) -> list[str]:
    """Write frames as `0600` `.png`/`.jpg` files inside `tmpdir`."""
    paths: list[str] = []
    for idx, frame in enumerate(frames, 1):
        data, ext = frame_to_png(frame)
        path = os.path.join(tmpdir, f"frame_{idx}{ext}")
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        paths.append(path)
    return paths


def build_cli_prompt(messages: Sequence[Message], image_paths: Sequence[str] = ()) -> str:
    """Combine system/conversation messages and temp image paths into one prompt."""
    parts: list[str] = []
    system = "\n\n".join(m.content for m in messages if m.role == "system" and m.content)
    if system:
        parts.append(system)
    convo = [m for m in messages if m.role != "system" and m.content]
    if len(convo) == 1:
        parts.append(convo[0].content)
    elif convo:
        parts.append("\n\n".join(f"[{m.role}]\n{m.content}" for m in convo))
    if image_paths:
        listing = "\n".join(f"- {p}" for p in image_paths)
        parts.append(f"Current screenshot image file(s) (inspect these before replying):\n{listing}")
    return "\n\n".join(parts) or "Look at the screen and choose the next commands."


# --------------------------------------------------------- NDJSON & error utils
def event_name(ev: dict[str, Any]) -> str:
    return str(ev.get("event") or ev.get("type") or "").lower()


def safe_error_message(err: Any) -> str:
    """Extract a redacted error message without falling back to `str(dict)`."""
    if isinstance(err, dict):
        msg = err.get("message") or err.get("short_error") or err.get("detail") or err.get("code")
        if not msg and isinstance(err.get("data"), dict):
            msg = err["data"].get("message") or err["data"].get("detail")
        return redact_provider_text(str(msg))[:300] if msg else "unknown error"
    if err:
        return redact_provider_text(str(err))[:300]
    return "unknown error"


def summarize_stderr(
    err_lines: Sequence[str],
    rc: int,
    reasons: Sequence[tuple[str, str]] = DEFAULT_STDERR_REASONS,
) -> str:
    """Reduce stderr lines to a short safe reason without leaking raw stderr."""
    joined = "\n".join(err_lines).lower()
    for needle, label in reasons:
        if needle in joined:
            return label
    return f"exit code {rc}"


def extract_usage(ev: dict[str, Any], timing: StreamTiming) -> None:
    """Extract input/output token counts from common CLI NDJSON shapes."""
    usage = ev.get("usage")
    if not isinstance(usage, dict):
        usage = ev.get("stats")
    if not isinstance(usage, dict):
        result = ev.get("result")
        if isinstance(result, dict):
            usage = result.get("usage") or result.get("stats")
    if not isinstance(usage, dict):
        part = ev.get("part")
        if isinstance(part, dict) and isinstance(part.get("tokens"), dict):
            usage = part["tokens"]
    if not isinstance(usage, dict):
        return
    inp = usage.get("input_tokens", usage.get("inputTokens", usage.get("prompt_tokens", usage.get("input"))))
    out = usage.get("output_tokens", usage.get("outputTokens", usage.get("completion_tokens", usage.get("output"))))
    if isinstance(inp, int):
        timing.input_tokens = inp
    if isinstance(out, int):
        timing.output_tokens = out


def _default_coordinate_space(model: str) -> str:
    return "norm1000" if (not model or "gemini" in model.lower()) else "pixels"


# ----------------------------------------------------------- spec & provider
@dataclass(frozen=True)
class CLIHarnessSpec:
    """Declarative description of a user-installed coding CLI harness."""

    id: str
    display_name: str
    aliases: tuple[str, ...]
    binary: str
    config_attr: str
    env_var: str
    status_args: tuple[str, ...] = ()
    login_args: tuple[str, ...] = ()
    default_model: str = "default"
    requires_model: bool = False
    install_hint: str = ""
    sign_in_hint: str = ""
    company: str = ""
    build_argv: Callable[..., list[str]] | None = None
    build_stdin: Callable[[str], str] | None = None
    extract_text: Callable[[dict[str, Any]], str] | None = None
    extract_result: Callable[[dict[str, Any]], str] | None = None
    extract_error: Callable[[dict[str, Any]], str | None] | None = None
    extract_usage: Callable[[dict[str, Any], StreamTiming], None] | None = extract_usage
    coordinate_space_for_model: Callable[[str], str] = _default_coordinate_space
    # Optional extensions
    env_keep: tuple[str, ...] = ()
    extra_dirs: Callable[[Path], Sequence[str]] | None = None
    classify_login: Callable[[Any], str] | None = None
    extract_raw_error_line: Callable[[str], str | None] | None = None
    summarize_stderr_fn: Callable[[Sequence[str], int], str] | None = None
    doctor_label: str = ""
    doctor_always: bool = False
    doctor_status_words: dict[str, str] | None = None
    uses_generic_provider: bool = True

    def extra_dirs_for(self, home: Path) -> Sequence[str]:
        return self.extra_dirs(home) if self.extra_dirs is not None else ()

    def find_binary(
        self,
        config: Any = None,
        env: dict[str, str] | None = None,
        home: Path | None = None,
    ) -> str | None:
        resolved_home = home or Path.home()
        return find_cli_binary(
            self.binary,
            env_var=self.env_var,
            extra_dirs=self.extra_dirs_for(resolved_home),
            config=config,
            config_attr=self.config_attr,
            env=env,
            home=resolved_home,
        )

    def child_env(
        self,
        binary_path: str,
        env: dict[str, str] | None = None,
        home: Path | None = None,
    ) -> dict[str, str]:
        resolved_home = home or Path.home()
        return trimmed_cli_env(
            binary_path,
            extra_keep=self.env_keep,
            env=env,
            home=resolved_home,
            extra_dirs=self.extra_dirs_for(resolved_home),
        )

    def login_status(
        self,
        binary_path: str,
        run: Callable[..., Any] | None = None,
        *,
        timeout_s: float = 5.0,
    ) -> str:
        return cli_login_status(
            binary_path,
            self.status_args,
            timeout_s=timeout_s,
            classify=self.classify_login,
            env=self.child_env(binary_path) if run is None else None,
            run=run,
        )


class CLIHarnessProvider:
    """Generic streaming Provider driven by a `CLIHarnessSpec`."""

    supports_images = True
    supports_audio_in = False

    def __init__(
        self,
        spec: CLIHarnessSpec,
        model: str = "",
        *,
        binary_path: str | None = None,
        turn_timeout_s: float = 120.0,
    ):
        self.spec = spec
        self.model = "" if model in ("", "default") else model
        self.name = f"{spec.id}:{self.model or spec.default_model or 'default'}"
        self.binary_path = binary_path
        self.turn_timeout_s = turn_timeout_s
        self.coordinate_space = spec.coordinate_space_for_model(self.model)
        self.timing = StreamTiming()

    def _build_argv(
        self,
        binary: str,
        *,
        prompt: str = "",
        add_dirs: Sequence[str] = (),
        image_paths: Sequence[str] = (),
    ) -> list[str]:
        if self.spec.build_argv is None:
            raise ProviderError(f"{self.spec.display_name} harness does not define build_argv")
        import inspect

        params = inspect.signature(self.spec.build_argv).parameters
        kwargs: dict[str, Any] = {
            "model": self.model,
            "prompt": prompt,
            "add_dirs": add_dirs,
            "turn_timeout_s": self.turn_timeout_s,
        }
        if "image_paths" in params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
            kwargs["image_paths"] = image_paths
        return self.spec.build_argv(binary, **kwargs)

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        spec = self.spec
        self.timing = StreamTiming()
        if not self.binary_path:
            raise ProviderError(ownership_issue(spec.display_name) or spec.install_hint)

        tmpdir = tempfile.mkdtemp(prefix=f"freefall-{spec.id}-")
        os.chmod(tmpdir, 0o700)
        proc: asyncio.subprocess.Process | None = None
        err_lines: deque[str] = deque(maxlen=20)
        err_task: asyncio.Task | None = None
        try:
            image_paths = write_turn_frames(images, tmpdir)
            prompt = build_cli_prompt(messages, image_paths)
            argv = self._build_argv(
                self.binary_path,
                prompt=prompt,
                add_dirs=(tmpdir,) if image_paths else (),
                image_paths=image_paths,
            )
            try:
                proc = await asyncio.create_subprocess_exec(
                    *argv,
                    cwd=tmpdir,
                    env=spec.child_env(self.binary_path),
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    limit=16 * 1024 * 1024,
                )
            except OSError as exc:
                raise ProviderError(
                    f"could not start the {spec.display_name} CLI ({exc.strerror or exc})"
                ) from exc

            async def _drain_stderr() -> None:
                assert proc and proc.stderr
                while True:
                    try:
                        raw = await proc.stderr.readline()
                    except (ValueError, asyncio.LimitOverrunError):
                        break
                    if not raw:
                        break
                    err_lines.append(raw.decode("utf-8", "replace").rstrip())

            err_task = asyncio.create_task(_drain_stderr())

            # Deliver prompt over stdin when configured so it stays out of argv.
            assert proc.stdin is not None
            try:
                if spec.build_stdin is not None:
                    payload = spec.build_stdin(prompt)
                    proc.stdin.write(payload.encode("utf-8"))
                    async with asyncio.timeout(10):
                        await proc.stdin.drain()
            except (BrokenPipeError, ConnectionResetError, OSError, TimeoutError):
                pass
            finally:
                try:
                    proc.stdin.close()
                except OSError:
                    pass

            self.timing.mark_headers()

            assert proc.stdout is not None
            yielded = False
            final_response = ""
            deadline = asyncio.get_running_loop().time() + self.turn_timeout_s
            while True:
                if deadline - asyncio.get_running_loop().time() <= 0:
                    raise TimeoutError
                async with asyncio.timeout_at(deadline):
                    try:
                        raw = await proc.stdout.readline()
                    except (ValueError, asyncio.LimitOverrunError) as exc:
                        raise ProviderError(
                            f"{spec.display_name} CLI emitted an oversized output line"
                        ) from exc
                if not raw:
                    break
                line = raw.decode("utf-8", "replace").strip()
                if not line:
                    continue
                if spec.extract_raw_error_line is not None and not line.startswith("{"):
                    if raw_err := spec.extract_raw_error_line(line):
                        raise ProviderError(f"{spec.display_name} error: {raw_err}")
                try:
                    ev = json_loads(line)
                except ValueError:
                    continue
                if not isinstance(ev, dict):
                    continue
                if spec.extract_usage is not None:
                    spec.extract_usage(ev, self.timing)
                if spec.extract_error is not None:
                    if err_msg := spec.extract_error(ev):
                        raise ProviderError(f"{spec.display_name} error: {err_msg}")
                if spec.extract_text is not None:
                    chunk = spec.extract_text(ev)
                    if chunk:
                        self.timing.mark_token()
                        yielded = True
                        yield chunk
                if spec.extract_result is not None:
                    resp = spec.extract_result(ev)
                    if resp:
                        final_response = resp

            try:
                async with asyncio.timeout(5):
                    rc = await proc.wait()
            except TimeoutError as exc:
                raise ProviderError(f"{spec.display_name} CLI did not exit after closing output") from exc
            if err_task:
                try:
                    async with asyncio.timeout(5):
                        await asyncio.gather(err_task, return_exceptions=True)
                except TimeoutError:
                    err_task.cancel()

            if rc != 0:
                if spec.summarize_stderr_fn is not None:
                    detail = spec.summarize_stderr_fn(list(err_lines), rc)
                else:
                    detail = summarize_stderr(list(err_lines), rc)
                raise ProviderError(f"{spec.display_name} CLI failed: {detail}")

            if not yielded and final_response:
                self.timing.mark_token()
                yielded = True
                yield final_response

            if not yielded:
                raise ProviderError(f"{spec.display_name} CLI returned no output")
        except TimeoutError as exc:
            raise ProviderError(
                f"the {spec.display_name} turn took longer than {self.turn_timeout_s:.0f} s"
            ) from exc
        finally:
            if err_task and not err_task.done():
                err_task.cancel()
                await asyncio.gather(err_task, return_exceptions=True)
            if proc is not None and proc.returncode is None:
                try:
                    proc.terminate()
                    async with asyncio.timeout(2):
                        await proc.wait()
                except (TimeoutError, ProcessLookupError, OSError):
                    try:
                        proc.kill()
                        async with asyncio.timeout(2):
                            await proc.wait()
                    except (TimeoutError, ProcessLookupError, OSError):
                        pass
            shutil.rmtree(tmpdir, ignore_errors=True)
            self.timing.mark_done()


def json_loads(line: str) -> Any:
    import json

    return json.loads(line)


# ------------------------------------------------------------------ registry
_REGISTRY: list[CLIHarnessSpec] = []
HARNESS_SPECS: tuple[CLIHarnessSpec, ...] = ()
_BUILTINS_LOADED = False


def register_harness(spec: CLIHarnessSpec) -> CLIHarnessSpec:
    """Register (or replace by id) a `CLIHarnessSpec` in the central registry."""
    global HARNESS_SPECS
    for i, existing in enumerate(_REGISTRY):
        if existing.id == spec.id:
            _REGISTRY[i] = spec
            HARNESS_SPECS = tuple(_REGISTRY)
            return spec
    _REGISTRY.append(spec)
    HARNESS_SPECS = tuple(_REGISTRY)
    return spec


def _ensure_builtins() -> None:
    global _BUILTINS_LOADED
    if _BUILTINS_LOADED:
        return
    _BUILTINS_LOADED = True
    pkg = __name__.rsplit(".", 1)[0]
    for mod in BUILTIN_HARNESS_MODULES:
        importlib.import_module(f"{pkg}.{mod}")


def all_harnesses() -> tuple[CLIHarnessSpec, ...]:
    """Return all registered CLI harness specs (loading built-ins on first call)."""
    _ensure_builtins()
    return tuple(_REGISTRY)


def get_harness(name: str) -> CLIHarnessSpec | None:
    """Look up a registered harness spec by id or alias (case-insensitive)."""
    needle = name.strip().lower()
    for spec in all_harnesses():
        if spec.id.lower() == needle or any(a.lower() == needle for a in spec.aliases):
            return spec
    return None
