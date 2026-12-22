"""Pluggable speech-to-text. Specs:

  openai:<model>          OpenAI /v1/audio/transcriptions (e.g. gpt-4o-mini-transcribe)
  groq:<model>            any OpenAI-compatible transcription endpoint via base_urls
  gemini:<model>          Google Gemini generateContent with inline WAV audio
  whisper-local[:<model>] a Whisper server on this Mac (whisper.cpp or faster-whisper),
                          loopback only: the audio never leaves the machine (README: Voice that stays on your Mac)
  openai-compatible:<model> a local or self-hosted server; the key is optional
  deepseek:asr            DeepSeek /v1/tools/asr (one model, up to 120 s per request;
                          only when DeepSeek is the model, see cli.serve_notes)
  parakeet:v3, canary:180m-flash, whisper:small, whisper:turbo
                          a speech model on this computer, no key (audio/local_speech.py)
  fake:<text>             returns fixed text (tests)

`stt_language` (config, `--stt-language`) is an ISO 639-1 code such as "es"
sent as the transcription `language` (Gemini: named in its prompt); empty
means the service detects it.
"""

from __future__ import annotations

import base64
import io
import ipaddress
import math
import re
import time
import unicodedata
import wave
from typing import Protocol, Sequence

import httpx

from ..config import Config, normalize_stt_custom_words, split_spec
from ..providers._http import _safe_error_text, client
from .local_speech import LocalSpeechError, LocalTranscription, is_local

LOCAL_VENDOR = "whisper-local"
LOCAL_RATE = 16000  # what Whisper models take; resampling here keeps the server simple
LOCAL_DEFAULT_MODEL = "whisper-1"  # whisper.cpp ignores the name; faster-whisper servers want a real one

# Codes for the languages the docs and the app offer. Any ISO 639-1 code works.
LANGUAGES = {
    "en": "English",
    "es": "Spanish",
    "fr": "French",
    "de": "German",
    "pt": "Portuguese",
    "ar": "Arabic",
    "hi": "Hindi",
    "zh": "Chinese",
    "ja": "Japanese",
    "ko": "Korean",
    "ru": "Russian",
    "it": "Italian",
    "nl": "Dutch",
    "pl": "Polish",
    "tr": "Turkish",
    "uk": "Ukrainian",
}
_CODE = re.compile(r"^[a-z]{2,3}$")


def normalize_language(code: str | None) -> str:
    """ "es", "ES", "pt-BR", "pt_BR" -> "es", "es", "pt", "pt". "" or "auto" -> "".

    Whisper takes the bare ISO 639-1 code; the region only matters to the
    planner, which reads the same language either way."""
    raw = (code or "").strip().lower().replace("_", "-")
    if raw in {"", "auto", "detect"}:
        return ""
    base = raw.split("-", 1)[0]
    if not _CODE.match(base):
        raise ValueError(f"unknown language {code!r}: use an ISO 639-1 code such as es, fr or pt-BR, or auto")
    return base


def language_name(code: str | None) -> str:
    base = normalize_language(code)
    return LANGUAGES.get(base, base)


VENDOR_LABELS = {"openai": "OpenAI", "groq": "Groq", "deepseek": "DeepSeek", "gemini": "Gemini"}


class MissingSTTKey(RuntimeError):
    """The configured speech-to-text vendor has no key."""

    def __init__(self, name: str):
        super().__init__(f"no API key for STT {name}")
        vendor = split_spec(name)[0]
        self.vendor_label = VENDOR_LABELS.get(vendor, vendor)


def missing_key(stt: object) -> bool:
    """True when `stt` would refuse every utterance for want of a key, so a
    caller can say so before recording instead of after each utterance.
    Local, scripted and keyless backends have no key to miss. The backends'
    own transcribe() checks the same `key_missing`, so the two never disagree."""
    return getattr(stt, "key_missing", False) is True


class STT(Protocol):
    name: str

    async def transcribe(self, pcm: bytes, rate: int) -> str: ...


def pcm_to_wav(pcm: bytes, rate: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


# Local OpenAI-compatible servers (LiteLLM, vLLM, faster-whisper-server, ...)
# often run without a key, like the openai-compatible planner provider.
KEYLESS_VENDORS = {"openai-compatible"}

_JOIN_CHARS = set(" \t\n\r-_.+/")


def _is_word_char(ch: str) -> bool:
    return ch != "_" and unicodedata.category(ch)[0] in "LNM"


# Scripts written without spaces between words or with particles attached
# directly to loanwords (e.g. CJK verbs like 打开 = "open", Korean particles
# like 을/에서). They can sit next to Latin text in one _iter_words token, so
# they are never fuzzy-matched.
_UNSPACED_SCRIPT_RANGES = (
    (0x0E00, 0x0E7F),  # Thai
    (0x0E80, 0x0EFF),  # Lao
    (0x1000, 0x109F),  # Myanmar
    (0x1100, 0x11FF),  # Hangul Jamo
    (0x1780, 0x17FF),  # Khmer
    (0x19E0, 0x19FF),  # Khmer Symbols
    (0x3005, 0x3007),  # CJK iteration mark (々) and ideographic zero (〇)
    (0x3040, 0x309F),  # Hiragana
    (0x30A0, 0x30FF),  # Katakana
    (0x3100, 0x312F),  # Bopomofo
    (0x3130, 0x318F),  # Hangul Compatibility Jamo
    (0x31A0, 0x31BF),  # Bopomofo Extended
    (0x31F0, 0x31FF),  # Katakana Phonetic Extensions
    (0x3400, 0x4DBF),  # CJK Unified Ideographs Extension A
    (0x4E00, 0x9FFF),  # CJK Unified Ideographs
    (0xA960, 0xA97F),  # Hangul Jamo Extended-A
    (0xAC00, 0xD7FF),  # Hangul Syllables + Jamo Extended-B
    (0xF900, 0xFAFF),  # CJK Compatibility Ideographs
    (0xFF66, 0xFF9F),  # Halfwidth Katakana
    (0x20000, 0x2FA1F),  # CJK Unified Ideographs Extensions B-F + Compatibility Supplement
    (0x30000, 0x323AF),  # CJK Unified Ideographs Extensions G-I
)


def _is_unspaced_script(ch: str) -> bool:
    code = ord(ch)
    return any(lo <= code <= hi for lo, hi in _UNSPACED_SCRIPT_RANGES)


def _has_unspaced_script(s: str) -> bool:
    return any(_is_unspaced_script(ch) for ch in s)


def _iter_words(text: str) -> list[tuple[int, int, str]]:
    """Word spans: letters, numbers and combining marks (so marks stay with
    their word), internal apostrophes before a word character, and trailing
    +/# (C++, C#)."""
    words: list[tuple[int, int, str]] = []
    i, n = 0, len(text)
    while i < n:
        if not _is_word_char(text[i]):
            i += 1
            continue
        start = i
        i += 1
        while i < n:
            if _is_word_char(text[i]):
                i += 1
            elif text[i] in "'\u2019" and i + 1 < n and _is_word_char(text[i + 1]):
                i += 1
            else:
                break
        while i < n and text[i] in "+#":
            i += 1
        words.append((start, i, text[start:i]))
    return words


def _token_key(token: str) -> str:
    return unicodedata.normalize("NFC", token).casefold()


def _edit_distance(a: str, b: str) -> int:
    if a == b:
        return 0
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _fold_repeats(s: str) -> str:
    return re.sub(r"(.)\1+", r"\1", s)


# Everyday, command and confirmation words. Fuzzy post-correction must never
# rewrite these: a spoken "yes" turning into a contact name would confirm a
# dangerous action. Exact matches still adopt the configured spelling.
_COMMON_WORDS = frozenset(
    """
    a about above action add after again against ago all also always am an and
    any app application are around as ask at attach back be because been before
    being below between both box browser but button by call can cancel change
    check choose click close code come confirm copy could create cut delete did
    do does doing done down each edit else email enable end enter every file
    find first for forward from get give go good great had has have he hello
    help her here hide him his how i if in into is it its just keep know last
    late left let like line list long look mail make many maybe me message more
    most move much must my name need never new next no none nope not note now
    of off ok okay on once one only open or other our out over page paste pause
    please press print quit read redo remove rename repeat replace reply resume
    return right run save say screen scroll search see select send set share
    she should show so some sorry start stop submit such switch tab tabs take
    tell text than thank thanks that the their them then there these they
    thing think this those time to today toggle type undo update upload very
    wait want was way we well were what when where which while who why will
    window with word work would write yeah yep yes you your grow
    """.split()
)


def _near_match_distance(a: str, b: str) -> int | None:
    """Strict fuzzy match for custom-word post-correction; returns the edit
    distance of a match, else None.

    Only 6+ letter words (counted before folding doubled letters) can
    fuzzy-match, and never common English words. Short names like Tess, Anna,
    Mike, Dave, Kate, Groq or Nest therefore only match exactly
    (case-insensitively). Doubled letters count once, but only after the
    length checks, so a word can never fold below the length guard. Tokens
    containing unspaced scripts never fuzzy-match: edit distance could delete
    a CJK command verb next to a Latin term."""
    a = unicodedata.normalize("NFC", a)
    b = unicodedata.normalize("NFC", b)
    if _has_unspaced_script(a) or _has_unspaced_script(b):
        return None
    if len(a) < 6 or len(b) < 6:
        return None
    ca, cb = a.casefold(), b.casefold()
    if ca in _COMMON_WORDS or cb in _COMMON_WORDS:
        return None
    fa, fb = _fold_repeats(ca), _fold_repeats(cb)
    if min(len(fa), len(fb)) < 5:
        return None
    if abs(len(fa) - len(fb)) > 2:
        return None
    d = _edit_distance(fa, fb)
    longest = max(len(fa), len(fb))
    if d <= 1 or (d <= 2 and d * 4 <= longest):
        return d
    return None


def _near_match(a: str, b: str) -> bool:
    return _near_match_distance(a, b) is not None


def _separators_ok(text: str, matches: list[tuple[int, int, str]]) -> bool:
    for left, right in zip(matches, matches[1:]):
        sep = text[left[1] : right[0]]
        if not sep or any(ch not in _JOIN_CHARS for ch in sep):
            return False
    return True


def _fold_token_clusters(token: str) -> tuple[str, list[int], list[bool]]:
    """NFC-normalize and casefold combining-character clusters while keeping
    exact source indices into `token` and whether each folded position belongs
    to an unspaced script. Unmatched substrings in `token` stay byte-for-byte
    unchanged (including NFD sequences)."""
    folded: list[str] = []
    offsets = [0]
    unspaced: list[bool] = []
    i, n = 0, len(token)
    while i < n:
        end = i + 1
        while end < n and unicodedata.category(token[end])[0] == "M":
            end += 1
        cluster = token[i:end]
        nfc_cluster = unicodedata.normalize("NFC", cluster)
        piece = nfc_cluster.casefold()
        is_unspaced = _is_unspaced_script(nfc_cluster[0])
        folded.append(piece)
        unspaced.extend([is_unspaced] * len(piece))
        offsets.extend([-1] * (len(piece) - 1))
        offsets.append(end)
        i = end
    return "".join(folded), offsets, unspaced


def _replace_inside_token(token: str, single_entries: Sequence[tuple[str, str]]) -> str | None:
    """Exact case-insensitive replacement of single-token custom words inside
    a token that contains an unspaced script. `single_entries` must be sorted
    by key length descending. Matches only at script-safe boundaries, so
    Latin/Cyrillic/Greek/Devanagari/numeric words are never split. Returns
    None when nothing changes, leaving the token byte-for-byte untouched."""
    folded, offsets, unspaced = _fold_token_clusters(token)
    parts: list[str] = []
    cursor = 0
    pos = 0
    changed = False
    while pos < len(folded):
        found: tuple[int, int, int, str] | None = None
        if offsets[pos] != -1:
            for word, key in single_entries:
                end_folded = pos + len(key)
                if end_folded > len(folded) or offsets[end_folded] == -1:
                    continue
                if not folded.startswith(key, pos):
                    continue
                if pos > 0 and not (unspaced[pos - 1] or unspaced[pos]):
                    continue
                if end_folded < len(folded) and not (unspaced[end_folded - 1] or unspaced[end_folded]):
                    continue
                start, end = offsets[pos], offsets[end_folded]
                found = (start, end, end_folded, word)
                break
        if found is None:
            pos += 1
            continue
        start, end, pos, word = found
        if token[start:end] != word:
            changed = True
        parts.append(token[cursor:start])
        parts.append(word)
        cursor = end
    if not changed:
        return None
    parts.append(token[cursor:])
    return "".join(parts)


def apply_custom_words(text: str, custom_words: Sequence[str]) -> str:
    """Post-correct configured words/phrases in a transcript.

    Exact case-insensitive matches adopt the configured spelling. Fuzzy
    matches are strict: only whole 6+ letter non-common words/phrases within
    a small edit distance are replaced, keeping surrounding punctuation and
    untouched text byte-for-byte. Tokens containing unspaced scripts only
    take exact single-token matches at script-safe boundaries.
    """
    if not text:
        return text
    words = normalize_stt_custom_words(list(custom_words))
    if not words:
        return text
    entries: list[tuple[str, list[str]]] = []
    for word in words:
        tokens = [_token_key(w) for _, _, w in _iter_words(word)]
        if tokens:
            entries.append((word, tokens))
    if not entries:
        return text
    single_entries = sorted(
        ((word, tokens[0]) for word, tokens in entries if len(tokens) == 1),
        key=lambda entry: len(entry[1]),
        reverse=True,
    )
    matches = _iter_words(text)
    if not matches:
        return text
    max_n = max(len(tokens) for _, tokens in entries)
    parts: list[str] = []
    cursor = 0
    i = 0
    while i < len(matches):
        found: tuple[int, str] | None = None
        # Exact matches first, longest phrase first.
        for n in range(min(max_n, len(matches) - i), 0, -1):
            window = matches[i : i + n]
            if not _separators_ok(text, window):
                continue
            lowered = [_token_key(m[2]) for m in window]
            for word, tokens in entries:
                if len(tokens) == n and tokens == lowered:
                    found = (n, word)
                    break
            if found:
                break
        if found is None:
            # Fuzzy matches, longest phrase first, then smallest edit distance.
            for n in range(min(max_n, len(matches) - i), 0, -1):
                window = matches[i : i + n]
                if not _separators_ok(text, window):
                    continue
                lowered = [_token_key(m[2]) for m in window]
                if any(token in _COMMON_WORDS for token in lowered):
                    continue
                target = " ".join(lowered)
                best: tuple[int, str] | None = None
                best_d = 99
                tied = False
                for word, tokens in entries:
                    if len(tokens) != n:
                        continue
                    source = " ".join(tokens)
                    d = _near_match_distance(source, target)
                    if d is not None:
                        if d < best_d:
                            best, best_d, tied = (n, word), d, False
                        elif d == best_d and best is not None and best[1] != word:
                            tied = True
                if tied:
                    break
                if best is not None:
                    found = best
                    break
        if found is not None:
            n, word = found
            start, end = matches[i][0], matches[i + n - 1][1]
            parts.append(text[cursor:start])
            parts.append(word)
            cursor = end
            i += n
        else:
            token = matches[i][2]
            if single_entries and _has_unspaced_script(token):
                replaced = _replace_inside_token(token, single_entries)
                if replaced is not None:
                    start, end = matches[i][0], matches[i][1]
                    parts.append(text[cursor:start])
                    parts.append(replaced)
                    cursor = end
            i += 1
    parts.append(text[cursor:])
    return "".join(parts)


class OpenAITranscription:
    def __init__(
        self,
        model: str,
        api_key: str | None,
        base_url: str,
        vendor: str = "openai",
        language: str = "",
        custom_words: Sequence[str] = (),
    ):
        self.model = model
        self.vendor = vendor
        self.name = f"{vendor}:{model}"
        self._key = api_key
        self.base_url = base_url
        self.language = normalize_language(language)
        self.custom_words = normalize_stt_custom_words(list(custom_words))
        self.last_ms = 0.0
        self.last_request: dict[str, str] = {}  # form fields of the last call (tests, logs); never the key

    def form(self) -> dict[str, str]:
        data = {"model": self.model, "response_format": "json"}
        if self.language:
            data["language"] = self.language
        if self.custom_words:
            data["prompt"] = ", ".join(self.custom_words)
        return data

    @property
    def key_missing(self) -> bool:
        return not self._key and self.vendor not in KEYLESS_VENDORS

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        if self.key_missing:
            raise MissingSTTKey(self.name)
        t0 = time.perf_counter()
        data = self.form()
        self.last_request = data
        resp = await client(self.base_url).post(
            f"{self.base_url}/audio/transcriptions",
            headers={"authorization": f"Bearer {self._key}"} if self._key else {},
            data=data,
            files={"file": ("audio.wav", pcm_to_wav(pcm, rate), "audio/wav")},
            timeout=httpx.Timeout(30.0),
        )
        self.last_ms = (time.perf_counter() - t0) * 1000
        if resp.status_code >= 400:
            raise RuntimeError(f"STT HTTP {resp.status_code}: {_safe_error_text(resp.content, 200)}")
        return apply_custom_words((resp.json().get("text") or "").strip(), self.custom_words)


class GeminiTranscription:
    _PROMPT = "Transcribe this audio verbatim. Return only the spoken words, or an empty string if there is no speech."

    def __init__(
        self,
        model: str,
        api_key: str | None,
        base_url: str,
        language: str = "",
        custom_words: Sequence[str] = (),
    ):
        self.model = (model or "gemini-3.5-flash-lite").removeprefix("models/")
        self.name = f"gemini:{self.model}"
        self._key = api_key
        self.base_url = base_url
        self.language = normalize_language(language)
        self.custom_words = normalize_stt_custom_words(list(custom_words))
        self.last_ms = 0.0

    @property
    def prompt(self) -> str:
        prompt = self._PROMPT
        if self.language:
            prompt = f"The speaker uses {language_name(self.language)}. " + prompt
        if self.custom_words:
            prompt += (
                "\nUse these exact spellings for names, products or terms you hear: "
                + ", ".join(self.custom_words)
                + "."
            )
        return prompt

    @property
    def key_missing(self) -> bool:
        return not self._key

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        if self.key_missing:
            raise MissingSTTKey(self.name)
        audio_b64 = base64.b64encode(pcm_to_wav(pcm, rate)).decode("ascii")
        payload = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"inline_data": {"mime_type": "audio/wav", "data": audio_b64}},
                        {"text": self.prompt},
                    ],
                }
            ],
            "generationConfig": {"temperature": 0.0, "maxOutputTokens": 256},
        }
        t0 = time.perf_counter()
        resp = await client(self.base_url).post(
            f"{self.base_url}/models/{self.model}:generateContent",
            headers={"x-goog-api-key": self._key, "content-type": "application/json"},
            json=payload,
            timeout=httpx.Timeout(30.0),
        )
        self.last_ms = (time.perf_counter() - t0) * 1000
        if resp.status_code >= 400:
            raise RuntimeError(f"STT HTTP {resp.status_code}: {_safe_error_text(resp.content, 200)}")
        parts = [
            part.get("text", "")
            for cand in resp.json().get("candidates", [])
            for part in cand.get("content", {}).get("parts", [])
            if part.get("text") and not part.get("thought")
        ]
        return apply_custom_words("".join(parts).strip(), self.custom_words)


class LocalURLError(ValueError):
    """The local speech-to-text URL is not a loopback address."""


def loopback_url(url: str) -> str:
    """The base URL if it points at this Mac's loopback interface, else raise.

    Only literal 127.0.0.0/8 or ::1 pass: a name such as "localhost" could be
    pointed elsewhere in /etc/hosts, and anything else would send the audio
    off the Mac."""
    try:
        u = httpx.URL(url)
    except Exception as exc:
        raise LocalURLError(f"bad local speech-to-text URL {url!r}") from exc
    if u.scheme not in {"http", "https"} or not u.host:
        raise LocalURLError(f"local speech-to-text URL must be http://127.0.0.1:PORT/v1, got {url!r}")
    try:
        ok = ipaddress.ip_address(u.host).is_loopback
    except ValueError:
        ok = False
    if not ok:
        raise LocalURLError(f"local speech-to-text must listen on 127.0.0.1 (this Mac only), got host {u.host!r}")
    if u.userinfo:
        raise LocalURLError("local speech-to-text URL must not carry a user name or password")
    return str(u).rstrip("/")


class LocalWhisper(OpenAITranscription):
    """OpenAI-compatible transcription on a Whisper server bound to loopback.

    Audio stays on this Mac: the URL must be 127.0.0.1 or ::1, redirects are
    refused (never followed), proxy settings from the environment are ignored
    (a proxy would carry the audio off the Mac), and no key is sent."""

    def __init__(
        self,
        model: str,
        base_url: str,
        language: str = "",
        timeout_s: float = 60.0,
        custom_words: Sequence[str] = (),
    ):
        super().__init__(
            model or LOCAL_DEFAULT_MODEL,
            None,
            loopback_url(base_url),
            LOCAL_VENDOR,
            language,
            custom_words,
        )
        self.timeout_s = timeout_s

    @property
    def key_missing(self) -> bool:
        return False  # a Whisper server on this Mac takes no key

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            trust_env=False, follow_redirects=False, timeout=httpx.Timeout(self.timeout_s, connect=2.0)
        )

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        from .sources import resample

        t0 = time.perf_counter()
        data = self.form()
        self.last_request = data
        wav = pcm_to_wav(resample(pcm, rate, LOCAL_RATE), LOCAL_RATE)
        url = f"{self.base_url}/audio/transcriptions"
        try:
            async with self._client() as c:
                resp = await c.post(url, data=data, files={"file": ("audio.wav", wav, "audio/wav")})
        except httpx.TransportError as exc:
            # The message is the whole hint the app's 40-character overlay
            # shows; brain.log gets the detail. Only the loopback host and
            # port are named, never the URL's path or query.
            where = httpx.URL(self.base_url).netloc.decode("ascii")
            raise LocalSpeechError(
                "No local Whisper server. See Settings.",
                f"No local Whisper server answers at {where} ({type(exc).__name__}). Start it as in "
                "the README section Voice that stays on your Mac, pick a speech model on this Mac, or turn off Voice stays on this Mac "
                "in Settings > Voice.",
            ) from exc
        self.last_ms = (time.perf_counter() - t0) * 1000
        if resp.is_redirect or 300 <= resp.status_code < 400:
            # The audio reached the loopback server; only the redirect is not followed.
            raise LocalSpeechError(
                f"Local Whisper redirected (HTTP {resp.status_code}).",
                f"Local Whisper redirected (HTTP {resp.status_code}); not followed.",
            )
        if resp.status_code >= 400:
            # No server text: it can echo the transcript or the request.
            raise LocalSpeechError(
                f"Local Whisper error (HTTP {resp.status_code}).",
                f"Local Whisper error (HTTP {resp.status_code}). Try again or type.",
            )
        try:
            text = (resp.json().get("text") or "").strip()
        except (ValueError, AttributeError):
            raise LocalSpeechError(
                "Local Whisper answer unreadable.", "Local Whisper returned an unreadable answer."
            ) from None
        return apply_custom_words(text, self.custom_words)


async def probe_local(base_url: str, timeout_s: float = 1.0) -> str:
    """Does a local Whisper server answer? Plain words, never raises.

    Asks for a tiny GET (the model list when the server has one, else its
    front page); sends no audio. Same loopback, no-redirect, no-proxy rules."""
    try:
        base = loopback_url(base_url)
    except LocalURLError as exc:
        return f"REFUSED: {exc}"
    origin = str(httpx.URL(base).copy_with(path="/", query=None, fragment=None))
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=timeout_s) as c:
        for url in (f"{base}/models", origin):
            try:
                r = await c.get(url)
            except httpx.TransportError:
                return f"not running ({base})"
            if r.is_redirect:
                return f"REFUSED: {url} redirects elsewhere"
            if r.status_code < 400:
                return f"answers at {base}"
    return f"answers at {base} (HTTP {r.status_code} on GET; transcription not checked)"


class AudioTooLong(RuntimeError):
    """The speech service takes shorter audio than this. Nothing was sent."""

    def __init__(self, vendor_label: str, seconds: float, limit_s: float):
        super().__init__(
            f"{vendor_label} speech-to-text takes at most {limit_s:.0f} s at a time; "
            f"this was {math.ceil(seconds)} s, so nothing was sent"
        )
        self.vendor_label, self.seconds, self.limit_s = vendor_label, seconds, limit_s


def pcm_seconds(pcm: bytes, rate: int) -> float:
    """Length of 16-bit mono PCM."""
    return len(pcm) / (2 * rate) if rate > 0 else 0.0


class DeepSeekTranscription:
    """The endpoint has no model field and detects the language itself."""

    MAX_SECONDS = 120.0  # DeepSeek's per-request audio cap

    def __init__(self, api_key: str | None, base_url: str, custom_words: Sequence[str] = ()):
        self.name = "deepseek:asr"
        self._key = api_key
        self.base_url = base_url
        self.custom_words = normalize_stt_custom_words(list(custom_words))
        self.last_ms = 0.0

    @property
    def key_missing(self) -> bool:
        return not self._key

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        if self.key_missing:
            raise MissingSTTKey(self.name)
        # Checked before upload: a longer recording would only come back as an
        # error after leaving the Mac. (Push to talk can run past 2 minutes.)
        if (seconds := pcm_seconds(pcm, rate)) > self.MAX_SECONDS:
            raise AudioTooLong("DeepSeek", seconds, self.MAX_SECONDS)
        t0 = time.perf_counter()
        resp = await client(self.base_url).post(
            f"{self.base_url}/v1/tools/asr",
            headers={"authorization": f"Bearer {self._key}"},
            files={"file": ("audio.wav", pcm_to_wav(pcm, rate), "audio/wav")},
            timeout=httpx.Timeout(30.0),
        )
        self.last_ms = (time.perf_counter() - t0) * 1000
        if resp.status_code >= 400:
            raise RuntimeError(f"STT HTTP {resp.status_code}: {_safe_error_text(resp.content, 200)}")
        return apply_custom_words((resp.json().get("text") or "").strip(), self.custom_words)


class SpeechOff(RuntimeError):
    """Push to talk is off: the planner runs on this computer and no speech
    model was picked for it (public #1220, safety/egress.keep_local)."""


class OffSTT:
    """stt = "off": refuses every utterance before any audio goes anywhere."""

    name = "off"

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        raise SpeechOff("push to talk is off: pick a speech model on this computer, or set stt")


class FakeSTT:
    def __init__(self, text: str = "", custom_words: Sequence[str] = ()):
        self.text = text
        self.custom_words = normalize_stt_custom_words(list(custom_words))
        self.name = "fake"
        self.calls = 0

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        self.calls += 1
        # Partial transcripts grow with audio length, like a real recognizer.
        words = self.text.split()
        secs = len(pcm) / 2 / rate
        n = max(1, min(len(words), int(secs * 3)))
        return apply_custom_words(" ".join(words[:n]), self.custom_words)


def voice_stays_local(config: Config) -> bool:
    """True when speech-to-text is the loopback Whisper server or a speech
    model the brain runs itself ("Voice stays on this Mac"). Live mode, which
    streams the mic to its model, is refused then."""
    return split_spec(config.stt)[0] == LOCAL_VENDOR or is_local(config.stt)


def make_stt(spec: str, config: Config) -> STT:
    vendor, model = split_spec(spec)
    language = getattr(config, "stt_language", "")
    words = getattr(config, "stt_custom_words", [])
    if vendor == "fake":
        return FakeSTT(model, words)
    if vendor == "off":
        return OffSTT()
    if vendor == LOCAL_VENDOR:
        return LocalWhisper(model, config.base_url_unchecked(LOCAL_VENDOR), language, custom_words=words)
    if vendor in {"openai", "groq", "openai-compatible"}:
        return OpenAITranscription(model, config.api_key(vendor), config.base_url(vendor), vendor, language, words)
    if vendor == "deepseek":
        return DeepSeekTranscription(config.api_key("deepseek"), config.base_url("deepseek"), words)
    if is_local(spec):
        return LocalTranscription(spec, normalize_language(language), words)
    if vendor == "gemini":
        return GeminiTranscription(model, config.api_key("gemini"), config.base_url("gemini"), language, words)
    raise ValueError(f"unknown STT {spec!r}")
