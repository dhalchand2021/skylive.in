"""Gemini CLI provider: plans through Google's official `@google/gemini-cli`.

`gemini-cli:` runs the user's own `gemini` CLI in `--output-format stream-json`
mode with the prompt sent over stdin so it stays out of `argv`. Sign-in uses the
CLI's own Google OAuth state (no API key is forwarded or required).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Sequence

from ._cli_harness import (
    CLIHarnessProvider,
    CLIHarnessSpec,
    cli_login_status,
    event_name,
    extract_usage,
    find_cli_binary,
    node_candidate_dirs,
    register_harness,
    safe_error_message,
    trimmed_cli_env,
)

SIGN_IN_HINT = "Run `gemini` in Terminal and sign in with your Google account."
INSTALL_HINT = "npm install -g @google/gemini-cli"


def _build_argv(
    binary: str,
    *,
    model: str = "",
    prompt: str = "",
    add_dirs: Sequence[str] = (),
    turn_timeout_s: float = 120.0,
) -> list[str]:
    argv = [binary, "--output-format", "stream-json"]
    if model:
        argv += ["--model", model]
    for folder in add_dirs:
        argv += ["--include-directories", folder]
    return argv


def _extract_text(ev: dict[str, Any]) -> str:
    ev_type = event_name(ev)
    if ev_type == "result":
        return ""
    role = str(ev.get("role") or "").lower()
    if role and role not in ("assistant", "model"):
        return ""
    if ev_type in ("message", "assistant", "text", "delta", "content_block_delta"):
        if isinstance(ev.get("delta"), str):
            return ev["delta"]
        if isinstance(ev.get("delta"), dict) and isinstance(ev["delta"].get("text"), str):
            return ev["delta"]["text"]
        if isinstance(ev.get("content"), str):
            return ev["content"]
        if isinstance(ev.get("content"), list):
            return "".join(
                str(b.get("text") or "")
                for b in ev["content"]
                if isinstance(b, dict) and b.get("type", "text") in ("text", "output_text")
            )
        if isinstance(ev.get("text"), str):
            return ev["text"]
    return ""


def _extract_result(ev: dict[str, Any]) -> str:
    if event_name(ev) != "result":
        return ""
    if isinstance(ev.get("response"), str):
        return ev["response"]
    if isinstance(ev.get("result"), str):
        return ev["result"]
    res = ev.get("result")
    if isinstance(res, dict) and isinstance(res.get("response"), str):
        return res["response"]
    return ""


def _extract_error(ev: dict[str, Any]) -> str | None:
    ev_type = event_name(ev)
    if ev_type == "error" or ev.get("is_error") is True:
        return safe_error_message(ev.get("error") or ev.get("message"))
    if ev_type == "result" and str(ev.get("status") or "").lower() == "error":
        return safe_error_message(ev.get("error") or ev.get("message"))
    if ev.get("error"):
        return safe_error_message(ev["error"])
    return None


GEMINI_CLI_SPEC = register_harness(
    CLIHarnessSpec(
        id="gemini-cli",
        display_name="Gemini CLI",
        aliases=("gemini-cli",),
        binary="gemini",
        config_attr="gemini_cli_bin",
        env_var="FREEFALL_GEMINI_CLI_BIN",
        status_args=(),
        login_args=(),
        default_model="default",
        requires_model=False,
        install_hint=INSTALL_HINT,
        sign_in_hint=SIGN_IN_HINT,
        company="Google",
        build_argv=_build_argv,
        build_stdin=lambda prompt: prompt,
        extract_text=_extract_text,
        extract_result=_extract_result,
        extract_error=_extract_error,
        extract_usage=extract_usage,
        coordinate_space_for_model=lambda _model: "norm1000",
        extra_dirs=node_candidate_dirs,
    )
)


def find_gemini_cli(config: Any = None, env: dict[str, str] | None = None, home: Path | None = None) -> str | None:
    """Absolute path to the user's `gemini` CLI, or None. Looks only; never installs."""
    return find_cli_binary(
        "gemini",
        env_var="FREEFALL_GEMINI_CLI_BIN",
        extra_dirs=node_candidate_dirs(home or Path.home()),
        config=config,
        config_attr="gemini_cli_bin",
        env=env,
        home=home,
    )


def child_env(binary: str, env: dict[str, str] | None = None, home: Path | None = None) -> dict[str, str]:
    """A trimmed environment for `gemini`: no API keys, trusted PATH folders only."""
    return trimmed_cli_env(binary, env=env, home=home, extra_dirs=node_candidate_dirs(home or Path.home()))


def login_status(binary: str, run: Callable[..., Any] | None = None) -> str:
    """Gemini CLI has no non-interactive status flag and credential files are never read."""
    return cli_login_status(binary, GEMINI_CLI_SPEC.status_args, run=run)


class GeminiCLIProvider(CLIHarnessProvider):
    """Plans through Google's official `@google/gemini-cli`."""

    def __init__(
        self,
        model: str = "",
        *,
        gemini_cli_bin: str | None = None,
        turn_timeout_s: float = 120.0,
    ):
        super().__init__(GEMINI_CLI_SPEC, model, binary_path=gemini_cli_bin, turn_timeout_s=turn_timeout_s)
        self.gemini_cli_bin = gemini_cli_bin


def create(model: str, config: Any) -> GeminiCLIProvider:
    return GeminiCLIProvider(model, gemini_cli_bin=find_gemini_cli(config))
