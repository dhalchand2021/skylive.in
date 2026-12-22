#!/usr/bin/env python3
"""Freefall prompt window for Linux (GTK 4).

`Freefall.AppImage prompt` runs this with the system Python, which has
PyGObject; the bundled Python does not. AppRun sets FREEFALL_PY (the bundled
brain Python) and FREEFALL_CLIENT (freefall-linux).

The window starts its own brain on a free loopback port with the ChatGPT plan
provider (the user's Codex CLI) and gpt-6-luna: Codex refuses its newest
models (gpt-6.2-astra, gpt-6.3-astra) inside Freefall, and `chatgpt:default`
takes the user's Codex default, which may be one of them. That way it never
meets another brain or a port conflict. The brain exits with the window: it gets FREEFALL_EXIT_WITH_APP=1
and a stdin pipe that closes when this process ends, even on a crash. Each
question is one dry-run, full-screen client run; nothing reaches the screen
before the user asks.
"""

import collections
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
from pathlib import Path

BRAIN_CODE = "import sys; from freefall.cli import main; sys.argv[0] = 'freefall-brain'; sys.exit(main())"
LOGIN_CODE = (
    "from freefall.config import load_config; from freefall.providers import chatgpt as c; "
    "p = c.find_codex(load_config()); print(c.login_status(p) if p else 'missing')"
)
PROVIDER = "chatgpt:gpt-6-luna"
READY = "brain listening on "
SECONDS = 120  # one question; Codex can take a while to answer
CONSENT_FILE = "client-consent.json"
HOSTED_NONE = "hosted services: none,"
HOSTED_TO = "hosted services the brain sends screen, text or audio to: "
CONSENT_NEEDED = "needs your yes before the first frame"

PROVIDER_NOTE = "Screenshots of your full screen go to ChatGPT (OpenAI) through your Codex sign-in."
LOGIN_PROBLEMS = {
    "signed-out": "Codex is not signed in. Run `codex login` in a terminal, then close this window and open Freefall again.",
    "missing": "Freefall needs the Codex CLI. Install it, run `codex login`, then close this window and open Freefall again.",
}
CLOSING = ("stopped: ", "released: ")  # the client's last lines, after the replies
TASK_FAILED = re.compile(r"\btask \S+ [\w-]+: (.+)")  # error, timeout, refused, max_turns, ...


def free_port() -> int:
    """A loopback port nothing listens on right now."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def brain_argv(py: str, port: int) -> list[str]:
    return [
        py,
        "-I",
        "-c",
        BRAIN_CODE,
        "serve",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--provider",
        PROVIDER,
        "--only-named-hosted",
    ]


def client_argv(client: str, port: int, text: str | None = None, *, yes: bool = False) -> list[str]:
    argv = [client, "--brain", f"ws://127.0.0.1:{port}/v1/session"]
    if text is None:
        return argv
    argv.extend(["--text", text, "--seconds", str(SECONDS)])
    if yes:
        argv.append("--yes")
    return argv


def disclosure_line(stdout: str) -> str:
    """The hosted-services line from `freefall-linux`, or empty if absent."""
    for line in stdout.splitlines():
        if line.startswith((HOSTED_NONE, HOSTED_TO)):
            return line
    return ""


def recipients_from_disclosure(stdout: str) -> list[str] | None:
    """Hosted recipient names from the client's disclosure line; None when missing."""
    line = disclosure_line(stdout)
    if not line:
        return None
    if line.startswith(HOSTED_NONE):
        return []
    out = []
    for part in line[len(HOSTED_TO) :].split("; "):
        name = part.rsplit(" (", 1)[0].strip()
        if name:
            out.append(name)
    return out


def consent_path() -> Path:
    return Path.home() / ".freefall" / CONSENT_FILE


def accepted_recipients(path: Path | None = None) -> set[str] | None:
    """The recipient set saved by `freefall-linux`, or None before the first yes."""
    target = path or consent_path()
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    accepted = data.get("accepted") if isinstance(data, dict) else None
    if not isinstance(accepted, list) or not all(isinstance(x, str) for x in accepted):
        return None
    return set(accepted)


def needs_consent(recipients: list[str] | None, path: Path | None = None) -> bool:
    """True when the user has not yet accepted every recipient (matches core consent.rs)."""
    if recipients is None:
        return True
    accepted = accepted_recipients(path)
    if accepted is None:
        return True
    return any(r not in accepted for r in recipients)


def consent_question(recipients: list[str] | None, accepted: set[str] | None = None) -> str:
    """Plain question shown in the window before the first screen capture."""
    if recipients is None:
        whom = "the configured model provider"
    elif not recipients:
        whom = "the brain on this computer (no hosted service)"
    else:
        whom = ", ".join(recipients)
    extra = ""
    if accepted is not None and recipients:
        new = [r for r in recipients if r not in accepted]
        if new:
            extra = f" New since you last accepted: {', '.join(new)}."
    return (
        f"Freefall sends your screen and your question to {whom} while a run lasts.{extra} "
        "No screen is sent before you accept."
    )


def consent_required(stderr: str) -> bool:
    """True when the client stopped because consent is needed before the first frame."""
    return CONSENT_NEEDED in stderr


def login_problem(state: str) -> str | None:
    """None when Codex can answer, else what the user must do."""
    return LOGIN_PROBLEMS.get(state.strip())


def stopped_by_user(stdout: str) -> bool:
    """The user's stop shortcut (Esc twice) ended the run; the client still exits 0."""
    return any(line.startswith("stopped: ") for line in stdout.splitlines())


def answer_text(stdout: str) -> str:
    """The model's replies. The client prints each reply once after `say: `,
    so a reply with line breaks goes on over lines with no prefix."""
    lines = stdout.splitlines()
    start = next((i for i, line in enumerate(lines) if line.startswith("say: ")), len(lines))
    said = [line[5:] if line.startswith("say: ") else line for line in lines[start:]]
    while said and said[-1].startswith(CLOSING):
        said.pop()
    return "\n".join(said)


def error_text(stderr: str) -> str:
    """The client's `error: ` line, or its last line when it failed early."""
    lines = [line for line in stderr.splitlines() if line.strip()]
    errors = [line[7:] for line in lines if line.startswith("error: ")]
    return errors[-1] if errors else (lines[-1] if lines else "")


def brain_error(lines) -> str:
    """The brain's last failure reason (a refused model, an expired Codex
    sign-in, a time limit), cut short; the client only says the task stopped."""
    for line in reversed(list(lines)):
        if m := TASK_FAILED.search(line):
            return m[1][:300]
        if "error: " in line:
            return line.split("error: ", 1)[1][:300]
    return ""


def child_env() -> dict[str, str]:
    env = dict(os.environ, PYTHONNOUSERSITE="1")
    env.pop("FREEFALL_OWNER_TOKEN", None)
    env.pop("FREEFALL_OWNER_BRAIN", None)
    return env


class Brain:
    """The window's own brain. `start` blocks until it listens or fails."""

    def __init__(self, py: str):
        self.py = py
        self.port = 0
        self.token = ""
        self.proc: subprocess.Popen | None = None
        self.lines: collections.deque[str] = collections.deque(maxlen=50)

    def client_env(self) -> dict[str, str]:
        """Environment for `freefall-linux` talking to this brain."""
        env = child_env()
        if self.token and self.port:
            env["FREEFALL_OWNER_TOKEN"] = self.token
            env["FREEFALL_OWNER_BRAIN"] = f"ws://127.0.0.1:{self.port}/v1/session"
        return env

    def start(self, timeout: float = 30) -> str | None:
        """None when ready, else why it did not start."""
        self.port = free_port()
        self.token = secrets.token_hex(32)
        env = dict(child_env(), FREEFALL_EXIT_WITH_APP="1", FREEFALL_OWNER_TOKEN=self.token)
        self.proc = subprocess.Popen(
            brain_argv(self.py, self.port),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            env=env,
        )
        out = self.lines
        ready = threading.Event()

        def read():
            assert self.proc and self.proc.stdout
            for line in self.proc.stdout:
                out.append(line.rstrip())
                if line.startswith(READY):
                    ready.set()
            ready.set()  # exited

        threading.Thread(target=read, daemon=True).start()
        ready.wait(timeout)
        if self.proc.poll() is None and any(line.startswith(READY) for line in out):
            return None
        self.stop()
        return out[-1] if out else "the brain did not start"

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        if self.proc:  # SIGTERM skips the brain's own cleanup of its control socket
            (Path.home() / ".freefall" / f"control-{self.port}.sock").unlink(missing_ok=True)
        self.token = ""


def main() -> int:
    py, client = os.environ.get("FREEFALL_PY"), os.environ.get("FREEFALL_CLIENT")
    if not py or not client:
        print("run this through the AppImage: Freefall.AppImage prompt", file=sys.stderr)
        return 2
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        from gi.repository import GLib, Gtk
    except (ImportError, ValueError):
        print("the prompt window needs GTK 4 and PyGObject (Arch: pacman -S gtk4 python-gobject)", file=sys.stderr)
        return 1

    brain = Brain(py)
    state = {"run": None, "ready": False, "login_ok": False, "recipients": None, "accept_once": False}
    app = Gtk.Application(application_id="dev.freefall.Prompt")

    def activate(app):
        if app.get_active_window():  # launched again: one window, one brain
            app.get_active_window().present()
            return
        win = Gtk.ApplicationWindow(application=app, title="Freefall", default_width=520, default_height=440)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for side in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{side}")(12)
        note = Gtk.Label(label=PROVIDER_NOTE, wrap=True, xalign=0)
        consent_label = Gtk.Label(wrap=True, xalign=0, hexpand=True)
        accept_btn = Gtk.Button(label="Accept and continue")
        consent_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        consent_box.append(consent_label)
        consent_box.append(accept_btn)
        consent_box.set_visible(False)
        entry = Gtk.Entry(placeholder_text="Ask about your screen", sensitive=False)
        ask = Gtk.Button(label="Ask", sensitive=False)
        stop = Gtk.Button(label="Stop", sensitive=False)
        row = Gtk.Box(spacing=8)
        entry.set_hexpand(True)
        for w in (entry, ask, stop):
            row.append(w)
        spinner = Gtk.Spinner()
        status = Gtk.Label(label="Starting Freefall…", wrap=True, xalign=0, hexpand=True)
        status_row = Gtk.Box(spacing=8)
        status_row.append(spinner)
        status_row.append(status)
        answer = Gtk.TextView(editable=False, cursor_visible=False, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        scroll = Gtk.ScrolledWindow(vexpand=True, child=answer)
        for w in (note, consent_box, row, status_row, scroll):
            box.append(w)
        win.set_child(box)

        def idle(ready_to_ask: bool, text: str):
            spinner.stop()
            status.set_label(text)
            entry.set_sensitive(ready_to_ask)
            ask.set_sensitive(ready_to_ask)
            stop.set_sensitive(False)
            if ready_to_ask:
                entry.grab_focus()

        def show_consent():
            consent_label.set_label(consent_question(state["recipients"], accepted_recipients()))
            consent_box.set_visible(True)
            idle(False, "Accept before Freefall captures your screen.")
            accept_btn.grab_focus()

        def check_ready():
            if not (state["ready"] and state["login_ok"]):
                return
            if needs_consent(state["recipients"]) and not state["accept_once"]:
                show_consent()
            else:
                consent_box.set_visible(False)
                idle(True, "Ready. Source: full screen. Freefall looks only after you ask.")

        def on_accept(*_):
            state["accept_once"] = True
            consent_box.set_visible(False)
            idle(True, "Ready. Source: full screen. Freefall looks only after you ask.")

        def on_login(problem):
            if problem:
                idle(False, problem)
            else:
                state["login_ok"] = True
                check_ready()

        def on_brain(problem, line, recipients):
            if line:
                note.set_label(line)
            if problem:
                idle(False, f"Freefall could not start: {problem}")
            else:
                state["recipients"] = recipients
                state["ready"] = True
                check_ready()

        def startup():
            try:
                r = subprocess.run(
                    [py, "-I", "-c", LOGIN_CODE],
                    capture_output=True,
                    text=True,
                    env=child_env(),
                    timeout=15,
                )
                problem = login_problem(r.stdout) if r.returncode == 0 else "could not check the Codex sign-in"
            except (subprocess.TimeoutExpired, OSError):
                problem = "could not check the Codex sign-in"
            GLib.idle_add(on_login, problem)
            if problem:
                return
            brain_err = brain.start()
            if brain_err:
                GLib.idle_add(on_brain, brain_err, "", None)
                return
            # Bare connection check: sends no frame and opens no screen picker,
            # proves the owner token, and reports the brain's real recipients.
            try:
                probe = subprocess.run(
                    client_argv(client, brain.port),
                    capture_output=True,
                    text=True,
                    env=brain.client_env(),
                    timeout=15,
                )
            except (subprocess.TimeoutExpired, OSError):
                GLib.idle_add(on_brain, "could not connect to the local brain", "", None)
                return
            if probe.returncode != 0:
                why = error_text(probe.stderr) or "could not connect to the local brain"
                GLib.idle_add(on_brain, why, "", None)
                return
            GLib.idle_add(on_brain, None, disclosure_line(probe.stdout), recipients_from_disclosure(probe.stdout))

        def on_done(stdout, stderr, code, stopped, passed_yes):
            text = answer_text(stdout)
            if passed_yes and (code == 0 or not needs_consent(state["recipients"])):
                state["accept_once"] = False
            if stopped or stopped_by_user(stdout):
                idle(True, "Stopped.")
                answer.get_buffer().set_text(text or "No answer.")
            elif code == 0:
                idle(True, "Done. Ask another question.")
                answer.get_buffer().set_text(text or "No answer.")
            elif consent_required(stderr):
                state["accept_once"] = False
                show_consent()
            else:
                why = brain_error(brain.lines) or error_text(stderr) or "the client stopped"
                idle(True, f"Failed: {why}")
                answer.get_buffer().set_text(text or "No answer.")

        def run(text, pass_yes):
            proc = subprocess.Popen(
                client_argv(client, brain.port, text, yes=pass_yes),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=brain.client_env(),
            )
            state["run"] = proc
            stdout, stderr = proc.communicate()
            stopped = state["run"] is None
            state["run"] = None
            GLib.idle_add(on_done, stdout, stderr, proc.returncode, stopped, pass_yes)

        def on_ask(*_):
            text = entry.get_text().strip()
            if not text or not ask.get_sensitive():
                return
            pass_yes = state["accept_once"]
            entry.set_sensitive(False)
            ask.set_sensitive(False)
            stop.set_sensitive(True)
            spinner.start()
            status.set_label("Working… If a screen popup opens, pick your screen and click Allow.")
            answer.get_buffer().set_text("")
            brain.lines.clear()  # errors from an earlier question are not this one's
            threading.Thread(target=run, args=(text, pass_yes), daemon=True).start()

        def on_stop(*_):
            proc, state["run"] = state["run"], None
            if proc and proc.poll() is None:
                proc.terminate()

        accept_btn.connect("clicked", on_accept)
        entry.connect("activate", on_ask)
        ask.connect("clicked", on_ask)
        stop.connect("clicked", on_stop)
        spinner.start()
        threading.Thread(target=startup, daemon=True).start()
        win.present()

    app.connect("activate", activate)
    try:
        return app.run([sys.argv[0]])
    finally:
        on_quit = state["run"]
        if on_quit and on_quit.poll() is None:
            on_quit.terminate()
        brain.stop()


if __name__ == "__main__":
    sys.exit(main())
