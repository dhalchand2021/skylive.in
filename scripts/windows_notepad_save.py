#!/usr/bin/env python3
"""Run one verified Notepad save through a Windows client and local Ollama."""

import argparse
import asyncio
import json
import os
import secrets
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from websockets.asyncio.server import serve

from freefall.brain.file_save import FileSaveCheck
from freefall.config import Config
from freefall.server import Hub, ws_logger

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CLIENT = ROOT / "clients" / "target" / "release" / "freefall-windows.exe"


async def save_note(client: Path, check: FileSaveCheck, model: str) -> int:
    provider = f"ollama:{model}"
    os.environ["FREEFALL_OLLAMA_BASE_URL"] = "http://127.0.0.1:11434/v1"
    request = (
        f'Save the exact text {json.dumps(check.text, ensure_ascii=False)} in Notepad at "{check.path}". '
        "Use the blank tab and Save As. Stop if the app reports an error."
    )
    token = secrets.token_hex(32)
    with TemporaryDirectory(prefix="freefall-notepad-") as data_dir:
        cfg = Config(
            provider=provider,
            decider="local",
            stt="off",
            allowed_providers=[provider],
            allowed_deciders=["local"],
            key_envs={},
            data_dir=data_dir,
            max_turns=12,
        )
        hub = Hub(cfg, owner_token=token, file_save=(request, check))
        async with serve(hub.websocket, "127.0.0.1", 0, max_size=8 << 20, origins=[None], logger=ws_logger()) as server:
            port = server.sockets[0].getsockname()[1]
            url = f"ws://127.0.0.1:{port}/v1/session"
            env = dict(os.environ, FREEFALL_OWNER_TOKEN=token, FREEFALL_OWNER_BRAIN=url)
            process = await asyncio.create_subprocess_exec(
                str(client),
                "--brain",
                url,
                "--private",
                "notepad",
                "--mode",
                "background",
                "--seconds",
                "120",
                "--text",
                request,
                env=env,
            )
            try:
                exit_code = await process.wait()
            finally:
                if process.returncode is None:
                    process.terminate()
                    await process.wait()
    failure = check.failure()
    if failure is not None:
        print(f"Save unverified. {failure}", file=sys.stderr)
        return 1
    if exit_code:
        print("The file matches, but the Freefall session did not finish successfully.", file=sys.stderr)
        return exit_code
    print(f"Verified file and text at {check.path}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="absolute path to a new local text file")
    parser.add_argument("--text", required=True, help="expected text, including any intended whitespace")
    parser.add_argument("--model", default="qwen3-vl:8b-instruct", help="installed local Ollama vision model")
    parser.add_argument("--client", type=Path, default=DEFAULT_CLIENT, help="Windows client built from this checkout")
    parser.add_argument("--run", action="store_true", help="allow input in the private Notepad session")
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("this script requires Windows")
    if not args.output.is_absolute() or len(args.output.drive) != 2 or not args.output.drive.endswith(":"):
        parser.error("output must be an absolute path on a local drive")
    if args.output.exists():
        parser.error("choose a new output file")
    if not args.run:
        print(f"Would save and verify a new Notepad file at {args.output}. Pass --run to act.")
        return 0
    if not args.client.is_file():
        parser.error("build freefall-windows from this checkout or pass --client")
    return asyncio.run(save_note(args.client.resolve(), FileSaveCheck(args.output, args.text), args.model))


if __name__ == "__main__":
    raise SystemExit(main())
