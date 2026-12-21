"""Custom speech vocabulary and accent normalization (OS-neutral).

Rewrites known speech-recognition mishearings (e.g. accented app names) into
the target names the user meant, using a single-pass longest-match substitution
backed by `<data_dir>/custom_vocab.json`.

Dictation commands (`type "..."`, `输入...`, `在当前界面输入...`) are left
verbatim so user-dictated body text is never altered.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

from ..private_fs import ensure_private_dir, restrict_file_to_owner

MAX_ENTRIES = 256
MAX_TERM_CHARS = 80
VOCAB_FILENAME = "custom_vocab.json"

# High-precision built-in Chinese accent defaults (never ambiguous with ordinary prose).
DEFAULT_VOCAB: dict[str, str] = {
    "erjie浏览器": "Edge浏览器",
    "鹅捷浏览器": "Edge浏览器",
    "爱捷浏览器": "Edge浏览器",
    "比利比利": "bilibili",
    "毕里毕里": "bilibili",
    "击断器": "计算器",
    "记事奔": "记事本",
    "微爱思扣的": "VSCode",
}

# Explicit dictation prefixes whose payload must remain verbatim.
_DICTATION_PREFIX = re.compile(
    r"^(?:"
    r"type\s+"
    r"|输入[\s，,：:]"
    r"|在当前(?:界面|窗口|页面)输入"
    r"|在这(?:个|一)(?:页面|网页|窗口)(?:里)?输入"
    r"|写一段"
    r"|帮我输入"
    r")",
    re.I,
)

# Simple stat-keyed cache: path -> (mtime_ns, size, parsed_dict)
_CACHE: dict[Path, tuple[int, int, dict[str, str]]] = {}


def _clean_term(raw: object) -> str:
    if not isinstance(raw, str):
        return ""
    s = " ".join(raw.strip().split())
    if not s or len(s) > MAX_TERM_CHARS or not s.isprintable():
        return ""
    return s


def vocab_path(data_dir: str | Path) -> Path:
    return Path(data_dir).expanduser() / VOCAB_FILENAME


def load_vocab(data_dir: str | Path | None) -> dict[str, str]:
    """Load user vocabulary mappings from `<data_dir>/custom_vocab.json`.

    Returns `{}` when the file does not exist or cannot be parsed. Cached by
    `(mtime_ns, st_size)` so edits made from the GUI take effect immediately
    without restarting the brain.
    """
    if not data_dir:
        return {}
    path = vocab_path(data_dir)
    try:
        st = path.stat()
    except OSError:
        _CACHE.pop(path, None)
        return {}
    key = (st.st_mtime_ns, st.st_size)
    cached = _CACHE.get(path)
    if cached is not None and cached[0] == key[0] and cached[1] == key[1]:
        return dict(cached[2])
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    cleaned: dict[str, str] = {}
    for k, v in raw.items():
        ck = _clean_term(k)
        if not ck:
            continue
        # Empty value explicitly disables a built-in default entry.
        if v == "":
            cleaned[ck] = ""
            continue
        cv = _clean_term(v)
        if cv:
            cleaned[ck] = cv
        if len(cleaned) >= MAX_ENTRIES:
            break
    if len(_CACHE) >= 32:
        _CACHE.clear()
    _CACHE[path] = (key[0], key[1], cleaned)
    return dict(cleaned)


def save_vocab(data_dir: str | Path, mapping: dict[str, str]) -> Path:
    """Validate and atomically persist `mapping` to `<data_dir>/custom_vocab.json`."""
    path = vocab_path(data_dir)
    cleaned: dict[str, str] = {}
    for k, v in mapping.items():
        ck = _clean_term(k)
        if not ck:
            continue
        if v == "":
            cleaned[ck] = ""
        else:
            cv = _clean_term(v)
            if cv:
                cleaned[ck] = cv
        if len(cleaned) >= MAX_ENTRIES:
            break
    ensure_private_dir(path.parent)
    payload = json.dumps(cleaned, ensure_ascii=False, indent=2) + "\n"
    fd, tmp = tempfile.mkstemp(prefix=".custom_vocab.", suffix=".tmp", dir=path.parent)
    tmp_path = Path(tmp)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(payload)
        restrict_file_to_owner(tmp_path)
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    _CACHE.pop(path, None)
    return path


def _is_ascii_word(s: str) -> bool:
    return all(ch.isascii() and (ch.isalnum() or ch in "_-") for ch in s)


def apply_vocab(
    text: str,
    user_rules: dict[str, str] | None = None,
    *,
    include_defaults: bool = True,
) -> str:
    """Apply single-pass longest-match accent/vocabulary normalization to `text`.

    Leaves explicit dictation requests (`type ...`, `输入...`) verbatim.
    """
    if not isinstance(text, str) or not text.strip():
        return text
    if _DICTATION_PREFIX.match(text.lstrip()):
        return text

    merged: dict[str, str] = {}
    if include_defaults:
        for k, v in DEFAULT_VOCAB.items():
            merged[k.casefold()] = v
    key_forms: dict[str, str] = {k.casefold(): k for k in (DEFAULT_VOCAB if include_defaults else {})}
    if user_rules:
        for k, v in user_rules.items():
            ck = _clean_term(k)
            if not ck:
                continue
            cf = ck.casefold()
            if v == "":
                merged.pop(cf, None)
                key_forms.pop(cf, None)
            else:
                cv = _clean_term(v)
                if cv:
                    merged[cf] = cv
                    key_forms[cf] = ck

    if not merged:
        return text

    # Longest keys first so multi-word or longer phrases win over substrings.
    ordered = sorted(key_forms.values(), key=len, reverse=True)
    parts: list[str] = []
    for k in ordered:
        esc = re.escape(k)
        if _is_ascii_word(k):
            parts.append(rf"(?<![A-Za-z0-9_]){esc}(?![A-Za-z0-9_])")
        else:
            parts.append(esc)
    pattern = re.compile("|".join(parts), re.I)
    return pattern.sub(lambda m: merged.get(m.group(0).casefold(), m.group(0)), text)
