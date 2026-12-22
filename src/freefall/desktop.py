"""Private brain for one Windows desktop task.

The app holds stdin open and reads the bound port and one-use owner token
from its private stdout pipe. No listening probe, shared brain, control
file, command-line token or MCP control channel is needed here.
"""

import argparse
import asyncio
import secrets
import sys

from websockets.asyncio.server import serve

from .config import Config
from .server import Hub, ws_logger


class DesktopHub(Hub):
    """Only the launching window may open a session on this endpoint."""

    @property
    def owner_only(self):
        return True

    def owner_proof(self, data):
        proof = super().owner_proof(data)
        if proof is None:
            return None
        # Consume the token before the first await. Concurrent sessions and
        # replays are refused, even if the first session failed to start.
        self._owner_token = None
        data["confirmations"] = True
        return proof


def desktop_config(provider: str) -> Config:
    # Do not import terminal settings, endpoint overrides or a separate
    # cloud decider. The launcher passes only the selected company's key.
    vendor, _, model = provider.partition(":")
    supported = {"fake", "openai", "gemini", "anthropic", "deepseek", "openrouter", "ollama", "lmstudio"}
    if not model or vendor not in supported:
        raise ValueError("Unsupported desktop provider")
    if vendor == "fake" and model != "demo":
        raise ValueError("Unknown desktop demo")
    speech = {
        "openai": "openai:gpt-4o-mini-transcribe",
        "gemini": "gemini:gemini-3.5-flash-lite",
        "deepseek": "deepseek:asr",
    }
    return Config(
        provider=provider,
        decider="local",
        stt=speech.get(vendor, "fake:"),
        app_notes=False,
        log_sessions=False,
    )


async def run(cfg: Config) -> None:
    token = secrets.token_hex(32)
    hub = DesktopHub(cfg, owner_token=token)
    async with serve(hub.websocket, "127.0.0.1", 0, max_size=8 << 20, origins=[None], logger=ws_logger()) as server:
        port = server.sockets[0].getsockname()[1]
        # The app consumes exactly one line. Never send provider errors,
        # task content or logging to the handshake pipe.
        pipe = sys.stdout
        sys.stdout = sys.stderr
        pipe.write(f"{port} {token}\n")
        pipe.flush()
        del token
        await asyncio.to_thread(sys.stdin.buffer.read, 1)


def main() -> None:
    parser = argparse.ArgumentParser(description="Freefall desktop child process")
    parser.add_argument("--provider", required=True)
    args = parser.parse_args()
    if sys.stdin.isatty() or sys.stdout.isatty():
        parser.error("Launch this module from Freefall Desktop")
    asyncio.run(run(desktop_config(args.provider)))


if __name__ == "__main__":
    main()
