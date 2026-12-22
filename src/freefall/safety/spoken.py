"""Answer a confirmation by voice (`freefall run --voice`).

With `--voice` the user talks to Freefall, so answering a confirmation at
the terminal means reaching for the keyboard and bringing the terminal to
the front. On Windows that closes what the agent was working in (the Start
menu search it just typed into, a popup) before the approved line runs, and
the key press itself reads as a takeover. `VoiceConfirm` lets the user say
the answer instead; typing y or n at the terminal still works.

While a prompt is open the voice pipeline hands every final transcript to
`VoiceConfirm.claim` before it asks the decider whether the speech was
addressed to Freefall, so the answer is neither judged nor sent to the
planner as a new request. Speech that began before the prompt opened is not
an answer.

Fail closed, like the terminal prompt: only a short, plain yes is a yes. A
no, anything with a no word in it, or no answer within the timeout is a no.
Speech that is neither keeps the prompt open and is printed so the user
can see what was heard.
"""

from __future__ import annotations

import asyncio
import re
import sys
import time
import unicodedata
from typing import Callable

from ..commands import Command, describe_command
from .terminal import discard_typeahead

# Longer speech is not a plain answer ("yes but first open Chrome").
MAX_ANSWER_WORDS = 5

YES_WORDS = frozenset(
    {
        "yes", "yeah", "yep", "yup", "sure", "ok", "okay", "confirm", "confirmed",
        "approve", "approved", "proceed", "affirmative", "go", "ahead", "do",
        # Arabic, Modern Standard and Egyptian, after normalize_spoken.
        "نعم", "ايوه", "ايوا", "ايو", "اه", "اها", "تمام", "ماشي", "اكيد",
        "موافق", "اوكي", "حاضر", "طبعا", "نفذ", "كمل", "اعمل", "يلا",
    }
)  # fmt: skip
NO_WORDS = frozenset(
    {
        "no", "nope", "nah", "stop", "cancel", "dont", "wait", "deny", "denied",
        "negative", "not", "never", "abort",
        "لا", "لاء", "لاا", "مش", "بلاش", "الغي", "الغاء", "وقف", "استني",
        "متعملش", "ماتعملش", "بس", "ممنوع",
    }
)  # fmt: skip
# Words that may come with an answer without changing it.
FILLER_WORDS = frozenset({"it", "please", "the", "so", "يا", "لو", "سمحت", "من", "فضلك", "باشا"})

_TASHKEEL = re.compile(r"[ؐ-ًؚ-ٰٟۖ-ۭـ]")
_WORD = re.compile(r"[^\W_]+")


def normalize_spoken(text: str) -> list[str]:
    """Lowercase words with punctuation, Arabic diacritics and letter
    variants folded (أ إ آ to ا, ة to ه, ى to ي), apostrophes dropped."""
    text = unicodedata.normalize("NFKC", text).lower().replace("'", "").replace("’", "")
    text = _TASHKEEL.sub("", text)
    text = text.translate(str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ة": "ه", "ى": "ي"}))
    # لأ (no) folds to لا; a trailing hamza after the fold is kept as لاء.
    return _WORD.findall(text)


def parse_spoken_answer(text: str) -> bool | None:
    """True for a plain yes, False for a no, None when it is neither."""
    words = normalize_spoken(text)
    if not words or len(words) > MAX_ANSWER_WORDS:
        return None
    if any(w in NO_WORDS for w in words):
        return False
    if any(w in YES_WORDS for w in words) and all(w in YES_WORDS or w in FILLER_WORDS for w in words):
        return True
    return None


class TerminalLine:
    """A line typed at the terminal, read without blocking, so a spoken
    answer can close the prompt without leaving a thread stuck in input().
    `poll()` returns the line once Return is pressed, else None."""

    def __init__(self, stream=None, echo: Callable[[str], None] | None = None) -> None:
        self.stream = sys.stdin if stream is None else stream
        self.echo = echo or (lambda s: print(s, end="", flush=True))
        self._buf: list[str] = []

    def usable(self) -> bool:
        try:
            return self.stream is not None and self.stream.isatty()
        except (AttributeError, ValueError, OSError):
            return False

    def reset(self) -> None:
        self._buf.clear()

    def poll(self) -> str | None:
        if not self.usable():
            return None
        if sys.platform == "win32":
            import msvcrt

            while msvcrt.kbhit():
                ch = msvcrt.getwch()
                if ch in "\r\n":
                    self.echo("\n")
                    line, self._buf = "".join(self._buf), []
                    return line
                if ch == "\b":
                    if self._buf:
                        self._buf.pop()
                        self.echo("\b \b")
                elif ch in "\x00\xe0":
                    msvcrt.getwch()  # the second half of an arrow or function key
                elif ch.isprintable():
                    self._buf.append(ch)
                    self.echo(ch)
            return None
        import select

        ready, _, _ = select.select([self.stream], [], [], 0)
        if ready:
            return self.stream.readline()
        return None


class VoiceConfirm:
    """The gate's `confirm` for `run --voice`: the answer is spoken (yes or
    no) or typed (y or n), whichever comes first; no answer within
    `timeout_s` is a no."""

    def __init__(
        self,
        printer: Callable[[str], None] | None = None,
        timeout_s: float = 60.0,
        terminal: TerminalLine | None = None,
        poll_s: float = 0.05,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.out = printer or print
        self.timeout_s = timeout_s
        self.terminal = terminal if terminal is not None else TerminalLine()
        self.poll_s = poll_s
        self.clock = clock
        self._answer: asyncio.Future[bool] | None = None
        self._opened_at = float("inf")

    @property
    def open(self) -> bool:
        return self._answer is not None and not self._answer.done()

    def claim(self, text: str, started_at: float | None = None) -> bool:
        """Offer a final transcript. True when it was taken as (or while
        waiting for) the answer: the voice pipeline then drops it. Speech
        that began before the prompt opened is left to the pipeline."""
        if not self.open:
            return False
        # A tie is before: Windows' monotonic clock ticks every 15.6 ms, so
        # speech that began just before the prompt can read the same time.
        if started_at is not None and started_at <= self._opened_at:
            return False
        answer = parse_spoken_answer(text)
        if answer is None:
            self.out(f"voice: {text!r} is not a yes or a no; say yes or no")
            return True
        self.out(f"voice answer: {text!r} -> {'yes' if answer else 'no'}")
        assert self._answer is not None
        self._answer.set_result(answer)
        return True

    async def __call__(self, cmd: Command, verdict) -> bool:
        try:
            # Keys typed before the prompt opened are not the answer; a failed
            # discard counts as no, as at the terminal prompt.
            discard_typeahead()
        except Exception:
            return False
        self.terminal.reset()
        loop = asyncio.get_running_loop()
        self._answer = loop.create_future()
        self._opened_at = self.clock()
        typed = " or type y/N" if self.terminal.usable() else ""
        self.terminal.echo(f"\n[confirm] {describe_command(cmd)}  ({verdict.reason}). Run it? Say yes or no{typed}: ")
        try:
            async with asyncio.timeout(self.timeout_s):
                while True:
                    line = self.terminal.poll()
                    if line is not None:
                        return line.strip().lower() in {"y", "yes"}
                    done, _ = await asyncio.wait({self._answer}, timeout=self.poll_s)
                    if done:
                        return bool(self._answer.result())
        except TimeoutError:
            self.out("no answer: not confirmed")
            return False
        except Exception:
            return False
        finally:
            if not self._answer.done():
                self._answer.cancel()
            self._answer = None
            self._opened_at = float("inf")
