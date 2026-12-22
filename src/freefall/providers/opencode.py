"""OpenCode adapter: plan with a model from your OpenCode subscription.

Runs `opencode run` with the text-only `freefall-planner` agent (every tool
permission denied, written to ~/.config/opencode/agents/ if missing) in an
empty temporary folder, attaches the screen frames as files and streams the
reply's text parts back. Spec: `opencode:<provider>/<model>`, for example
`opencode:opencode-go/deepseek-v4.1-flash`.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import tempfile
from typing import AsyncIterator, Sequence

from .base import Frame, Message, ProviderError, StreamTiming, ToolSpec

AGENT = "freefall-planner"

# Every tool permission denied: the model may only answer with text.
AGENT_FILE = """---
description: Text-only planner used by Freefall. No tools.
mode: primary
permission:
  "*": deny
---
You are the planning model inside Freefall. Answer only with text. Never call tools.
"""


def _binary() -> str:
    found = (
        os.environ.get("FREEFALL_OPENCODE_BIN")
        or shutil.which("opencode")
        or os.path.expanduser("~/.opencode/bin/opencode")
    )
    if not os.path.exists(found):
        raise ProviderError("opencode is not installed (expected ~/.opencode/bin/opencode)")
    return found


def ensure_agent(config_dir: str | None = None) -> str:
    """Write the locked-down agent into OpenCode's config if it is missing."""
    base = config_dir or os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    path = os.path.join(base, "opencode", "agents", f"{AGENT}.md")
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(AGENT_FILE)
    return path


class OpenCodeProvider:
    supports_images = True
    supports_audio_in = False

    def __init__(self, model: str, config=None) -> None:
        self.model = model or "opencode-go/deepseek-v4.1-flash"
        self.name = f"opencode:{self.model}"
        self.timing: StreamTiming | None = None

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        self.timing = StreamTiming()
        ensure_agent()
        prompt = "\n\n".join(f"[{m.role}]\n{m.content}" for m in messages)
        with tempfile.TemporaryDirectory(prefix="freefall-opencode-") as work:
            args = [_binary(), "run", "--format", "json", "--archived", "--agent", AGENT, "-m", self.model]
            for i, frame in enumerate(images):
                path = os.path.join(work, f"screen-{i}.jpg")
                with open(path, "wb") as fh:
                    fh.write(frame.jpeg)
                args += ["-f", path]
            args += ["--", prompt]
            proc = await asyncio.create_subprocess_exec(
                *args,
                cwd=work,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            got_text = False
            errors: list[str] = []
            try:
                assert proc.stdout is not None
                async for raw in proc.stdout:
                    self.timing.mark_headers()
                    try:
                        event = json.loads(raw)
                    except ValueError:
                        continue
                    part = event.get("part") or {}
                    kind = event.get("type")
                    if kind == "text" and part.get("text"):
                        self.timing.mark_token()
                        got_text = True
                        yield part["text"] + ("" if part["text"].endswith("\n") else "\n")
                    elif kind == "step_finish":
                        tokens = part.get("tokens") or {}
                        self.timing.input_tokens = tokens.get("input")
                        self.timing.output_tokens = tokens.get("output")
                    elif kind == "error":
                        errors.append(json.dumps(event.get("error") or event)[:300])
                await proc.wait()
            finally:
                if proc.returncode is None:
                    proc.kill()
                    await proc.wait()
            self.timing.mark_done()
            if not got_text:
                err = (await proc.stderr.read()).decode(errors="replace")[-300:] if proc.stderr else ""
                raise ProviderError(f"opencode returned no text (exit {proc.returncode}): {' '.join(errors) or err}")


def create(model: str, config=None) -> OpenCodeProvider:
    return OpenCodeProvider(model, config)
