"""Read an answer from the terminal without the keys typed before it.

Keys that reached the terminal before a prompt opened (the agent typing
while the terminal was in front, or the user typing ahead) wait in the
terminal's input buffer. Read as they are, a waiting `y` and Return would
answer the next confirmation without the user ever seeing it. Every
terminal prompt reads through `ask_line`, which discards them first.
"""

from __future__ import annotations

import sys

# A held key repeats; never spin forever draining the Windows console.
_MAX_DRAIN = 65536


def prompt_stream():
    """Where a prompt is drawn: the terminal the person is looking at.
    A prompt written to a redirected stdout lands in the log or the pipe, so
    the person who is supposed to answer it never sees the question."""
    out = sys.stdout
    if out is not None and _is_tty(out):
        return out
    err = sys.stderr
    if err is not None and _is_tty(err):
        return err
    return out


def _is_tty(stream) -> bool:
    try:
        return bool(stream.isatty())
    except (AttributeError, OSError, ValueError):
        return False


def _draw(text: str) -> None:
    """Write a prompt out and flush it: a prompt that sits in a buffer is a
    prompt nobody has read."""
    out = prompt_stream()
    if out is None:  # pythonw: nowhere to draw a prompt
        return
    out.write(text)
    out.flush()


def discard_typeahead(stream=None) -> None:
    """Discard the keys waiting in the terminal input buffer of `stream`
    (stdin by default). Does nothing when it is not a terminal: piped input
    is read as before. Raises when the flush fails, so the caller can refuse
    instead of reading keys that may have been typed before the prompt."""
    stream = sys.stdin if stream is None else stream
    if stream is None or not stream.isatty():
        return
    if sys.platform == "win32":
        import msvcrt

        for _ in range(_MAX_DRAIN):
            if not msvcrt.kbhit():
                return
            msvcrt.getwch()
        raise OSError("console input kept arriving while discarding it")
    import termios

    termios.tcflush(stream.fileno(), termios.TCIFLUSH)


def ask_line(prompt: str) -> str:
    """`input(prompt)` that never reads keys typed before the prompt opened,
    and that draws the prompt on the terminal even when stdout is a log.
    A failed flush raises, never returns an answer."""
    discard_typeahead()
    _draw(prompt)
    return input()
