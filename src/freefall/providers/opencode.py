"""OpenCode CLI provider: plans through the user's own `opencode` CLI.

`opencode:` runs `opencode run --format json` with the prompt delivered over
stdin so it stays out of `argv`. Sign-in uses OpenCode's own auth state (no API
key is forwarded or required by Freefall).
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

SIGN_IN_HINT = "Run `opencode auth login` in Terminal to sign in to OpenCode."
INSTALL_HINT = "curl -fsSL https://opencode.ai/install | bash"


def _extra_dirs(home: Path) -> list[str]:
    return [str(home / ".opencode/bin"), *node_candidate_dirs(home)]


def _build_argv(
    binary: str,
    *,
    model: str = "",
    prompt: str = "",
    add_dirs: Sequence[str] = (),
    image_paths: Sequence[str] = (),
    turn_timeout_s: float = 120.0,
) -> list[str]:
    argv = [
        binary,
        "run",
        "--standalone",
        "--archived",
        "--agent",
        "plan",
        "--format",
        "json",
    ]
    if model:
        argv += ["--model", model]
    for path in image_paths:
        argv += ["--file", path]
    return argv


def _extract_text(ev: dict[str, Any]) -> str:
    ev_type = event_name(ev)
    if ev_type == "result":
        return ""
    if ev_type in ("text", "assistant", "message", "delta"):
        part = ev.get("part")
        if isinstance(part, dict) and isinstance(part.get("text"), str):
            return part["text"]
        if isinstance(ev.get("text"), str):
            return ev["text"]
        if isinstance(ev.get("delta"), str):
            return ev["delta"]
        if isinstance(ev.get("content"), str):
            return ev["content"]
    return ""


def _extract_result(ev: dict[str, Any]) -> str:
    if event_name(ev) == "result":
        if isinstance(ev.get("response"), str):
            return ev["response"]
        if isinstance(ev.get("result"), str):
            return ev["result"]
    return ""


def _extract_error(ev: dict[str, Any]) -> str | None:
    if event_name(ev) == "error" or ev.get("is_error") is True:
        return safe_error_message(ev.get("error") or ev.get("message"))
    if ev.get("error"):
        return safe_error_message(ev["error"])
    return None


def _coordinate_space(model: str) -> str:
    return "norm1000" if "gemini" in model.lower() else "pixels"


OPENCODE_SPEC = register_harness(
    CLIHarnessSpec(
        id="opencode",
        display_name="OpenCode",
        aliases=("opencode",),
        binary="opencode",
        config_attr="opencode_bin",
        env_var="FREEFALL_OPENCODE_BIN",
        status_args=(),
        login_args=("auth", "login"),
        default_model="default",
        requires_model=False,
        install_hint=INSTALL_HINT,
        sign_in_hint=SIGN_IN_HINT,
        company="OpenCode",
        build_argv=_build_argv,
        build_stdin=lambda prompt: prompt,
        extract_text=_extract_text,
        extract_result=_extract_result,
        extract_error=_extract_error,
        extract_usage=extract_usage,
        coordinate_space_for_model=_coordinate_space,
        extra_dirs=_extra_dirs,
    )
)


def find_opencode(config: Any = None, env: dict[str, str] | None = None, home: Path | None = None) -> str | None:
    """Absolute path to the user's `opencode` CLI, or None. Looks only; never installs."""
    resolved_home = home or Path.home()
    return find_cli_binary(
        "opencode",
        env_var="FREEFALL_OPENCODE_BIN",
        extra_dirs=_extra_dirs(resolved_home),
        config=config,
        config_attr="opencode_bin",
        env=env,
        home=resolved_home,
    )


def child_env(binary: str, env: dict[str, str] | None = None, home: Path | None = None) -> dict[str, str]:
    """A trimmed environment for `opencode`: no API keys, trusted PATH folders only."""
    resolved_home = home or Path.home()
    return trimmed_cli_env(binary, env=env, home=resolved_home, extra_dirs=_extra_dirs(resolved_home))


def login_status(binary: str, run: Callable[..., Any] | None = None) -> str:
    """OpenCode credential files are never read; no non-interactive status probe is assumed."""
    return cli_login_status(binary, OPENCODE_SPEC.status_args, run=run)


class OpenCodeProvider(CLIHarnessProvider):
    """Plans through the user's own `opencode` CLI."""

    def __init__(
        self,
        model: str = "",
        *,
        opencode_bin: str | None = None,
        turn_timeout_s: float = 120.0,
    ):
        super().__init__(OPENCODE_SPEC, model, binary_path=opencode_bin, turn_timeout_s=turn_timeout_s)
        self.opencode_bin = opencode_bin


def create(model: str, config: Any) -> OpenCodeProvider:
    return OpenCodeProvider(model, opencode_bin=find_opencode(config))
