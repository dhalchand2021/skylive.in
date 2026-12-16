"""Small native Windows desktop shell for Freefall's existing Python client.

The shell deliberately starts in dry-run mode, passes provider credentials in
the child's environment and asks before each high-risk action. Stopping sends
a control event; closing the parent pipe also cancels the child.
"""
from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import sys
import threading
from pathlib import Path
from tkinter import messagebox, ttk
import tkinter as tk

from .config import CONFIG_PATHS, Config, load_config, split_spec

_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


def settings_path() -> Path:
    """Per-user UI preferences; API keys are never written here."""
    from .paths import user_config_path

    return user_config_path().with_name("desktop.json")


def _saved_preferences() -> dict[str, str]:
    try:
        value = json.loads(settings_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(value, dict):
        return {}
    return {
        key: value[key].strip()
        for key in ("provider", "decider")
        if isinstance(value.get(key), str) and value[key].strip()
    }


def save_preferences(provider: str, decider: str) -> Path:
    """Atomically save only model names, never key values."""
    provider, decider = provider.strip(), decider.strip()
    if not provider or not decider:
        raise ValueError("provider and decider cannot be empty")
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    contents = json.dumps({"provider": provider, "decider": decider}, indent=2) + "\n"
    try:
        temporary.write_text(contents, encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def initial_preferences() -> tuple[str, str]:
    cfg = load_config()
    defaults = Config()
    provider = cfg.provider
    decider = cfg.decider

    # A clean install opens in the offline Demo instead of presenting an
    # unreachable cloud model. Existing config and environment selections win.
    configured = any(path.is_file() for path in CONFIG_PATHS) or "FREEFALL_PROVIDER" in os.environ
    if not configured and provider == defaults.provider and not cfg.api_key("openrouter"):
        provider = "fake:demo"
    if decider == defaults.decider and not cfg.api_key("openai"):
        decider = "local"

    saved = _saved_preferences()
    provider = saved.get("provider", provider)
    decider = saved.get("decider", decider)
    return provider, decider


def build_request(task: str, provider: str, decider: str, *, live: bool = False,
                  display: int = 1, voice: bool = False) -> dict:
    """Task data travels over the child's stdin, never through a shell."""
    task = task.strip()
    if not task and not voice:
        raise ValueError("enter a task first")
    return dict(type="start", text=task, provider=provider.strip(), decider=decider.strip(),
                live=live, display=display, voice=voice)


def _python_console() -> str:
    """Use python.exe even when the desktop shortcut runs pythonw.exe."""
    executable = Path(sys.executable)
    if executable.name.lower() == "pythonw.exe":
        console = executable.with_name("python.exe")
        if console.is_file():
            return str(console)
    return sys.executable


def worker_command() -> list[str]:
    if getattr(sys, "frozen", False):
        executable = Path(sys.executable).with_name("FreefallWorker.exe")
        if not executable.is_file():
            raise FileNotFoundError("FreefallWorker.exe is missing; extract the complete application folder")
        return [str(executable)]
    return [_python_console(), "-m", "freefall.windows_worker"]


def credential_environment(provider: str, decider: str, *, include_stt: bool = False) -> dict[str, str]:
    """Saved credentials are handed only to the worker, never logged."""
    from .cli import _key_vendor
    from .windows_credentials import get_key

    cfg = load_config()
    env = os.environ.copy()
    for spec in (provider, decider, *((cfg.stt,) if include_stt else ())):
        vendor = _key_vendor(spec)
        for name in cfg.key_envs.get(vendor or "", []):
            if name in env:
                break
            value = get_key(name)
            if value:
                env[name] = value
                break
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


class FreefallDesktop:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Freefall for Windows")
        self.root.geometry("920x820")
        self.root.minsize(790, 720)
        self.events: queue.Queue[tuple[str, object]] = queue.Queue()
        self.process: subprocess.Popen[str] | None = None
        self._closing = False
        self._stop_requested = False
        self._write_lock = threading.Lock()
        self._confirmation_dialog: tk.Toplevel | None = None

        style = ttk.Style(root)
        if "vista" in style.theme_names():
            style.theme_use("vista")

        provider, decider = initial_preferences()
        self.provider = tk.StringVar(value=provider)
        self.decider = tk.StringVar(value=decider)
        self.live = tk.BooleanVar(value=False)
        self.voice = tk.BooleanVar(value=False)
        self.display = tk.StringVar(value="1")
        self.key = tk.StringVar()
        self.key_vendor = tk.StringVar(value="openrouter")
        self.status = tk.StringVar(value="Ready · dry-run is selected")

        outer = ttk.Frame(root, padding=(28, 22))
        outer.pack(fill="both", expand=True)
        ttk.Label(outer, text="Freefall", font=("Segoe UI", 24, "bold")).pack(anchor="w")
        ttk.Label(
            outer,
            text="Describe a task. Freefall observes the selected display and plans the steps.",
            wraplength=790,
        ).pack(anchor="w", pady=(4, 14))

        ttk.Label(outer, text="Task").pack(anchor="w")
        self.task = tk.Text(outer, height=5, wrap="word", font=("Segoe UI", 11), undo=True)
        self.task.pack(fill="x", pady=(5, 14))
        self.task.insert("1.0", "Show me a dry run")

        models = ttk.Frame(outer)
        models.pack(fill="x")
        models.columnconfigure(1, weight=1)
        ttk.Label(models, text="Planner model").grid(row=0, column=0, sticky="w", padx=(0, 10), pady=4)
        ttk.Combobox(
            models,
            textvariable=self.provider,
            values=("fake:demo", "openrouter:google/gemini-3.1-flash-lite", "openai:gpt-6-luna", "ollama:llama3"),
        ).grid(row=0, column=1, sticky="ew", pady=4)
        ttk.Label(models, text="Safety checker").grid(row=1, column=0, sticky="w", padx=(0, 10), pady=4)
        ttk.Combobox(
            models,
            textvariable=self.decider,
            values=("local", "openai:gpt-6-luna", "structured:openrouter:google/gemini-3.1-flash-lite"),
        ).grid(row=1, column=1, sticky="ew", pady=4)

        ttk.Label(models, text="Saved API key").grid(row=2, column=0, sticky="w", padx=(0, 10), pady=4)
        credentials = ttk.Frame(models)
        credentials.grid(row=2, column=1, sticky="ew", pady=4)
        ttk.Combobox(credentials, textvariable=self.key_vendor, width=17, state="readonly",
                     values=("openrouter", "openai", "anthropic", "gemini", "openai-compatible",
                             "typesafe", "deepgram", "dashscope")).pack(side="left", padx=(0, 6))
        ttk.Entry(credentials, textvariable=self.key, show="•").pack(side="left", fill="x", expand=True)
        ttk.Button(credentials, text="Save key", command=self._save_key).pack(side="left", padx=(8, 0))
        ttk.Button(credentials, text="Forget key", command=self._forget_key).pack(side="left", padx=(4, 0))

        capture = ttk.Frame(outer)
        capture.pack(fill="x", pady=(8, 0))
        ttk.Label(capture, text="Display").pack(side="left")
        self.display_choice = ttk.Combobox(capture, textvariable=self.display, width=5, state="readonly", values=("1",))
        self.display_choice.pack(side="left", padx=(8, 16))
        self.refresh_displays()
        ttk.Checkbutton(capture, text="Use microphone (voice extra + STT key required)", variable=self.voice).pack(side="left")

        controls = ttk.Frame(outer)
        controls.pack(fill="x", pady=(12, 5))
        self.live_check = ttk.Checkbutton(
            controls,
            text="Allow live mouse and keyboard input for the next run",
            variable=self.live,
        )
        self.live_check.pack(side="left")
        ttk.Button(controls, text="Save model choices", command=self._save_preferences).pack(side="right")
        ttk.Label(
            outer,
            text=(
                "Dry-run is the default and sends no input. Live mode uses the Windows input hook: "
                "Esc twice stops, and your physical mouse or keyboard input pauses the agent. "
                "High-risk actions ask before they run. Saved keys use Windows Credential Manager."
            ),
            wraplength=790,
        ).pack(anchor="w", pady=(2, 12))

        actions = ttk.Frame(outer)
        actions.pack(fill="x", pady=(0, 12))
        self.start_button = ttk.Button(actions, text="Start dry-run", command=self._start)
        self.start_button.pack(side="left")
        self.stop_button = ttk.Button(actions, text="Stop gracefully", command=self._stop, state="disabled")
        self.stop_button.pack(side="left", padx=(8, 0))
        ttk.Button(actions, text="Quit", command=self._close).pack(side="left", padx=(8, 0))
        ttk.Label(actions, textvariable=self.status).pack(side="right")

        ttk.Label(outer, text="Activity").pack(anchor="w")
        log_frame = ttk.Frame(outer)
        log_frame.pack(fill="both", expand=True, pady=(5, 0))
        self.log = tk.Text(log_frame, state="disabled", wrap="word", font=("Consolas", 9), height=10)
        scrollbar = ttk.Scrollbar(log_frame, orient="vertical", command=self.log.yview)
        self.log.configure(yscrollcommand=scrollbar.set)
        self.log.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self.log_line("Model keys are not stored in the desktop settings file.")

        from .windows_shell import NativeShell

        self.shell = NativeShell(lambda action: self.events.put(("shell", action)))
        self.shell.start()
        self.root.protocol("WM_DELETE_WINDOW", self._hide)
        self.live.trace_add("write", lambda *_: self._update_start_label())
        self.root.after(100, self._drain_events)

    def refresh_displays(self) -> None:
        from .capture.displays import list_displays

        try:
            displays = list_displays()
        except OSError:
            displays = []
        self.display_choice.configure(values=tuple(str(i + 1) for i in range(len(displays))) or ("1",))

    def _update_start_label(self) -> None:
        if self.process is None:
            self.start_button.configure(text="Start live run" if self.live.get() else "Start dry-run")

    def _key_name(self) -> str:
        from .cli import _key_vendor

        names = Config().key_envs.get(self.key_vendor.get(), [])
        if not names:
            raise ValueError("Choose a key provider first")
        return names[0]

    def _save_key(self) -> None:
        from .windows_credentials import set_key

        try:
            set_key(self._key_name(), self.key.get())
        except (OSError, ValueError, RuntimeError) as exc:
            messagebox.showerror("Could not save key", str(exc), parent=self.root)
            return
        self.key.set("")
        self.status.set("Key saved in Windows Credential Manager")

    def _forget_key(self) -> None:
        from .windows_credentials import delete_key

        try:
            delete_key(self._key_name())
        except (OSError, ValueError, RuntimeError) as exc:
            messagebox.showerror("Could not forget key", str(exc), parent=self.root)
            return
        self.key.set("")
        self.status.set("Saved planner key removed")

    def log_line(self, text: str) -> None:
        text = _ANSI.sub("", text).rstrip("\r\n")
        if not text:
            return
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        lines = int(self.log.index("end-1c").split(".")[0])
        if lines > 500:
            self.log.delete("1.0", f"{lines - 500}.0")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _save_preferences(self) -> None:
        try:
            path = save_preferences(self.provider.get(), self.decider.get())
        except (OSError, ValueError) as exc:
            messagebox.showerror("Could not save settings", str(exc), parent=self.root)
            return
        self.status.set(f"Model choices saved to {path}")

    def _start(self) -> None:
        if self.process is not None and self.process.poll() is None:
            return
        task = self.task.get("1.0", "end").strip()
        try:
            request = build_request(task, self.provider.get(), self.decider.get(), live=self.live.get(),
                                    display=int(self.display.get()), voice=self.voice.get())
        except ValueError as exc:
            messagebox.showinfo("Enter a task", str(exc), parent=self.root)
            return

        if self.live.get():
            if split_spec(self.provider.get())[0] == "fake":
                messagebox.showinfo("Choose a model", "Demo is scripted and only runs in dry-run.", parent=self.root)
                return
            if not messagebox.askokcancel("Allow live input for this task?",
                    "Freefall will control your mouse and keyboard. The selected model receives frames of "
                    "the entire selected display. Esc twice stops the task. Continue?", parent=self.root):
                return
        try:
            env = credential_environment(self.provider.get(), self.decider.get(), include_stt=self.voice.get())
            self.process = subprocess.Popen(
                worker_command(),
                cwd=Path.home(),
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            self._send(request)
        except (OSError, ValueError, RuntimeError) as exc:
            self.process = None
            messagebox.showerror("Could not start Freefall", str(exc), parent=self.root)
            return

        self._stop_requested = False
        self.start_button.configure(state="disabled", text="Run in progress")
        self.stop_button.configure(state="normal")
        self.status.set("Live run · Esc twice stops" if self.live.get() else "Dry-run · no input will be injected")
        self.log_line(f"Started {'live' if self.live.get() else 'dry-run'} task.")
        threading.Thread(target=self._read_child, args=(self.process,), name="freefall-output", daemon=True).start()

    def _read_child(self, process: subprocess.Popen[str]) -> None:
        assert process.stdout is not None
        for line in process.stdout:
            try:
                event = json.loads(line)
                if not isinstance(event, dict):
                    raise ValueError
            except ValueError:
                self.events.put(("line", line))
                continue
            if event.get("type") == "log":
                self.events.put(("line", event.get("text", "")))
            elif event.get("type") == "confirm":
                self.events.put(("confirm", event))
        self.events.put(("exit", process.wait()))

    def _send(self, message: dict) -> None:
        process = self.process
        if process is None or process.stdin is None or process.poll() is not None:
            raise OSError("Task process is no longer running")
        with self._write_lock:
            process.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
            process.stdin.flush()

    def _answer_confirmation(self, prompt: dict) -> None:
        process = self.process
        if process is None or process.poll() is not None or process.stdin is None:
            return
        if self._confirmation_dialog:
            self._confirmation_dialog.destroy()
        dialog = tk.Toplevel(self.root)
        self._confirmation_dialog = dialog
        dialog.title("Confirm action · Freefall")
        dialog.transient(self.root)
        ttk.Label(dialog, text=f"{prompt.get('action', '')}\n\n{prompt.get('reason', '')}",
                  padding=22, wraplength=550).pack()
        buttons = ttk.Frame(dialog, padding=(20, 0, 20, 20))
        buttons.pack(fill="x")

        def answer(approved: bool) -> None:
            if self._confirmation_dialog is not dialog:
                return
            self._confirmation_dialog = None
            dialog.destroy()
            try:
                self._send(dict(type="confirm", id=prompt.get("id"), approved=approved))
            except OSError:
                self.log_line("The confirmation channel closed before the answer was sent.")

        ttk.Button(buttons, text="Cancel action", command=lambda: answer(False)).pack(side="right")
        ttk.Button(buttons, text="Allow this action", command=lambda: answer(True)).pack(side="right", padx=8)
        dialog.protocol("WM_DELETE_WINDOW", lambda: answer(False))
        dialog.after(59000, lambda: answer(False))
        dialog.lift()

    def _drain_events(self) -> None:
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == "line":
                    self.log_line(str(value))
                elif kind == "confirm":
                    self._answer_confirmation(value)
                elif kind == "shell":
                    if value == "show":
                        self.root.deiconify()
                        self.root.lift()
                    elif value == "stop":
                        self._stop()
                    elif value == "quit":
                        self._close()
                elif kind == "exit":
                    self.log_line(f"Run finished (exit code {value}).")
                    self.process = None
                    if self._confirmation_dialog:
                        self._confirmation_dialog.destroy()
                        self._confirmation_dialog = None
                    self.live.set(False)
                    self.start_button.configure(state="normal", text="Start dry-run")
                    self.stop_button.configure(state="disabled")
                    self.status.set("Ready · dry-run is selected" if not self._closing else "Stopped; input handles released")
                    if self._closing:
                        self.shell.stop()
                        self.root.destroy()
                        return
        except queue.Empty:
            pass
        self.root.after(100, self._drain_events)

    def _stop(self) -> None:
        process = self.process
        if process is None or process.poll() is not None or self._stop_requested:
            return
        try:
            self._send({"type": "stop"})
        except OSError as exc:
            self.log_line(f"Stop message could not be sent: {exc}. Closing the task control pipe.")
            if process.stdin:
                process.stdin.close()
        else:
            self._stop_requested = True
            self.status.set("Stopping · waiting for input handles to release")
            self.log_line("Graceful stop requested. Waiting for the run to release held input.")

    def _close(self) -> None:
        if self.process is None or self.process.poll() is not None:
            self.shell.stop()
            self.root.destroy()
            return
        self._closing = True
        self._stop()
        self.status.set("Stopping before the window closes · press Esc twice if needed")

    def _hide(self) -> None:
        # NativeShell reports whether its icon is available. If it isn't, keep
        # a visible route to stop/quit rather than hiding an unreachable app.
        if getattr(self.shell, "available", False):
            self.root.withdraw()
        else:
            self._close()


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Freefall for Windows")
    parser.add_argument("--self-test", type=Path, metavar="REPORT", help="create a hidden UI, check native integration and exit")
    args = parser.parse_args()
    if sys.platform != "win32":
        print("The Freefall desktop shell is available on Windows.", file=sys.stderr)
        return 2
    from ._win32 import ensure_dpi_aware

    ensure_dpi_aware()
    root = tk.Tk()
    if args.self_test:
        root.withdraw()
    app = FreefallDesktop(root)
    if args.self_test:
        def inspect() -> None:
            result = {
                "ui": "created", "mode": "live" if app.live.get() else "dry-run",
                "worker": worker_command(), "tray_available": bool(getattr(app.shell, "available", False)),
                "start_button": str(app.start_button["state"]), "stop_button": str(app.stop_button["state"]),
            }
            args.self_test.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            app._close()
        root.after(500, inspect)
    try:
        root.mainloop()
    finally:
        if app.process is not None and app.process.stdin:
            app.process.stdin.close()
        app.shell.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
