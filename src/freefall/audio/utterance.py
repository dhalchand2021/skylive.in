"""What a push-to-talk recording asks for, before anything is planned.

  heard_speech(pcm, rate)   False for silence: nothing is transcribed (or sent
                            to a cloud speech service) for a recording without
                            a single loud enough moment
  clean_transcript(text)    drops the non-speech tags speech-to-text writes for
                            noise ("[BLANK_AUDIO]", "(coughing)", "[gunshot]", "♪")
  is_stop(text)             True when the whole utterance is a stop word
                            ("stop", "arrête", "توقف" ...): the session stops
                            the running task instead of starting a new one

Stop words are whole utterances only, so "stop the timer" stays a task.
"""

from __future__ import annotations

import re
import unicodedata

from .vad import rms_dbfs

# Quieter than this in every 30 ms window: digital or near silence. Far below
# speech from any microphone (about -40 to -15 dBFS), so a quiet speaker
# still gets through; a noisy room does too and is left to the transcript check.
SILENCE_DBFS = -55.0
_WINDOW_S = 0.03


def heard_speech(pcm: bytes, rate: int) -> bool:
    step = max(2, int(rate * _WINDOW_S) * 2)
    return any(rms_dbfs(pcm[i : i + step]) > SILENCE_DBFS for i in range(0, len(pcm), step))


# A recognizer writes what it did not hear as words in brackets: [BLANK_AUDIO],
# [ Silence ], (coughs), (upbeat music), *laughs*, ♪ ... ♪, and the fullwidth
# brackets Japanese and Chinese engines use.
_TAGS = re.compile(r"\[[^\]]*\]|\([^)]*\)|（[^）]*）|［[^］]*］|【[^】]*】|\*[^*]*\*|[♪♫]+")

# The words those annotations are made of. Everything else in brackets is
# something the user said: "search for (2024) revenue" and "translate (hello)"
# used to lose the bracketed part, which changes the request the planner gets.
# A group is dropped only when it names non-speech, and a group with a digit
# ("(2)", "(2024)") is kept whatever else it says. Anything this list does not
# know is kept: an annotation the planner reads is noise it can ignore, a word
# dropped here is a word the user said.
_TAG_WORDS = frozenset(
    {
        "blank",
        "audio",
        "silence",
        "silent",
        "pause",
        "noise",
        "noises",
        "music",
        "laughs",
        "laughing",
        "laughter",
        "cough",
        "coughs",
        "coughing",
        "sigh",
        "sighs",
        "sighing",
        "applause",
        "clapping",
        "claps",
        "beep",
        "beeps",
        "static",
        "gunshot",
        "gunshots",
        "rustling",
        "shuffling",
        "unintelligible",
        "inaudible",
        "indistinct",
        "mumbling",
        "humming",
        "singing",
        "breathing",
        "typing",
        "ringing",
        "barking",
        # the fullwidth forms (the same tags in Japanese and Chinese engines)
        "音楽",
        "雑音",
        "拍手",
        "無音",
        "咳",
        "笑い",
    }
)
_WORD = re.compile(r"[^\W_]+")  # a word, and BLANK_AUDIO as two


def _drop_tag(m: re.Match) -> str:
    """What a bracketed group becomes: " " when it is an annotation, else itself.

    A recognizer's annotation is short. It is dropped when every word in it is
    one the list knows ("[BLANK_AUDIO]", "(coughs)"), or when it is one or two
    words and one of them is, which is the qualifier a recognizer puts in front
    of the sound ("(upbeat music)"). A longer group is speech that happens to
    mention a sound: "[play the music tomorrow]" keeps every word, because a
    word dropped here is a word the user said, while an annotation the planner
    reads is noise it can ignore.
    """
    text = m.group(0)
    words = _WORD.findall(text)
    if not words:
        return " "
    if any(ch.isdigit() for ch in text):
        return text
    known = [w for w in words if w.lower() in _TAG_WORDS]
    if len(known) == len(words) or (len(words) <= 2 and known):
        return " "
    return text


def clean_transcript(text: str) -> str:
    """The spoken words only; "" when the transcript holds nothing but noise tags."""
    words = _TAGS.sub(_drop_tag, text or "")
    if not any(unicodedata.category(ch)[0] in "LN" for ch in words):
        return ""
    return " ".join(words.split())


def _norm(text: str) -> str:
    """Lower case, no punctuation except ' and -, no combining marks (Arabic
    short vowels, decomposed accents), single spaces."""
    s = unicodedata.normalize("NFD", text.replace("’", "'").lower())
    s = "".join(
        " " if unicodedata.category(ch)[0] == "P" and ch not in "'-" else ch
        for ch in s
        if unicodedata.category(ch) != "Mn"
    )
    return " ".join(s.split()).strip(" '-")


_STOP_WORDS = {
    # English
    "stop",
    "stop it",
    "stop now",
    "stop that",
    "stop stop",
    "cancel",
    "cancel that",
    "cancel it",
    "abort",
    "halt",
    "never mind",
    "nevermind",
    "freeze",
    # French
    "arrête",
    "arrete",
    "arrêtez",
    "arretez",
    "arrête-toi",
    "arrête toi",
    "arrête ça",
    "stoppe",
    "annule",
    "annuler",
    # Spanish, Portuguese
    "para",
    "pare",
    "detente",
    "alto",
    "cancela",
    "basta",
    "parar",
    # German
    "stopp",
    "abbrechen",
    "aufhören",
    "hör auf",
    # Arabic (with and without the article and hamza forms)
    "توقف",
    "وقف",
    "قف",
    "أوقف",
    "اوقف",
    "كفى",
    "إلغاء",
    "الغاء",
    "ألغ",
    "الغ",
    # Hindi, Chinese, Japanese, Korean, Russian
    "रुको",
    "बंद करो",
    "रुक जाओ",
    "停",
    "停止",
    "停下",
    "别动",
    "取消",
    "止めて",
    "やめて",
    "ストップ",
    "止まれ",
    "멈춰",
    "그만",
    "정지",
    "стоп",
    "остановись",
    "хватит",
    "отмена",
}
_STOP_WORDS = {_norm(w) for w in _STOP_WORDS}
_POLITE = r"hey|ok|okay|please|freefall|s'il te plait|por favor|bitte|من فضلك"
_LEAD = re.compile(rf"^(?:(?:{_POLITE})\s+)+")
_TRAIL = re.compile(rf"(?:\s+(?:{_POLITE}))+$")


def is_stop(text: str) -> bool:
    s = _norm(clean_transcript(text))
    s = _TRAIL.sub("", _LEAD.sub("", s)).strip()
    if s in _STOP_WORDS:
        return True
    # "stop, stop" / "arrête arrête"
    parts = s.split()
    return len(parts) in (2, 3) and len(set(parts)) == 1 and parts[0] in _STOP_WORDS
