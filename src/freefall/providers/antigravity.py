"""Antigravity subscription provider: plans through the user's own `agy` CLI.

`antigravity:` / `agy:` runs the `agy` CLI the user already installed and
signed in with (`agy login`), in sandboxed plan mode with NDJSON output.
People with an Antigravity subscription can run Freefall without an API key.

Security model (shared via `_cli_harness.py`):
- Trusted executable lookup only (`~/.local/bin`, `/opt/homebrew/bin`,
  `/usr/local/bin`, then absolute PATH folders excluding cwd, or explicit
  `agy_bin` / `FREEFALL_AGY_BIN`). Every candidate must pass
  `trusted_executable`. Never installs or downloads `agy`.
- Never reads, copies, or forwards credentials. Sign-in state comes only from
  `agy login --status` exit code (output is discarded).
- Each turn runs in a fresh `0700` empty temp directory with a trimmed
  environment (no API keys), `--disable-slash-commands --mode plan --sandbox`,
  the prompt sent over stdin with `--input-format stream-json` (never on
  `argv`), and `0600` frame files (`.png`, or `.jpg` when Pillow is unavailable)
  passed via `--add-dir` and removed in `finally:`.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Sequence

from ._cli_harness import (
    DEFAULT_ENV_KEEP,
    DEFAULT_STDERR_REASONS,
    CLIHarnessProvider,
    CLIHarnessSpec,
    build_cli_prompt,
    cli_login_status,
    event_name,
    extract_usage,
    find_cli_binary,
    ownership_issue as _base_ownership_issue,
    register_harness,
    safe_error_message,
    summarize_stderr,
    trimmed_cli_env,
    write_turn_frames,
)
from .base import Frame, Message

SIGN_IN_HINT = "Run `agy login` in Terminal to sign in to Antigravity."
INSTALL_HINT = (
    "Freefall could not find a trusted Antigravity CLI (`agy`). Install it yourself, "
    "run `agy login`, or set agy_bin / FREEFALL_AGY_BIN to its absolute path."
)

_ENV_KEEP = set(DEFAULT_ENV_KEEP)


def ownership_issue() -> str | None:
    return _base_ownership_issue("Antigravity CLI")


def _extract_agy_error_line(line: str) -> str | None:
    """Parse a non-JSON `AGY_ERROR: {...}` line into a short redacted reason."""
    if "AGY_ERROR" not in line:
        return None
    _, sep, rest = line.partition("AGY_ERROR:")
    if sep:
        try:
            payload = json.loads(rest.strip())
        except ValueError:
            payload = None
        if isinstance(payload, dict):
            return safe_error_message(payload)
    low = line.lower()
    for needle, label in DEFAULT_STDERR_REASONS:
        if needle in low:
            return label
    return "unknown error"


def _summarize_stderr(err_lines: Sequence[str], rc: int) -> str:
    """Reduce stderr lines to a short safe reason without leaking raw stderr."""
    for line in reversed(err_lines):
        if "AGY_ERROR" in line:
            return _extract_agy_error_line(line) or "unknown error"
    return summarize_stderr(err_lines, rc)


def _extract_error(ev: dict[str, Any]) -> str | None:
    """Return a clean error string if `ev` represents an error event, else None."""
    ev_type = event_name(ev)
    if ev_type == "error" or ev.get("code") == "AGY_ERROR" or ev.get("is_error") is True:
        return safe_error_message(ev.get("error") or ev.get("message"))
    err = ev.get("error")
    if err:
        return safe_error_message(err)
    result = ev.get("result")
    if isinstance(result, dict):
        if result.get("error"):
            return safe_error_message(result["error"])
        if str(result.get("status") or "").upper() == "ERROR":
            return "unknown error"
    return None


def _extract_assistant_text(ev: dict[str, Any]) -> str:
    """Extract streaming assistant text from an NDJSON event (excluding final result.response)."""
    ev_type = event_name(ev)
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
    if event_name(ev) == "result":
        if isinstance(ev.get("response"), str):
            return ev["response"]
        if isinstance(ev.get("result"), str):
            return ev["result"]
    res = ev.get("result")
    if isinstance(res, dict) and isinstance(res.get("response"), str):
        return res["response"]
    return ""


def _build_argv(
    binary: str,
    *,
    model: str = "",
    prompt: str = "",
    add_dirs: Sequence[str] = (),
    turn_timeout_s: float = 120.0,
) -> list[str]:
    argv = [
        binary,
        "--input-format",
        "stream-json",
        "--output-format",
        "stream-json",
        "--disable-slash-commands",
        "--mode",
        "plan",
        "--sandbox",
        "--print-timeout",
        f"{int(turn_timeout_s)}s",
    ]
    if model:
        argv += ["--model", model]
    for folder in add_dirs:
        argv += ["--add-dir", folder]
    return argv


def _build_stdin(prompt: str) -> str:
    return json.dumps({"event": "user", "message": {"role": "user", "content": prompt}}) + "\n"


def _coordinate_space(model: str) -> str:
    return "norm1000" if (not model or "gemini" in model.lower()) else "pixels"


AGY_SPEC = register_harness(
    CLIHarnessSpec(
        id="antigravity",
        display_name="Antigravity",
        aliases=("antigravity", "agy"),
        binary="agy",
        config_attr="agy_bin",
        env_var="FREEFALL_AGY_BIN",
        status_args=("login", "--status"),
        login_args=("login",),
        default_model="default",
        requires_model=False,
        install_hint=INSTALL_HINT,
        sign_in_hint=SIGN_IN_HINT,
        company="Google",
        build_argv=_build_argv,
        build_stdin=_build_stdin,
        extract_text=_extract_assistant_text,
        extract_result=_extract_result_response,
        extract_error=_extract_error,
        extract_usage=extract_usage,
        coordinate_space_for_model=_coordinate_space,
        extract_raw_error_line=_extract_agy_error_line,
        summarize_stderr_fn=_summarize_stderr,
        doctor_label="Antigravity plan",
        doctor_always=True,
        doctor_status_words={
            "signed-in": "signed in",
            "signed-out": "not signed in",
            "unknown": "sign-in state unknown",
        },
    )
)


def find_agy(config: Any = None, env: dict[str, str] | None = None, home: Path | None = None) -> str | None:
    """Absolute path to the user's `agy` CLI, or None. Looks only; never installs."""
    return find_cli_binary(
        "agy",
        env_var="FREEFALL_AGY_BIN",
        config=config,
        config_attr="agy_bin",
        env=env,
        home=home,
    )


def child_env(agy: str, env: dict[str, str] | None = None, home: Path | None = None) -> dict[str, str]:
    """A trimmed environment for `agy`: no API keys, trusted PATH folders only."""
    return trimmed_cli_env(agy, env=env, home=home)


def login_status(agy: str, run: Callable[..., Any] | None = None) -> str:
    """'signed-in', 'signed-out', or 'unknown'. Runs `agy login --status`
    and checks only its exit code; output is discarded."""
    return cli_login_status(
        agy,
        AGY_SPEC.status_args,
        timeout_s=15.0,
        env=child_env(agy) if run is None else None,
        run=run,
    )


def _write_frames(tmpdir: str, images: Sequence[Frame]) -> list[str]:
    """Write frames as 0600 image files inside `tmpdir` and return their paths."""
    return write_turn_frames(images, tmpdir)


def build_prompt(messages: Sequence[Message], image_paths: Sequence[str]) -> str:
    """Combine system/conversation messages and temp image paths into one prompt."""
    return build_cli_prompt(messages, image_paths)


class AntigravityProvider(CLIHarnessProvider):
    """Plans with the user's Antigravity subscription through their own `agy` CLI."""

    def __init__(
        self,
        model: str = "",
        *,
        agy_bin: str | None = None,
        turn_timeout_s: float = 120.0,
    ):
        super().__init__(AGY_SPEC, model, binary_path=agy_bin, turn_timeout_s=turn_timeout_s)
        self.agy_bin = agy_bin

    def _build_argv(
        self,
        binary: str,
        *,
        prompt: str = "",
        add_dirs: Sequence[str] = (),
        image_paths: Sequence[str] = (),
    ) -> list[str]:
        return _build_argv(binary, model=self.model, prompt=prompt, add_dirs=add_dirs, turn_timeout_s=self.turn_timeout_s)


def create(model: str, config: Any) -> AntigravityProvider:
    return AntigravityProvider(model, agy_bin=find_agy(config))
