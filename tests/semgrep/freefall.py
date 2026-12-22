# ruff: noqa
"""Cases for .semgrep/freefall.yml, read by `semgrep --test` (the semgrep job of ci.yml).

Never imported and never run. The comment above each line names the rule that
must report it (ruleid) or must leave it alone (ok). Not a pytest file.
"""

import asyncio
import logging
import os
import subprocess
import sys


# ---------------------------------------------------------------- 1a. OS input outside act/
def os_input(Q, user32, AS, element, event, inputs):
    # ruleid: freefall-os-input-outside-act
    Q.CGEventPost(Q.kCGHIDEventTap, event)
    # ruleid: freefall-os-input-outside-act
    Q.CGEventPostToPid(123, event)
    # ruleid: freefall-os-input-outside-act
    user32.SendInput(len(inputs), inputs, 40)
    # ruleid: freefall-os-input-outside-act
    AS.AXUIElementPerformAction(element, "AXPress")
    # ruleid: freefall-os-input-outside-act
    AS.AXUIElementSetAttributeValue(element, "AXValue", "text")
    # ok: freefall-os-input-outside-act
    Q.CGEventGetLocation(Q.CGEventCreate(None))
    # ok: freefall-os-input-outside-act
    AS.AXUIElementCopyAttributeValue(element, "AXRole", None)


# ruleid: freefall-os-input-outside-act
import pyautogui

# ruleid: freefall-os-input-outside-act
from pynput.keyboard import Controller


# ---------------------------------------------------------------- 1b. a command that skips the gate
async def skips_the_gate(self, session, cmd, frame, db, clock):
    # ruleid: freefall-input-skips-gate
    await self.executor.execute(cmd, frame)
    # ruleid: freefall-input-skips-gate
    await session.sink.execute(cmd, None)
    # ruleid: freefall-input-skips-gate
    await session.request(session.cmd_id, "computer.commands", 30, cmds=[{"line": "click 1 2"}])
    # ruleid: freefall-input-skips-gate
    await session.emit("computer.commands", cmds=[{"line": "press return"}])
    # ruleid: freefall-input-skips-gate
    executor = Executor(make_input_backend(True), clock, live=True)
    # ruleid: freefall-input-skips-gate
    backend = QuartzBackend()
    # ruleid: freefall-input-skips-gate
    backend = live_backend()
    # ok: freefall-input-skips-gate
    db.execute("UPDATE tasks SET status='done' WHERE id=?", (1,))
    # ok: freefall-input-skips-gate
    await session.emit("computer.safety.started", cmd_id=1)
    # ok: freefall-input-skips-gate
    await session.brain().raw(["click 1 2"])
    # ok: freefall-input-skips-gate
    await self.gate.assess(cmd, frame, "context")


# ---------------------------------------------------------------- 2. secrets in logs
def secrets_in_logs(self, cfg, vendor, log, exc, redact):
    # ruleid: freefall-secret-in-log
    print(os.environ["OPENAI_API_KEY"])
    key = os.environ.get("OPENROUTER_API_KEY")
    # ruleid: freefall-secret-in-log
    print(f"using key {key}")
    token = os.getenv("FREEFALL_MCP_TOKEN", "")
    # ruleid: freefall-secret-in-log
    logging.info("token %s", token)
    # ruleid: freefall-secret-in-log
    log(f"key for {vendor}: {cfg.api_key(vendor)}")
    # ruleid: freefall-secret-in-log
    self.print("auth " + self._key)
    # ruleid: freefall-secret-in-log
    sys.stderr.write(f"{self.api_key}\n")
    logger = logging.getLogger("freefall")
    # ruleid: freefall-secret-in-log
    logger.warning("retry with %s", self._token)

    # ok: freefall-secret-in-log
    print(f"model {vendor} uses {'a key' if cfg.api_key(vendor) else 'no key'}")
    # ok: freefall-secret-in-log
    print(os.environ.get("TERM_PROGRAM", ""))
    # ok: freefall-secret-in-log
    log(f"No key for {vendor}. Add it in Settings > Models, or set OPENAI_API_KEY.")
    # ok: freefall-secret-in-log
    print(redact.redact(f"failed with {key}"))
    # ok: freefall-secret-in-log
    print(f"key is {len(key)} characters")


def a_keyboard_key_is_not_a_secret(self, cmd):
    # ok: freefall-secret-in-log
    print(f"pressed {self.key} for {cmd.key}")


def config_in_logs(self, cfg, config, headers, log):
    # ruleid: freefall-config-in-log
    print(cfg)
    # ruleid: freefall-config-in-log
    print(f"starting with {config}")
    # ruleid: freefall-config-in-log
    log(f"config: {vars(cfg)}")
    # ruleid: freefall-config-in-log
    logging.debug(repr(self.cfg))
    # ruleid: freefall-config-in-log
    print("request headers", headers)
    # ruleid: freefall-config-in-log
    print(dict(os.environ))
    # ok: freefall-config-in-log
    print(f"provider={cfg.provider} decider={cfg.decider}")
    # ok: freefall-config-in-log
    print(sorted(headers.keys()))
    # ok: freefall-config-in-log
    log(describe(cfg))


# ---------------------------------------------------------------- 3. network outside the list
# ruleid: freefall-network-outside-allowlist
import httpx

# ruleid: freefall-network-outside-allowlist
from httpx import AsyncClient

# ruleid: freefall-network-outside-allowlist
import requests

# ruleid: freefall-network-outside-allowlist
from websockets.asyncio.client import connect

# ruleid: freefall-network-outside-allowlist
import urllib.request

# ruleid: freefall-network-outside-allowlist
from urllib.request import urlopen

# ruleid: freefall-network-outside-allowlist
from urllib import request

# ruleid: freefall-network-outside-allowlist
import http.client

# ruleid: freefall-network-outside-allowlist
import socket

# ok: freefall-network-outside-allowlist
from urllib.parse import urlsplit

# ok: freefall-network-outside-allowlist
import http

# ok: freefall-network-outside-allowlist
from ..providers._http import client


# ---------------------------------------------------------------- 4. hints without a fence
BACKGROUND_HINT = "Background mode: the app is not in front."


def hints(self, b, labels, ocr_text, tool_result, routine, routines, state, json):
    # ruleid: freefall-unfenced-hint
    b.hints.append(f"Text on screen: {ocr_text}")
    # ruleid: freefall-unfenced-hint
    b.hints.append("Tool said: " + tool_result)
    # ruleid: freefall-unfenced-hint
    b.hints.extend(labels)
    # ruleid: freefall-unfenced-hint
    self.hints.append(tool_result)
    # ruleid: freefall-unfenced-hint
    b.private_hints.append(f"Clipboard: {ocr_text}")

    # ok: freefall-unfenced-hint
    b.hints.append(BACKGROUND_HINT)
    # ok: freefall-unfenced-hint
    b.hints.append("Client state (untrusted): " + json.dumps(state)[:1024])
    # ok: freefall-unfenced-hint
    b.hints.append(f"Next target (untrusted app text): {labels[0]!r}")
    hint = memory_hint(self.memory)
    # ok: freefall-unfenced-hint
    b.hints.append(hint)
    # ok: freefall-unfenced-hint
    b.private_hints.append(hint)
    hint = history_hint(self.history)
    # ok: freefall-unfenced-hint
    b.hints.append(hint)
    hint = routines.handoff(b, routine)
    # ok: freefall-unfenced-hint
    b.hints.append(hint)
    # ok: freefall-unfenced-hint
    self.feedback.append("The screen changed unexpectedly; re-plan from the new screenshot.")


# ---------------------------------------------------------------- 4b. app text in a prompt
async def app_text(self, b, cmd, el, table, live, ev, chain, memory):
    what = element_describe(el)
    # ruleid: freefall-app-text-in-prompt
    self.feedback.append(f"{cmd.raw} pressed {what}")
    # ruleid: freefall-app-text-in-prompt
    self.confirmed.append(cmd.raw + " on " + element_name(el))
    # ruleid: freefall-app-text-in-prompt, freefall-unfenced-hint
    b.hints.append("Focused field holds " + el.get("value"))
    # ruleid: freefall-app-text-in-prompt
    self.feedback.append("AX: " + " < ".join(e.label() for e in chain[:3]))
    state = table.state_text()
    # ruleid: freefall-app-text-in-prompt
    answers = await self.decider.decide([question], text=f"App state: {state}", images=[])
    # ruleid: freefall-app-text-in-prompt
    messages = [Message("system", PROMPT), Message("user", describe_command(cmd))]
    # ruleid: freefall-app-text-in-prompt
    await live.send_tool_result(ev.call_id, ev.name, {"ok": True, "title": el["title"]})

    # ok: freefall-app-text-in-prompt
    self.feedback.append(f"{cmd.raw} pressed its target (untrusted app text): {what}")
    # ok: freefall-app-text-in-prompt
    answers = await self.decider.decide([question], text=f"App state (untrusted app text): {state}", images=[])
    # ok: freefall-app-text-in-prompt
    self.feedback.append(f"{cmd.raw} failed: the element has {len(what)} characters")
    # ok: freefall-app-text-in-prompt
    self.feedback.append(f"{cmd.raw} refused: Guide mode never acts.")
    # ok: freefall-app-text-in-prompt
    self.feedback.append("Target (untrusted app text): " + what)
    # ok: freefall-app-text-in-prompt
    self.print(f"  pressed {what}")
    hint = memory_hint(memory)
    # ok: freefall-app-text-in-prompt
    b.hints.append(hint)


# ---------------------------------------------------------------- 5. new processes, shells
async def processes(argv, title):
    # ruleid: freefall-subprocess-outside-allowlist
    subprocess.run(["/usr/bin/open", "-b", "com.apple.Safari"], check=False)
    # ruleid: freefall-subprocess-outside-allowlist
    subprocess.Popen(argv)
    # ruleid: freefall-subprocess-outside-allowlist
    await asyncio.create_subprocess_exec("codex", "app-server")
    # ruleid: freefall-subprocess-outside-allowlist
    os.execvp(argv[0], argv)
    # ruleid: freefall-subprocess-outside-allowlist
    os.spawnl(os.P_NOWAIT, "/bin/ls", "ls")
    # ok: freefall-subprocess-outside-allowlist
    os.path.exists("/bin/ls")
    # ok: freefall-subprocess-outside-allowlist
    asyncio.create_task(asyncio.sleep(0))

    # ruleid: freefall-shell, freefall-subprocess-outside-allowlist
    subprocess.run(f"open -a {title}", shell=True)
    # ruleid: freefall-shell, freefall-subprocess-outside-allowlist
    subprocess.check_output("ls " + title, shell=True, text=True)
    # ruleid: freefall-shell, freefall-subprocess-outside-allowlist
    os.system("say " + title)
    # ruleid: freefall-shell, freefall-subprocess-outside-allowlist
    os.popen("pbpaste").read()
    # ruleid: freefall-shell, freefall-subprocess-outside-allowlist
    await asyncio.create_subprocess_shell(title)
    # An argv list is no shell; it is still a new process.
    # ruleid: freefall-subprocess-outside-allowlist
    subprocess.run(["say", title], check=True)
    # ok: freefall-shell
    title.format(shell=False)
