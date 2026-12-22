"""An opt-in, one-utterance prompt for a local stdio client.

Only the person at the computer can open the microphone or share the result.
The MCP client gets no audio, partials, choice of backend or file access.
"""

import asyncio
from contextlib import aclosing

from ..audio.local_speech import LocalTranscription, is_local, problem
from ..audio.sources import mic_chunks
from ..audio.utterance import clean_transcript, heard_speech, is_stop
from ..audio.vad import EnergyVAD


class Dialog:
    """Pump Tk on the server's main thread without blocking MCP cancellation."""

    def __init__(self):
        import tkinter as tk
        from tkinter import ttk

        self.action = None
        self.release = None
        self.root = root = tk.Tk()
        root.title("Freefall · Voice input")
        root.protocol("WM_DELETE_WINDOW", lambda: self._choose("cancel"))
        root.bind("<Escape>", lambda _: self._choose("cancel"))
        root.bind("<KeyPress-F8>", self._press)
        root.bind("<KeyRelease-F8>", self._release)
        root.bind("<FocusOut>", self._lost_focus)
        box = ttk.Frame(root, padding=16)
        box.pack(fill="both", expand=True)
        self.label = ttk.Label(box, text="Microphone off. Hold F8 to talk, or click Record and pause to finish.")
        self.label.pack(anchor="w")
        self.preview = tk.Text(box, width=52, height=5, wrap="word", state="disabled", takefocus=False)
        self.preview.pack(fill="both", expand=True, pady=10)
        ttk.Label(box, text="Shared text goes to your MCP client and may reach its model.").pack(anchor="w")
        buttons = ttk.Frame(box, padding=(0, 12, 0, 0))
        buttons.pack(fill="x")
        self.record = ttk.Button(buttons, text="Record", command=lambda: self._choose("record"))
        self.record.pack(side="left")
        self.share = ttk.Button(buttons, text="Share text", state="disabled", command=lambda: self._choose("share"))
        self.share.pack(side="right")
        ttk.Button(buttons, text="Cancel", command=lambda: self._choose("cancel")).pack(side="right", padx=8)

    def _press(self, event) -> None:
        if event.state & 0x2000D:  # Shift, Ctrl, Alt (Tk reports Alt differently on Windows)
            return
        if self.release is None and self.record.instate(["!disabled"]):
            self.release = asyncio.Event()
            self._choose("record")

    def _release(self, event) -> None:
        if self.release:
            self.release.set()

    def _lost_focus(self, event) -> None:
        if self.release and not self.release.is_set():
            self._choose("cancel")

    def _choose(self, action: str) -> None:
        if self.action != "cancel":
            self.action = action

    def poll(self) -> str | None:
        self.root.update()
        action, self.action = self.action, None
        return action

    def recording(self) -> None:
        self.record.configure(state="disabled")
        finish = "Release F8" if self.release else "Pause"
        self.label.configure(text=f"Listening locally… {finish} to finish. Esc discards the recording.")

    def transcribing(self) -> None:
        self.label.configure(text="Microphone off. Transcribing on this computer…")

    def review(self, text: str) -> None:
        self.label.configure(text="Microphone off. Check the complete text before sharing.")
        self.preview.configure(state="normal")
        self.preview.insert("1.0", text)
        self.preview.configure(state="disabled")
        self.share.configure(state="normal")

    def close(self) -> None:
        self.root.destroy()


async def _record_held(release: asyncio.Event) -> bytes:
    if release.is_set():
        return b""
    held = bytearray()

    async def collect():
        async with aclosing(mic_chunks()) as stream:
            async for chunk, rate in stream:
                if release.is_set():
                    break
                held.extend(chunk)
                if len(held) >= 20 * rate * 2:
                    raise TimeoutError

    # A stalled device may never produce the next frame after key-up.
    reader = asyncio.create_task(collect())
    key_up = asyncio.create_task(release.wait())
    try:
        done, _ = await asyncio.wait((reader, key_up), return_when=asyncio.FIRST_COMPLETED)
        if reader in done:
            reader.result()
    finally:
        reader.cancel()
        key_up.cancel()
        await asyncio.gather(reader, key_up, return_exceptions=True)
    return bytes(held) if release.is_set() and heard_speech(held, 16000) else b""


async def record_once(release: asyncio.Event | None = None) -> bytes:
    """Close the device before inference. Never submit a cut-off request."""
    if release is not None:
        async with asyncio.timeout(20):
            return await _record_held(release)
    vad = EnergyVAD(hangover_ms=750, max_utterance_s=20)
    async with asyncio.timeout(20), aclosing(mic_chunks()) as stream:
        async for chunk, rate in stream:
            for event in vad.feed(chunk, emit_speech=False):
                if event.kind == "end":
                    if len(event.pcm) >= 20 * rate * 2:
                        raise TimeoutError
                    return event.pcm
    return b""


def _result(status: str, text: str = "") -> dict[str, str]:
    return {"status": status, "text": text}


class VoiceInput:
    def __init__(self, model: str):
        if not is_local(model):
            raise ValueError("MCP voice input requires an on-device speech model")
        self.model = model
        self.busy = False
        self.stopped = False

    def stop(self) -> None:
        self.stopped = True

    async def listen(self) -> dict[str, str]:
        if self.busy:
            return _result("busy")
        if why := problem(self.model):
            raise ValueError(why)
        self.busy, self.stopped = True, False
        try:
            async with asyncio.timeout(90):
                return await self._prompt(self.dialog())
        except TimeoutError:
            return _result("timeout")
        except Exception:
            # Neither device errors nor model errors are safe to forward verbatim.
            raise ValueError(
                "Voice input failed. Check Tk, the voice extra, microphone access and the local model."
            ) from None
        finally:
            self.busy = False

    def dialog(self) -> Dialog:
        return Dialog()

    async def _prompt(self, dialog: Dialog) -> dict[str, str]:
        task = None
        text = ""
        try:
            while not self.stopped:
                action = dialog.poll()
                if action == "cancel":
                    return _result("cancelled")
                if action == "record" and task is None:
                    dialog.recording()
                    task = asyncio.create_task(self._transcribe(dialog))
                elif action == "share" and text:
                    return _result("shared", text)
                if task and task.done() and not text:
                    text = task.result()
                    if not text:
                        return _result("silence")
                    if is_stop(text):
                        return _result("stop")
                    dialog.review(text)
                await asyncio.sleep(0.03)
            return _result("cancelled")
        finally:
            if task:
                task.cancel()
            dialog.close()
            if task:
                await asyncio.gather(task, return_exceptions=True)

    async def _transcribe(self, dialog: Dialog) -> str:
        pcm = await record_once(dialog.release)
        if not pcm or self.stopped:
            return ""
        dialog.transcribing()
        return clean_transcript(await LocalTranscription(self.model).transcribe(pcm, 16000))
