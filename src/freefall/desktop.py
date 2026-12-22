"""Windows push-to-talk desktop client. No microphone access until the hotkey."""

from __future__ import annotations

import asyncio
import ctypes
import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

from .audio import make_stt
from .audio.stream import Recording
from .config import Config
from .navigation import decide
from .windows_focus import focus_id, foreground, speech_profile

PROFILES = (
    "auto",
    "gigaam:v4-stream",
    "gigaam:v4",
    "gigaam-gguf:dev",
    "gigaam-gguf:dev-10k",
    "parakeet:v3",
    "whisper:small",
)
DIRS = {
    "gigaam:v4-stream": "FREEFALL_GIGAAM_STREAM_DIR",
    "gigaam:v4": "FREEFALL_GIGAAM_DIR",
    "gigaam-gguf:dev": "FREEFALL_GGUF_DIR",
    "gigaam-gguf:dev-10k": "FREEFALL_GGUF_DIR",
}
SETTINGS = Path.home() / ".freefall" / "desktop.json"


def local_servers():
    import httpx

    found = []
    with httpx.Client(timeout=1, trust_env=False) as client:
        for name, port, path, key, field in (
            ("Ollama", 11434, "api/tags", "models", "name"),
            ("LM Studio", 1234, "v1/models", "data", "id"),
        ):
            try:
                result = client.get(f"http://127.0.0.1:{port}/{path}").raise_for_status().json()
                names = [row[field][:80] for row in result[key][:12] if isinstance(row.get(field), str)]
                found.append(name + " · " + (", ".join(names) or "нет моделей"))
            except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError):
                continue
    return "\n".join(found) or "Локальные серверы не обнаружены"


def startup(enable):
    import winreg

    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_SET_VALUE
    ) as key:
        if enable:
            exe = Path(sys.executable).with_name("pythonw.exe")
            winreg.SetValueEx(
                key,
                "FreefallVoice",
                0,
                winreg.REG_SZ,
                subprocess.list2cmdline([str(exe), "-m", "freefall.desktop", "--tray"]),
            )
        else:
            try:
                winreg.DeleteValue(key, "FreefallVoice")
            except FileNotFoundError:
                pass


async def dictate(stt, stopped, cancelled, publish):
    import sounddevice as sd

    loop = asyncio.get_running_loop()
    chunks = asyncio.Queue()
    stream = Recording(stt, 16000, max_bytes=16000 * 2 * 31) if hasattr(stt, "create_stream") else None
    data = bytearray()
    last = 0

    def receive(block, frames, timing, status):
        loop.call_soon_threadsafe(chunks.put_nowait, None if status else bytes(block))

    try:
        with sd.RawInputStream(samplerate=16000, channels=1, blocksize=480, dtype="int16", callback=receive):
            while not stopped.is_set() and len(data) < 960000:
                async with asyncio.timeout(2):
                    pcm = await chunks.get()
                if pcm is None:
                    raise RuntimeError("Пропуск звука. Повторите команду.")
                data.extend(pcm)
                if stream:
                    stream.push(pcm)
                    if len(data) - last >= 3840:
                        last = len(data)
                        if stream.text:
                            publish(stream.text)
        if cancelled.is_set() or not data:
            return ""
        if len(data) >= 960000 and not stopped.is_set():
            raise RuntimeError("Достигнут предел 30 секунд. Команда отменена.")
        return await stream.finish() if stream else await stt.transcribe(bytes(data), 16000)
    finally:
        if stream:
            await stream.close()


async def one_command(stt, cancelled, publish, source):
    """Stop the microphone after the first stable scroll or first end of speech."""
    from contextlib import aclosing
    from .audio.voice import VoicePipeline
    from .decide.local import LocalDecider

    if not hasattr(stt, "create_stream"):
        raise ValueError("Для ранней команды выберите gigaam:v4-stream")
    first = asyncio.get_running_loop().create_future()

    def ready(text):
        if not first.done():
            first.set_result(text)

    pipe = VoicePipeline(stt, LocalDecider(), early_scroll=True, partial_every_s=0.08, on_intent=ready)

    async def frames():
        seen = 0
        async for chunk in source:
            if cancelled.is_set():
                return
            yield chunk
            for event in pipe.events[seen:]:
                if event.kind == "partial" and event.text:
                    publish(event.text)
                if event.kind in ("final", "ignored", "stt_error"):
                    return
            seen = len(pipe.events)

    async with aclosing(source):
        task = asyncio.create_task(pipe.run(frames()))
        try:
            done, _ = await asyncio.wait((task, first), timeout=10, return_when=asyncio.FIRST_COMPLETED)
            if task in done:
                await task
            if cancelled.is_set():
                return ""
            if first.done():
                return first.result()
            if not done:
                raise RuntimeError("Время ожидания истекло")
            if pipe.stt_failures:
                raise RuntimeError("Ошибка распознавания")
            return ""
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


class Desktop:
    def __init__(self, root):
        import tkinter as tk
        from tkinter import ttk
        from PIL import Image, ImageDraw
        from pystray import Icon, Menu, MenuItem

        self.root = root
        self.messages = queue.Queue()
        self.stopped = threading.Event()
        self.cancelled = threading.Event()
        self.busy = False
        self.model = None
        self.active = ""
        self.paths = {}
        root.title("Freefall · Голос")
        root.geometry("640x550")
        root.minsize(585, 510)
        root.configure(bg="#10161d")
        panel = tk.Frame(root, bg="#10161d", padx=26, pady=20)
        panel.pack(fill="both", expand=True)
        self.profile = tk.StringVar(value="auto")
        self.live = tk.BooleanVar()
        self.early = tk.BooleanVar()
        self.status = tk.StringVar(value="Удерживайте Ctrl + Shift + Пробел для записи")
        self.result = tk.StringVar()
        self.full_text = ""
        self.action = tk.StringVar(value="Esc отменяет запись. До 30 секунд.")
        try:
            cfg = json.loads(SETTINGS.read_text(encoding="utf8"))
            if cfg["profile"] in PROFILES:
                self.profile.set(cfg["profile"])
            self.paths = {k: v for k, v in cfg["paths"].items() if k in DIRS.values() and isinstance(v, str)}
            os.environ.update(self.paths)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass

        def label(**kw):
            tk.Label(panel, bg="#10161d", anchor="w", justify="left", wraplength=515, **kw).pack(fill="x", pady=4)

        label(text="Freefall   /   Голос", fg="#f1faf9", font=("Segoe UI", 21, "bold"))
        label(textvariable=self.status, fg="#78e4c9", font=("Segoe UI", 11))
        row = ttk.Frame(panel)
        row.pack(fill="x", pady=10)
        select = ttk.Combobox(row, textvariable=self.profile, values=PROFILES, state="readonly", font=("Segoe UI", 11))
        select.pack(side="left", fill="x", expand=True)
        select.bind("<<ComboboxSelected>>", lambda e: self.save())
        ttk.Button(row, text="Управление", command=self.folder).pack(side="right")
        ttk.Button(row, text="Прогреть", command=self.warm).pack(side="right")
        label(
            text="Авто · Dev в редакторах кода, потоковая v4 в остальных приложениях",
            fg="#afbdcb",
            font=("Segoe UI", 10),
        )
        transcript = tk.Text(
            panel,
            height=4,
            padx=10,
            pady=8,
            wrap="word",
            background="#1b2835",
            foreground="#f5f8fc",
            font=("Segoe UI", 12),
            relief="flat",
            state="disabled",
        )
        transcript.pack(fill="x", pady=6)

        def refresh(*args):
            transcript.configure(state="normal")
            transcript.delete("1.0", "end")
            transcript.insert("1.0", self.result.get())
            transcript.see("end")
            transcript.configure(state="disabled")

        self.result.trace_add("write", refresh)
        label(textvariable=self.action, fg="#afbdcb", font=("Segoe UI", 10))
        buttons = tk.Frame(panel, bg="#10161d")
        buttons.pack(side="bottom", fill="x", pady=8)
        for text, fn in [
            ("Копировать", self.copy),
            ("Серверы", self.servers),
            ("Автозапуск", self.autorun),
            ("В трей", root.withdraw),
            ("Выход", self.quit),
        ]:
            ttk.Button(buttons, text=text, command=fn).pack(side="left", expand=True)
        ttk.Checkbutton(
            panel,
            text="Выполнять навигацию в активном окне после отпускания клавиш",
            variable=self.live,
            command=self.confirm,
        ).pack(side="bottom", fill="x", pady=6)
        ttk.Checkbutton(
            panel,
            text="Одна команда · нажмите один раз, до 10 секунд, ранняя прокрутка (v4-stream)",
            variable=self.early,
            command=self.confirm_early,
        ).pack(side="bottom", fill="x", pady=6)
        icon = Image.new("RGB", (64, 64), "#10161d")
        ImageDraw.Draw(icon).line([(9, 17), (32, 47), (55, 17)], fill="#78e4c9", width=9)
        self.tray = Icon(
            "FreefallVoice",
            icon,
            "Freefall",
            Menu(
                MenuItem("Открыть", lambda: self.messages.put(("show", None)), default=True),
                MenuItem("Выход", lambda: self.messages.put(("quit", None))),
            ),
        )
        self.tray.run_detached()
        root.protocol("WM_DELETE_WINDOW", root.withdraw)
        self.registered = bool(ctypes.windll.user32.RegisterHotKey(None, 1801, 0x4006, 32))
        if not self.registered:
            self.status.set("Сочетание Ctrl + Shift + Пробел занято")
        self.was_down = False
        root.after(30, self.poll)

    def save(self):
        SETTINGS.parent.mkdir(exist_ok=True, parents=True)
        SETTINGS.write_text(json.dumps({"profile": self.profile.get(), "paths": self.paths}), encoding="utf8")

    def warm(self):
        if self.busy:
            return
        spec = speech_profile(self.profile.get(), "")
        self.busy = True
        self.status.set("Подготовка · " + spec)

        def run():
            try:
                model = make_stt(spec, Config())
                asyncio.run(model.transcribe(bytes(32000), 16000))
                self.model = model
                self.active = spec
                status = "Готово · " + spec
            except Exception as exc:
                status = str(exc)
            self.messages.put(("end", status))

        threading.Thread(target=run, daemon=True).start()

    def folder(self):
        from tkinter.filedialog import askdirectory

        from tkinter.messagebox import askokcancel
        from .audio import local_speech

        spec = self.profile.get()
        if self.busy:
            return
        if spec in local_speech.MODELS:
            remove = local_speech.installed(spec)
            label = "Удалить" if remove else "Загрузить"
            if not askokcancel("Модель", f"{label} {spec}?"):
                return
            self.busy = True
            self.model = None
            self.active = ""
            self.status.set(label + " · " + spec)

            def manage():
                try:
                    if remove:
                        folder = local_speech.model_dir(spec)
                        if folder.is_symlink() or folder.resolve() != folder.absolute():
                            raise ValueError("Проверьте папку модели")
                        for filename in local_speech.MODELS[spec].files:
                            (folder / filename).unlink(missing_ok=True)
                    else:
                        local_speech.install(spec)
                    self.messages.put(("end", "Модель удалена" if remove else "Модель установлена"))
                except Exception as exc:
                    self.messages.put(("end", str(exc)))

            threading.Thread(target=manage, daemon=True).start()
            return
        key = DIRS.get(spec)
        if not key or self.busy:
            self.status.set("Выберите конкретную модель GigaAM вне записи")
            return
        path = askdirectory()
        if path:
            self.paths[key] = os.environ[key] = path
            self.active = ""
            self.save()
            self.status.set("Папка сохранена")

    def copy(self):
        if self.result.get():
            self.root.clipboard_clear()
            self.root.clipboard_append(self.full_text)

    def servers(self):
        threading.Thread(target=lambda: self.messages.put(("servers", local_servers())), daemon=True).start()

    def autorun(self):
        from tkinter.messagebox import askyesnocancel

        enabled = askyesnocancel("Автозапуск", "Запускать Freefall при входе в Windows? Нет — отключить.")
        if enabled is not None:
            if enabled:
                self.paths.update({k: os.environ[k] for k in DIRS.values() if os.environ.get(k)})
                self.save()
            startup(enabled)

    def confirm_early(self):
        from tkinter.messagebox import askokcancel

        if self.early.get():
            self.early.set(
                askokcancel(
                    "Одна команда",
                    "После нажатия микрофон работает до 10 секунд. Прокрутка может начаться до конца речи. Продолжение команды будет отброшено.",
                )
            )
        if self.early.get():
            self.profile.set("gigaam:v4-stream")
        self.status.set(self.hint())

    def hint(self):
        return (
            "Нажмите Ctrl + Shift + Пробел один раз"
            if self.early.get()
            else "Удерживайте Ctrl + Shift + Пробел для записи"
        )

    def confirm(self):
        from tkinter.messagebox import askokcancel

        if self.live.get():
            self.live.set(
                askokcancel(
                    "Навигация",
                    "Разрешить прокрутку, смену вкладок и масштаб только для этого сеанса? Freefall будет захватывать экран при выполнении команды.",
                )
            )

    def quit(self):
        self.cancelled.set()
        self.stopped.set()
        if self.registered:
            ctypes.windll.user32.UnregisterHotKey(None, 1801)
        self.tray.stop()
        self.root.destroy()

    def poll(self):
        from tkinter.messagebox import showinfo

        while not self.messages.empty():
            kind, value = self.messages.get()
            if kind == "quit":
                self.quit()
                return
            if kind == "show":
                self.root.deiconify()
            elif kind == "servers":
                showinfo("Локальные модели", value)
            elif kind == "text":
                self.result.set(value)
                self.full_text = value
                preview = decide(value)
                self.action.set("Предварительно · " + preview.action.value if preview else "")
            elif kind == "end":
                self.busy = False
                self.status.set(self.hint())
                self.action.set(value[:190])

        def pressed(key):
            return bool(ctypes.windll.user32.GetAsyncKeyState(key) & 0x8000)

        down = self.registered and all(pressed(key) for key in (17, 16, 32))
        if self.busy and pressed(27):
            self.cancelled.set()
            self.stopped.set()
        if self.was_down and not down:
            self.stopped.set()
        if down and not self.was_down and not self.busy and "--smoke" not in sys.argv:
            self.busy = True
            self.stopped.clear()
            self.cancelled.clear()
            self.status.set(
                "Одна команда · Esc для отмены" if self.early.get() else "Запись · отпустите клавиши для завершения"
            )
            self.result.set("")
            self.full_text = ""
            self.action.set("")
            threading.Thread(
                target=self.worker, args=(self.profile.get(), self.live.get(), self.early.get()), daemon=True
            ).start()
        self.was_down = down
        self.root.after(30, self.poll)

    def worker(self, profile, live, early):
        try:
            target = foreground()
            spec = speech_profile(profile, target[2])
            if self.active != spec:
                self.model = make_stt(spec, Config())
                self.active = spec
            focus = []

            def probe():
                try:
                    focus.append(focus_id())
                except Exception:
                    pass

            if live:
                threading.Thread(target=probe, daemon=True).start()

            def publish(value):
                self.messages.put(("text", value))

            if early:
                from .audio import mic_chunks

                text = asyncio.run(one_command(self.model, self.cancelled, publish, mic_chunks()))
            else:
                text = asyncio.run(dictate(self.model, self.stopped, self.cancelled, publish))
            self.messages.put(("text", "" if self.cancelled.is_set() else text))
            decision = decide(text)
            if self.cancelled.is_set():
                status = "Отменено"
            elif not text:
                status = "Команда не распознана"
            elif not decision:
                status = f"{spec} · Диктовка без действий"
            elif not live:
                status = f"Предпросмотр · {decision.action.value}"
            elif not focus or target != foreground() or target[1] == os.getpid() or focus[0] != focus_id():
                status = "Цель изменилась или недоступна. Действие отменено."
            else:
                status = self.dispatch(decision.action.value, target, focus[0])
        except Exception as exc:
            status = str(exc) or type(exc).__name__
        self.messages.put(("end", status))

    def dispatch(self, action, target, element):
        # Wait for the initiating modifiers to be released so they cannot alter a shortcut.
        for _ in range(50):
            if not any(ctypes.windll.user32.GetAsyncKeyState(k) & 0x8000 for k in (16, 17, 18, 32)):
                break
            time.sleep(0.02)
        else:
            return "Отпустите клавиши и повторите"
        if self.cancelled.is_set() or target != foreground():
            return "Отменено"
        env = dict(os.environ, FREEFALL_NAV_TARGET=json.dumps([target, element]), PYTHONUTF8="1")
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "freefall",
                "run",
                "--local-navigation",
                "--text",
                action,
                "--live",
                "--yes-live",
                "--decider",
                "local",
            ],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        return ("Выполнено · " if not proc.returncode else "Остановлено · ") + action


def main():
    if sys.platform != "win32":
        raise SystemExit("Windows required")
    import tkinter as tk

    root = tk.Tk()
    app = Desktop(root)
    if "--tray" in sys.argv:
        root.withdraw()
    if "--smoke" in sys.argv:
        root.withdraw()
        root.after(700, app.quit)
    root.mainloop()


if __name__ == "__main__":
    main()
