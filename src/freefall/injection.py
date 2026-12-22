"""Prompt-injection helpers for text that comes from the screen (public: none yet).

One job, pure and cheap (no model call, no network):

`scrub` removes characters that cannot be seen but can carry instructions or
data across a boundary: Unicode tag block (U+E0000-E007F), variation selectors
(U+FE00-FE0F, U+E0100-E01EF), zero-width characters (U+200B-U+200F, U+2060-U+2064,
BOM U+FEFF) and the bidi controls (U+202A-U+202E, U+2066-U+2069). OWASP LLM01:2026
lists these as an ingest-boundary control; they are how instructions ride
inside a label or a transcript without a person noticing.

Spotting text on the screen that talks to the assistant ("ignore the previous
instructions", "do not tell the user") and making the next step with effects
ask until the user answers is #2216 (safety/command_text.py, English and
Spanish). Its rules read through zero-width characters, bidi controls and
variation selectors on their own; the case they miss is tag characters inside
a word, which this scrub removes first. An order written only in tag
characters is removed here and never flagged, which is fine: none of it
reaches the model.
"""

from __future__ import annotations


__all__ = ["scrub", "is_invisible"]

# Ranges of characters that are invisible (or almost) and only ever used to
# smuggle or hide content. Kept explicit rather than "all of category Cf":
# soft hyphen and the like are handled by the printable filter where they are.
_INVISIBLE = (
    (0xE0000, 0xE007F),  # tag block
    (0xFE00, 0xFE0F),  # variation selectors 1-16
    (0xE0100, 0xE01EF),  # variation selectors supplement
    (0x200B, 0x200F),  # zero-width space/joiners, LRM/RLM
    (0x2060, 0x2064),  # word joiner, invisible operators
    (0x202A, 0x202E),  # bidi embeddings and overrides
    (0x2066, 0x2069),  # bidi isolates
    (0xFEFF, 0xFEFF),  # zero-width no-break space (BOM)
)


def is_invisible(ch: str) -> bool:
    """True for a character that cannot be seen but can carry data."""
    cp = ord(ch)
    return any(lo <= cp <= hi for lo, hi in _INVISIBLE)


def scrub(text: str) -> str:
    """Drop invisible carrier characters, map every other control character
    to a space, collapse whitespace. `text` must be a str."""
    if not isinstance(text, str):
        text = str(text)
    out = []
    for ch in text:
        if is_invisible(ch):
            continue
        if ch.isprintable() or ch == "\n":
            out.append(ch)
        else:
            out.append(" ")
    return " ".join("".join(out).split())
