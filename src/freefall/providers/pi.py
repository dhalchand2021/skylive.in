"""Pi coding agent over stdio RPC. One tool-free, unsaved session per planner turn."""

from __future__ import annotations

import asyncio
import os
import tempfile
from typing import AsyncIterator, Sequence

from ..config import Config
from .base import Delta, Frame, Message, ProviderError, StreamTiming, ToolSpec
from .chatgpt import ProcessTransport, child_env, find_cli

FLAGS = (
    "--mode",
    "rpc",
    "--offline",
    "--no-session",
    "--no-tools",
    "--no-mcp",
    "--no-extensions",
    "--no-skills",
    "--no-prompt-templates",
    "--no-context-files",
    "--no-approve",
    "--system-prompt",
    "You are the Freefall planner. Follow the [system] instructions and return only command lines.",
)


class PiProvider:
    supports_images = True
    supports_audio_in = False
    coordinate_space = "pixels"

    def __init__(self, model: str, exe: str | None):
        self.model = model or "default"
        self.name = f"pi:{self.model}"
        self.exe = exe

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        self.timing = StreamTiming()
        if not self.exe:
            raise ProviderError("Freefall needs a trusted Pi CLI. Check FREEFALL_PI_BIN.")
        env = child_env(self.exe)
        env.pop("CODEX_HOME", None)
        if os.environ.get("PI_CODING_AGENT_DIR"):
            env["PI_CODING_AGENT_DIR"] = os.environ["PI_CODING_AGENT_DIR"]
        with tempfile.TemporaryDirectory() as cwd:
            rpc = ProcessTransport([self.exe, *FLAGS], cwd, env)
            try:
                async with asyncio.timeout(30):
                    await rpc.start()
                    if self.model == "default":
                        await rpc.send({"type": "get_state"})
                    else:
                        provider, _, model = self.model.partition("/")
                        if not provider or not model:
                            raise ProviderError("Pi needs pi:<provider>/<model> or pi:default")
                        await rpc.send({"type": "set_model", "provider": provider, "modelId": model})
                    response = await rpc.recv()
                    if not response or response.get("type") != "response" or response.get("success") is not True:
                        raise ProviderError("Pi could not select a model. Check pi --list-models.")
                    data = response.get("data") or {}
                    selected = data.get("model") if self.model == "default" else data
                    if not selected or selected.get("id") in (None, "unknown"):
                        raise ProviderError(
                            "Pi has no available model. Configure Pi credentials and check pi --list-models."
                        )
                    if self.model != "default" and f"{selected.get('provider')}/{selected['id']}" != self.model:
                        raise ProviderError("Pi selected a different model. The prompt was not sent.")
                    if images and "image" not in selected.get("input", []):
                        raise ProviderError("The selected Pi model does not accept images.")
                    await rpc.send(
                        {
                            "type": "prompt",
                            "message": "\n\n".join(f"[{m.role}]\n{m.content}" for m in messages),
                            "images": [{"type": "image", "data": f.b64(), "mimeType": f.mime} for f in images],
                        }
                    )
                deadline = asyncio.get_running_loop().time() + 90
                offset = 0
                while True:
                    async with asyncio.timeout_at(deadline):
                        event = await rpc.recv()
                    if not event:
                        raise ProviderError("Pi stopped before completing the reply.")
                    kind = event.get("type")
                    if kind == "response":
                        if not event.get("success"):
                            raise ProviderError("Pi rejected the prompt.")
                        self.timing.mark_headers()
                    elif kind == "message_update":
                        update = event["assistantMessageEvent"]
                        if update["type"] == "text_delta" and update["delta"]:
                            self.timing.mark_token()
                            yield Delta(update["delta"], offset)
                            offset += len(update["delta"])
                        elif update["type"] == "toolcall_start":
                            raise ProviderError("Pi requested a disabled tool.")
                    elif kind in ("tool_execution_start", "auto_retry_start"):
                        raise ProviderError("Pi attempted a tool or retry. Stopping to avoid replaying a command.")
                    elif kind == "message_end" and event["message"]["role"] == "assistant":
                        message = event["message"]
                        if message.get("stopReason") != "stop":
                            raise ProviderError("Pi did not finish normally. Check the model and Pi sign-in.")
                        usage = message.get("usage") or {}
                        self.timing.input_tokens = usage.get("input")
                        self.timing.output_tokens = usage.get("output")
                        return
                    elif kind == "agent_settled":
                        raise ProviderError("Pi stopped without an assistant reply.")
            except (KeyError, TypeError, AttributeError) as exc:
                raise ProviderError("Invalid Pi RPC response.") from exc
            except TimeoutError as exc:
                raise ProviderError("Pi timed out.") from exc
            finally:
                await rpc.close()
                self.timing.mark_done()


def create(model: str, config: Config) -> PiProvider:
    return PiProvider(model, find_cli("pi", config))
