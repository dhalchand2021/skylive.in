"""Cursor plan provider: refuses until the Cursor CLI's lockdown can be proven.

`cursor:` would let people who pay for Cursor plan through the Cursor CLI
(`agent`) they installed and signed in with, the way `chatgpt:` uses the Codex
CLI. This module is the registry slot and the refusal, not a working planner:

- It finds `agent` (or `cursor-agent`) the way Codex is found: an absolute
  `cursor_bin` / FREEFALL_CURSOR_BIN, otherwise the usual install folders, then
  absolute PATH folders. Every candidate must pass the same trust check as
  Codex (`chatgpt.trusted_executable`). A working-directory `freefall.toml`
  cannot set `cursor_bin`. Freefall never installs or downloads the CLI, never
  runs it, and never reads, copies or forwards Cursor credentials.
- Before any turn, Freefall needs proof that the CLI's shell, file writes, MCP,
  web fetch and sub-agents are off, and that its only way back is command lines
  for the existing parser and safety gate. Today's Cursor CLI (`agent --print`,
  `--mode ask`, `permissions.deny`) cannot give that proof, and Cursor
  documents its sandbox as best-effort. So `prove_lockdown` never proves
  anything and `stream()` raises ProviderError without starting a process.
- On Windows, file ownership cannot be checked (no `os.getuid`), so no CLI is
  trusted there, as for Codex.

A test may hand the provider a `LockdownProof` to pin the future contract: with
a proof that covers every capability, the lines it returns are yielded as plain
text, so they reach the same LineParser, safety gate and mode as any provider.
`create()` never attaches one: the real binary is never treated as proven.
Turning the CLI on for real, once it can prove lockdown, is a separate change.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Sequence

from . import chatgpt
from .base import Frame, Message, ProviderError, StreamTiming, ToolSpec

# Names the Cursor CLI installs under, in the order they are tried per folder.
BINARIES = ("agent", "cursor-agent")

# What must be proven off before a turn. Anything the CLI could use to act on
# its own, outside the parser and the safety gate.
REQUIRED_OFF = frozenset({"shell", "file_writes", "mcp", "web_fetch", "sub_agents"})

REFUSAL = (
    "Freefall does not plan through the Cursor CLI yet: it cannot prove before a turn that the CLI's "
    "shell, file writes, MCP, web fetch and sub-agents are off. Nothing was started. Choose another provider."
)
OWNERSHIP_ISSUE = (
    "Freefall could not find a trusted Cursor CLI because file ownership checks "
    "are unavailable on this platform. Choose another provider."
)


def ownership_issue() -> str | None:
    """Windows needs a native ownership check before any CLI can be trusted."""
    return OWNERSHIP_ISSUE if chatgpt.ownership_issue() else None


def find_cursor(config: Any = None, env: dict[str, str] | None = None, home: Path | None = None) -> str | None:
    """Absolute path to the user's Cursor CLI, or None. Looks only; never runs,
    installs or downloads it.

    An explicit `cursor_bin` / FREEFALL_CURSOR_BIN must be an absolute path to
    a trusted executable, and nothing else is tried. Otherwise the usual install
    folders come first, then absolute PATH folders (empty, relative and
    current-folder entries are skipped). Every candidate must pass
    `chatgpt.trusted_executable`."""
    if ownership_issue():
        return None
    env = os.environ if env is None else env
    explicit = (getattr(config, "cursor_bin", "") or env.get("FREEFALL_CURSOR_BIN") or "").strip()
    if explicit:
        p = os.path.expanduser(explicit)
        return chatgpt.trusted_executable(p) if os.path.isabs(p) else None
    seen: set[str] = set()
    for folder in [*chatgpt._candidate_dirs(home or Path.home()), *chatgpt._path_dirs(env)]:
        if folder in seen or not chatgpt._safe_owner(Path(folder)):
            continue
        seen.add(folder)
        for name in BINARIES:
            found = chatgpt.trusted_executable(os.path.join(folder, name))
            if found:
                return found
    return None


# A proven channel: the turn's messages and frames in, command-line text out.
Channel = Callable[[list[Message], Sequence[Frame]], AsyncIterator[str]]


@dataclass(frozen=True)
class LockdownProof:
    """What was proven off before a turn, and the only channel back.

    Only tests build one today. A real proof needs a Cursor CLI protocol that
    can be verified before each turn; until then `prove_lockdown` returns None."""

    off: frozenset[str]
    channel: Channel

    def covers(self) -> bool:
        return REQUIRED_OFF <= self.off


def prove_lockdown(binary: str | None) -> LockdownProof | None:
    """Always None: no current Cursor CLI can prove its lockdown. It does not
    run `binary`; turning the CLI on for real replaces this function."""
    return None


class CursorProvider:
    """Plans with the user's Cursor plan through their own Cursor CLI, once its
    lockdown can be proven. Until then every turn is refused."""

    supports_images = True
    supports_audio_in = False
    coordinate_space = "pixels"

    def __init__(self, model: str = "", *, cursor_bin: str | None = None, proof: LockdownProof | None = None):
        self.model = "" if model in ("", "default") else model
        self.name = f"cursor:{self.model or 'default'}"
        self.cursor_bin = cursor_bin
        self.proof = proof
        self.timing = StreamTiming()

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        self.timing = StreamTiming()
        if ownership_issue():
            raise ProviderError(OWNERSHIP_ISSUE)
        if self.proof is None or not self.proof.covers():
            raise ProviderError(REFUSAL)
        try:
            self.timing.mark_headers()
            async for text in self.proof.channel(messages, images):
                if text:
                    self.timing.mark_token()
                    yield text
        finally:
            self.timing.mark_done()


def create(model: str, config: Any) -> CursorProvider:
    binary = find_cursor(config)
    return CursorProvider(model, cursor_bin=binary, proof=prove_lockdown(binary))
