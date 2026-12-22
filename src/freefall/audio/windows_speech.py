"""Windows' installed dictation recognizer, offline and without an API key.

The small .NET Framework helper consumes a bounded WAV on stdin. Audio is
never written to a file, put in process arguments or sent over the network.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
from pathlib import Path
import subprocess
import sys


def helper_path() -> Path:
    if sys.platform != "win32":
        raise RuntimeError("windows-speech is available only on Windows")
    source = Path(__file__).with_name("windows_speech.cs")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()[:16]
    directory = Path(os.environ["LOCALAPPDATA"]) / "Freefall" / "speech"
    directory.mkdir(parents=True, exist_ok=True)
    output = directory / f"dictation-{digest}.exe"
    if output.is_file():
        return output
    windows = Path(os.environ["WINDIR"])
    compiler = windows / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    assemblies = sorted((windows / "Microsoft.NET/assembly/GAC_MSIL/System.Speech").glob("*/System.Speech.dll"))
    if not compiler.is_file() or not assemblies:
        raise RuntimeError("Windows .NET Framework System.Speech is unavailable")
    result = subprocess.run(
        [str(compiler), "/nologo", "/target:exe", f"/reference:{assemblies[0]}", f"/out:{output}", str(source)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=30,
        creationflags=subprocess.CREATE_NO_WINDOW,
        check=False,
    )
    if result.returncode or not output.is_file():
        raise RuntimeError("could not prepare Windows offline dictation")
    return output


class WindowsSpeech:
    name = "windows-speech"
    key_missing = False

    def __init__(self, culture: str = "en-US"):
        self.culture = culture or "en-US"

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        from .stt import pcm_to_wav

        if not pcm:
            return ""
        if rate <= 0 or len(pcm) % 2 or len(pcm) > rate * 2 * 60:
            raise ValueError("Windows dictation requires PCM16 mono audio of at most 60 seconds")
        helper = await asyncio.to_thread(helper_path)
        process = await asyncio.create_subprocess_exec(
            str(helper),
            self.culture,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        try:
            async with asyncio.timeout(30):
                stdout, _stderr = await process.communicate(pcm_to_wav(pcm, rate))
            if process.returncode:
                raise RuntimeError(
                    f"Windows offline dictation failed; check that the {self.culture} speech recognizer is installed"
                )
            return stdout.decode("utf-8-sig").strip()
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
