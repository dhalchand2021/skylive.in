"""Text-only chat. Responses go to the terminal and never enter the action parser."""

from __future__ import annotations

import sys
from collections.abc import Callable
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

from .app_notes import app_key
from .brain.stream_guard import StreamGuard
from .chat_profile import Profile
from .config import Config, ConfigError, split_spec
from .conversation import Conversation, Topics
from .providers import Provider, ProviderError
from .providers._http import aclose_all
from .recall import Scorer, local_scorer
from .redact import error_text


async def reply(
    provider: Provider,
    history: Conversation,
    question: str,
    write: Callable[[str], None],
    *,
    scores: Scorer | None = None,
    check: Callable[[], None] | None = None,
) -> None:
    """Commit a pair only after the provider finishes a complete, nonempty answer."""
    guard = StreamGuard()
    excerpts = tuple(note for _, note in history.recall.select(question, scores))
    if check:
        check()
    async for chunk in provider.stream(history.messages(question, excerpts=excerpts), max_tokens=2048):
        text = guard.feed(chunk)
        if guard.diverged:
            raise ProviderError("The reply changed during streaming.")
        if text:
            write(text)
    if guard.missing or provider.timing.truncated or provider.timing.finished is False:
        raise ProviderError("Incomplete reply. This exchange was left out of history.")
    if not guard.text.strip():
        raise ProviderError("Empty reply.")
    history.append(question, guard.text)


def _write(text: str) -> None:
    try:
        sys.stdout.write(text)
    except UnicodeEncodeError:
        encoding = sys.stdout.encoding
        sys.stdout.write(text.encode(encoding, errors="backslashreplace").decode(encoding))
    sys.stdout.flush()


HELP = (
    "/recall on|off|question  /notes  /drop N\n"
    "/app [name]  /app-off  /app-drop name\n"
    "/purge text  /reload (saved profiles only)\n"
    "/remember name = value  /pins  /unpin name\n"
    "/new [title]  /topics  /switch N  /rename title  /close\n"
    "/context [1-8]  /once question  /history  /undo  /clear  /exit\n"
    "Start a message with // to send a literal slash.\n"
)


def _display(turns: tuple[tuple[str, str], ...]) -> None:
    if not turns:
        _write("No exchanges.\n")
    for prompt, answer in turns:
        _write(f"You: {prompt}\nAssistant: {answer}\n")


def _display_pins(history: Conversation) -> None:
    if not history.pins.items:
        _write("No pinned facts.\n")
    for name, value in history.pins.items.items():
        _write(f"Pin: {name} = {value}\n")


MUTATIONS = {
    "/app-drop",
    "/drop",
    "/new",
    "/switch",
    "/rename",
    "/close",
    "/remember",
    "/unpin",
    "/purge",
    "/clear",
    "/undo",
}


def _command(
    topics: Topics, command: str, argument: str, *, write: Callable[[str], None] = _write, scores: Scorer | None = None
) -> None:
    topic = topics.current
    history = topic.selected
    if argument and command not in {
        "/new",
        "/rename",
        "/switch",
        "/context",
        "/remember",
        "/unpin",
        "/purge",
        "/recall",
        "/drop",
        "/app",
        "/app-drop",
    }:
        raise ValueError("Unexpected argument. Use /help for commands.")
    if command == "/app":
        if argument:
            topic.select_app(argument)
        write(f"App: {topic.active_app or 'off'}. App turns last until exit or reload.\n")
        for name in topic.apps:
            write(f"  {name}\n")
    elif command == "/app-off":
        topic.active_app = ""
        write("Back to the topic conversation.\n")
    elif command == "/app-drop":
        key = app_key(argument)
        if key not in topic.apps:
            raise ValueError("Unknown app. Use /app to list names.")
        del topic.apps[key]
        if key == topic.active_app:
            topic.active_app = ""
        write("App exchanges and preferences removed.\n")
    elif command in {"/recall", "/notes", "/drop"}:
        if topic.active_app:
            raise ValueError("Use /app-off first. App conversations keep only explicit preferences across sessions.")
        recall = history.recall
        if command == "/drop":
            if not argument.isdecimal() or len(argument) > 3 or not 1 <= int(argument) <= len(recall.notes):
                raise ValueError("Choose a number from /notes.")
            recall.notes.pop(int(argument) - 1)
            write("Earlier note removed.\n")
        elif command == "/recall" and argument in {"on", "off"}:
            recall.enabled = argument == "on"
            write(f"Recall {argument}.\n")
        else:
            matches = recall.select(argument, scores) if argument else enumerate(recall.notes, 1)
            write(f"Recall {'on' if recall.enabled else 'off'}. {len(recall.notes)} earlier notes.\n")
            for number, note in matches:
                write(f"{number}  {note}\n")
    elif command == "/topics":
        for number, topic in topics.by_id.items():
            mark = "*" if number == topics.active else " "
            selected = topic.selected
            write(
                f"{mark} {number}  {topic.title or 'Untitled'}  ({len(selected.context)} of {len(selected.turns)} turns in context)\n"
            )
    elif command == "/new":
        topics.new(argument)
    elif command == "/switch":
        if not argument.isdecimal() or len(argument) > 10:
            raise ValueError("Use /switch with a number from /topics.")
        topics.switch(int(argument))
    elif command == "/rename" and argument:
        topic.title = argument
    elif command == "/close":
        topics.close()
    elif command == "/remember":
        name, sep, value = argument.partition("=")
        if not sep:
            raise ValueError("Use /remember name = value.")
        history.pins.put(name, value)
        history.recall.supersede(name)
        write(f"Pinned {name.strip()} to {topic.active_app or 'this topic'}.\n")
    elif command == "/purge":
        removed = history.purge(argument)
        write(f"Removed {removed} matching records.\n")
    elif command == "/unpin":
        history.unpin(argument)
        write("Pin removed. Previous exchanges remain in /history.\n")
    elif command == "/pins":
        _display_pins(history)
    elif command == "/context":
        if argument:
            if not argument.isdecimal() or len(argument) > 2:
                raise ValueError("Use /context with a number from 1 to 8.")
            history.use_last(int(argument))
        write(f"Next request includes {len(history.context)} previous turns (limit {history.limit}).\n")
        if not argument:
            _display_pins(history)
            if history.recall.enabled:
                write("Use /recall question to preview up to three matching notes.\n")
            _display(history.context)
        return
    elif command == "/history":
        _display(history.turns)
    elif command == "/clear":
        history.clear()
        write("App conversation cleared.\n" if topic.active_app else "Conversation cleared.\n")
    elif command == "/undo":
        write("Last exchange removed.\n" if history.undo() else "No exchanges to remove.\n")
    elif command == "/help":
        write(HELP)
    else:
        raise ValueError("Unknown or incomplete command. Use /help.")
    if command in {"/new", "/switch", "/rename", "/close"}:
        write(f"Topic {topics.active}: {topics.current.title or 'Untitled'}\n")


async def chat(
    cfg: Config, *, memory: str | None = None, api_profile: str | None = None, recall_model: str | None = None
) -> int:
    from .providers import VENDORS, get_provider

    scores = local_scorer(Path(recall_model), lambda msg: print(msg, file=sys.stderr)) if recall_model else None
    imported = None
    if api_profile is not None:
        from .external_api import VENDOR, ApiSpec

        try:
            imported = ApiSpec.load(Path(api_profile))
            cfg = replace(
                cfg, provider=f"{VENDOR}:{imported.model}", base_urls={**cfg.base_urls, VENDOR: imported.base_url}
            )
            if cfg.base_url(VENDOR) != imported.base_url:
                raise ValueError("A base URL override conflicts with the imported profile.")
        except ValueError as exc:
            raise ConfigError(str(exc)) from exc
    vendor, _ = split_spec(cfg.provider)
    if VENDORS.get(vendor) in {"chatgpt", "gemini_live", "gemini_computer_use", "openai_realtime"}:
        raise ConfigError("chat requires a text provider, e.g. --provider ollama:your-model")
    try:
        profile = Profile(cfg, memory, api_profile=api_profile) if memory is not None else None
        topics = profile.load() if profile else Topics()
    except (OSError, ValueError) as exc:
        raise ConfigError(str(exc)) from exc
    if imported is None:
        provider = get_provider(cfg.provider, cfg)
    else:
        try:
            provider = await imported.connect()
        except (ValueError, ProviderError, EOFError) as exc:
            await aclose_all()
            raise ConfigError(str(exc) or "Connection cancelled.") from exc
    interactive = sys.stdin.isatty()
    if interactive:
        mode = "Encrypted profile. Changes are saved automatically." if profile else "Topics last until exit."
        _write(f"Chat with {cfg.provider}. {mode} /help for commands.\n")
    exit_code = 0
    try:
        while True:
            if interactive:
                title = topics.current.title or "Untitled"
                app = f" / {topics.current.active_app}" if topics.current.active_app else ""
                _write(f"[{topics.active} {title}{app} | {len(topics.current.selected.context)} prior turns] > ")
            line = sys.stdin.readline()
            if not line:
                break
            question = line.strip()
            if not question:
                continue
            if question.lower() == "/exit":
                break
            history = topics.current.selected
            if question.startswith("//"):
                question = question[1:]
            elif question.startswith("/"):
                parts = question.split(maxsplit=1)
                command = parts[0].lower()
                argument = parts[1] if len(parts) == 2 else ""
                if command == "/once" and argument:
                    question = argument
                    history = Conversation()
                else:
                    try:
                        if command == "/reload" and profile and not argument:
                            topics = profile.load()
                            _write("Profile reloaded.\n")
                        elif profile and (
                            command in MUTATIONS
                            or (command == "/context" and argument)
                            or (command == "/recall" and argument in {"on", "off"})
                        ):
                            updated = deepcopy(topics)
                            feedback = []
                            _command(updated, command, argument, write=feedback.append)
                            profile.save(updated)
                            topics = updated
                            for message in feedback:
                                _write(message)
                        else:
                            _command(topics, command, argument, scores=scores)
                    except (ValueError, OSError) as exc:
                        if isinstance(exc, OSError):
                            exit_code = 1
                        print(f"chat: {error_text(exc)}", file=sys.stderr)
                    continue
            try:
                if profile and history is topics.current.selected:
                    profile.store.check()
                    updated = deepcopy(topics)
                    await reply(
                        provider, updated.current.selected, question, _write, scores=scores, check=profile.store.check
                    )
                    profile.save(updated)
                    topics = updated
                else:
                    await reply(provider, history, question, _write, scores=scores)
            except Exception as exc:
                exit_code = 1
                print(f"chat: {error_text(exc)}", file=sys.stderr)
            _write("\n")
    finally:
        await aclose_all()
    return exit_code
