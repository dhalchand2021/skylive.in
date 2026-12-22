"""Fail-closed risk rules for tools of external (untrusted) MCP servers."""

from __future__ import annotations

import re

from ..safety.gate import Verdict

SIDE_EFFECT = (
    "send", "delete", "remove", "pay", "purchase", "post", "write", "create", "update", "publish",
    "transfer", "drop", "exec", "run", "set", "add", "edit", "modify", "move", "rename", "install",
    "kill", "reset", "commit", "push", "upload", "submit", "buy", "order", "insert", "patch", "put",
    "shell", "invoke", "approve", "grant", "revoke", "click", "type", "press",
)  # fmt: skip
READ_ONLY = (
    "get", "list", "read", "search", "fetch", "find", "query", "describe", "show", "view", "status",
    "info", "lookup", "count", "check", "inspect", "browse", "ls", "stat",
)  # fmt: skip


def _words(text: str) -> list[str]:
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", str(text))
    return [w for w in re.split(r"[^A-Za-z0-9]+", text.lower()) if w]


def _hit(words, keys) -> bool:
    return any(w.startswith(k) for w in words for k in keys)


class ExternalToolPolicy:
    def assess(self, tool_name: str, args=None, description: str = "") -> Verdict:
        """allow only when the name reads as read-only and nothing hints at side effects.
        Anything unknown asks for confirmation; an unusable name is denied."""
        if not isinstance(tool_name, str) or not tool_name.strip():
            return Verdict("deny", "empty tool name")
        name = _words(tool_name)
        if _hit(name, SIDE_EFFECT):
            return Verdict("confirm", f"{tool_name} looks like it changes something", risk=1.0)
        if _hit(name, READ_ONLY):
            # Only the argument keys are read, never the values (attacker-controlled text).
            keys = _words(" ".join(args)) if isinstance(args, dict) else []
            if _hit(_words(description), SIDE_EFFECT) or _hit(keys, ("command", "script", "code")):
                return Verdict(
                    "confirm", f"{tool_name} reads, but its description or arguments hint at side effects", risk=0.6
                )
            return Verdict("allow", "read-only tool", risk=0.0)
        return Verdict("confirm", f"unknown effect of {tool_name}", risk=0.8)
