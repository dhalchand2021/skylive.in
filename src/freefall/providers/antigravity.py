"""Antigravity subscription provider: plans through the user's own `agy` CLI.

`antigravity:` / `agy:` runs the `agy` CLI the user already installed and
signed in with (`agy login`), in sandboxed plan mode with NDJSON output.
People with an Antigravity subscription can run Freefall without an API key.

Security model (mirrors `chatgpt.py`):
- Trusted executable lookup only (`~/.local/bin`, `/opt/homebrew/bin`,
  `/usr/local/bin`, then absolute PATH folders excluding cwd, or explicit
  `agy_bin` / `FREEFALL_AGY_BIN`). Every candidate must pass
  `trusted_executable`. Never installs or downloads `agy`.
- Never reads, copies, or forwards credentials. Sign-in state comes only from
  `agy login --status` exit code (output is discarded).
- Each turn runs in a fresh `0700` empty temp directory with a trimmed
  environment (no API keys), `--disable-slash-commands --mode plan --sandbox`,
  and `0600` PNG frame files that are removed in `finally:`.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import tempfile
from collections import deque
from io import BytesIO
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Sequence

from ..redact import redact_provider_text
from .base import Frame, Message, ProviderError, StreamTiming, ToolSpec
from .chatgpt import _SYSTEM_PATH, _path_dirs, _safe_owner, ownership_issue, trusted_executable

SIGN_IN_HINT = "Run `agy login` in Terminal to sign in to Antigravity."
INSTALL_HINT = (
    "Freefall could not find a trusted Antigravity CLI (`agy`). Install it yourself, "
    "run `agy login`, or set agy_bin / FREEFALL_AGY_BIN to its absolute path."
)

_ENV_KEEP = {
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
}


def _candidate_dirs(home: Path) -> list[str]:
    """Where `agy` usually lives. Searched before PATH."""
    return [str(home / ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin"]


def find_agy(config: Any = None, env: dict[str, str] | None = None, home: Path | None = None) -> str | None:
    """Absolute path to the user's `agy` CLI, or None. Looks only; never installs."""
    if ownership_issue():
        return None
    env = os.environ if env is None else env
    explicit = (getattr(config, "agy_bin", "") or env.get("FREEFALL_AGY_BIN") or "").strip()
    if explicit:
        p = os.path.expanduser(explicit)
        return trusted_executable(p) if os.path.isabs(p) else None
    seen: set[str] = set()
    for folder in [*_candidate_dirs(home or Path.home()), *_path_dirs(env)]:
        if folder in seen or not _safe_owner(Path(folder)):
            continue
        seen.add(folder)
        found = trusted_executable(os.path.join(folder, "agy"))
        if found:
            return found
    return None


def child_env(agy: str, env: dict[str, str] | None = None, home: Path | None = None) -> dict[str, str]:
    """A trimmed environment for `agy`: no API keys, trusted PATH folders only."""
    env = os.environ if env is None else env
    out = {k: v for k, v in env.items() if k in _ENV_KEEP or k.startswith("LC_")}
    folders = [
        os.path.dirname(agy),
        os.path.dirname(os.path.realpath(agy)),
        *_candidate_dirs(home or Path.home()),
        *_SYSTEM_PATH,
    ]
    path: list[str] = []
    for f in folders:
        if f not in path and os.path.isdir(f) and _safe_owner(Path(f)):
            path.append(f)
    out["PATH"] = os.pathsep.join(path)
    return out


def _run(argv: list[str], timeout: float = 15) -> subprocess.CompletedProcess | None:
    """Run an `agy` CLI check with trimmed env and home cwd."""
    try:
        return subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            env=child_env(argv[0]),
            cwd=str(Path.home()),
        )
    except (OSError, subprocess.SubprocessError):
        return None


def login_status(agy: str, run: Callable[..., Any] = _run) -> str:
    """'signed-in', 'signed-out', or 'unknown'. Runs `agy login --status`
    and checks only its exit code; output is discarded."""
    r = run([agy, "login", "--status"])
    if r is None:
        return "unknown"
    return "signed-in" if r.returncode == 0 else "signed-out"


def _frame_to_png(frame: Frame) -> bytes:
    """Convert a Frame's image bytes to PNG (falls back to raw bytes for test fixtures)."""
    if frame.jpeg.startswith(b"\x89PNG\r\n\x1a\n"):
        return frame.jpeg
    try:
        from PIL import Image

        with Image.open(BytesIO(frame.jpeg)) as im:
            buf = BytesIO()
            im.save(buf, format="PNG")
            return buf.getvalue()
    except Exception:
        return frame.jpeg


def _write_frames(tmpdir: str, images: Sequence[Frame]) -> list[str]:
    """Write frames as 0600 PNG files inside `tmpdir` and return their paths."""
    paths: list[str] = []
    for idx, frame in enumerate(images, 1):
        path = os.path.join(tmpdir, f"frame_{idx}.png")
        data = _frame_to_png(frame)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            os.write(fd, data)
        finally:
            os.close(fd)
        paths.append(path)
    return paths


def build_prompt(messages: Sequence[Message], image_paths: Sequence[str]) -> str:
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


def _extract_usage(obj: dict[str, Any], timing: StreamTiming) -> None:
    usage = obj.get("usage")
    if not isinstance(usage, dict):
        result = obj.get("result")
        usage = result.get("usage") if isinstance(result, dict) else None
    if not isinstance(usage, dict):
        return
    inp = usage.get("input_tokens", usage.get("inputTokens", usage.get("prompt_tokens")))
    out = usage.get("output_tokens", usage.get("outputTokens", usage.get("completion_tokens")))
    if isinstance(inp, int):
        timing.input_tokens = inp
    if isinstance(out, int):
        timing.output_tokens = out


def _extract_error(ev: dict[str, Any]) -> str | None:
    """Return a clean error string if `ev` represents an error event, else None."""
    ev_type = str(ev.get("type") or "").lower()
    if ev_type == "error" or ev.get("code") == "AGY_ERROR" or ev.get("is_error") is True:
        err = ev.get("error")
        if isinstance(err, dict):
            msg = err.get("message") or err.get("detail") or err.get("code") or str(err)
        else:
            msg = err or ev.get("message") or "unknown error"
        return redact_provider_text(str(msg))[:300]
    err = ev.get("error")
    if err:
        msg = err.get("message") if isinstance(err, dict) else err
        return redact_provider_text(str(msg or "unknown error"))[:300]
    result = ev.get("result")
    if isinstance(result, dict) and result.get("error"):
        rerr = result["error"]
        msg = rerr.get("message") if isinstance(rerr, dict) else rerr
        return redact_provider_text(str(msg or "unknown error"))[:300]
    return None


def _extract_assistant_text(ev: dict[str, Any]) -> str:
    """Extract streaming assistant text from an NDJSON event (excluding final result.response)."""
    ev_type = str(ev.get("type") or "").lower()
    if ev_type == "result":
        return ""
    if ev_type in ("assistant", "message", "text", "delta", "content_block_delta"):
        if isinstance(ev.get("delta"), str):
            return ev["delta"]
        if isinstance(ev.get("delta"), dict) and isinstance(ev["delta"].get("text"), str):
            return ev["delta"]["text"]
        if isinstance(ev.get("text"), str):
            return ev["text"]
        if isinstance(ev.get("content"), str):
            return ev["content"]
        msg = ev.get("message")
        if isinstance(msg, str):
            return msg
        if isinstance(msg, dict):
            content = msg.get("content")
            if isinstance(content, str):
                return content
            if isinstance(content, list):
                return "".join(
                    str(b.get("text") or "")
                    for b in content
                    if isinstance(b, dict) and b.get("type", "text") in ("text", "output_text")
                )
    return ""


def _extract_result_response(ev: dict[str, Any]) -> str:
    """Extract final response text from a `result` event."""
    if str(ev.get("type") or "").lower() == "result":
        if isinstance(ev.get("response"), str):
            return ev["response"]
        if isinstance(ev.get("result"), str):
            return ev["result"]
    res = ev.get("result")
    if isinstance(res, dict) and isinstance(res.get("response"), str):
        return res["response"]
    return ""


class AntigravityProvider:
    """Plans with the user's Antigravity subscription through their own `agy` CLI."""

    supports_images = True
    supports_audio_in = False

    def __init__(
        self,
        model: str = "",
        *,
        agy_bin: str | None = None,
        turn_timeout_s: float = 120.0,
    ):
        self.model = "" if model in ("", "default") else model
        self.name = f"antigravity:{self.model or 'default'}"
        self.agy_bin = agy_bin
        self.turn_timeout_s = turn_timeout_s
        self.coordinate_space = "norm1000" if "gemini" in self.model.lower() else "pixels"
        self.timing = StreamTiming()

    def _build_argv(self, agy: str, prompt: str) -> list[str]:
        argv = [
            agy,
            "--output-format",
            "stream-json",
            "--disable-slash-commands",
            "--mode",
            "plan",
            "--sandbox",
            "--print-timeout",
            f"{int(self.turn_timeout_s)}s",
        ]
        if self.model:
            argv += ["--model", self.model]
        argv.append(f"-p={prompt}")
        return argv

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        self.timing = StreamTiming()
        if not self.agy_bin:
            raise ProviderError(ownership_issue() or INSTALL_HINT)

        tmpdir = tempfile.mkdtemp(prefix="freefall-agy-")
        os.chmod(tmpdir, 0o700)
        proc: asyncio.subprocess.Process | None = None
        err_lines: deque[str] = deque(maxlen=20)
        err_task: asyncio.Task | None = None
        try:
            image_paths = _write_frames(tmpdir, images)
            prompt = build_prompt(messages, image_paths)
            argv = self._build_argv(self.agy_bin, prompt)
            try:
                proc = await asyncio.create_subprocess_exec(
                    *argv,
                    cwd=tmpdir,
                    env=child_env(self.agy_bin),
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    limit=16 * 1024 * 1024,
                )
            except OSError as exc:
                raise ProviderError(f"could not start the Antigravity CLI ({exc.strerror or exc})") from exc

            async def _drain_stderr() -> None:
                assert proc and proc.stderr
                while raw := await proc.stderr.readline():
                    err_lines.append(raw.decode("utf-8", "replace").rstrip())

            err_task = asyncio.create_task(_drain_stderr())
            self.timing.mark_headers()

            assert proc.stdout is not None
            yielded = False
            final_response = ""
            deadline = asyncio.get_running_loop().time() + self.turn_timeout_s
            while True:
                if deadline - asyncio.get_running_loop().time() <= 0:
                    raise TimeoutError
                async with asyncio.timeout_at(deadline):
                    raw = await proc.stdout.readline()
                if not raw:
                    break
                line = raw.decode("utf-8", "replace").strip()
                if not line:
                    continue
                if "AGY_ERROR" in line and not line.startswith("{"):
                    raise ProviderError(f"Antigravity error: {redact_provider_text(line)[:300]}")
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(ev, dict):
                    continue
                _extract_usage(ev, self.timing)
                if err_msg := _extract_error(ev):
                    raise ProviderError(f"Antigravity error: {err_msg}")
                chunk = _extract_assistant_text(ev)
                if chunk:
                    self.timing.mark_token()
                    yielded = True
                    yield chunk
                resp = _extract_result_response(ev)
                if resp:
                    final_response = resp

            async with asyncio.timeout(5):
                rc = await proc.wait()
            if err_task:
                await asyncio.gather(err_task, return_exceptions=True)

            if not yielded and final_response:
                self.timing.mark_token()
                yielded = True
                yield final_response

            if rc != 0 and not yielded:
                tail = " | ".join(list(err_lines)[-3:])
                detail = redact_provider_text(tail)[:300] if tail else f"exit code {rc}"
                raise ProviderError(f"Antigravity CLI failed: {detail}")
        except TimeoutError as exc:
            raise ProviderError(f"the Antigravity turn took longer than {self.turn_timeout_s:.0f} s") from exc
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
                        await proc.wait()
                    except (ProcessLookupError, OSError):
                        pass
            shutil.rmtree(tmpdir, ignore_errors=True)
            self.timing.mark_done()


def create(model: str, config: Any) -> AntigravityProvider:
    return AntigravityProvider(model, agy_bin=find_agy(config))
