"""Non secret model profiles for the Windows desktop workspace."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import tempfile

from .config import split_spec

PROFILE_VENDORS = frozenset({
    "openai", "openrouter", "gemini", "ollama", "lmstudio", "vllm", "fake",
    "chatgpt", "codex", "anthropic", "claude", "google", "openai-compatible",
})
_NAME = re.compile(r"[^\x00-\x1f]{1,64}\Z")


def validate_profile(name: str, spec: str) -> tuple[str, str]:
    name, spec = str(name).strip(), str(spec).strip()
    if not _NAME.fullmatch(name):
        raise ValueError("Profile name must be 1-64 printable characters.")
    vendor, model = split_spec(spec)
    if vendor not in PROFILE_VENDORS:
        raise ValueError(f"Unsupported provider in profile: {vendor or '(empty)'}")
    if not model and vendor not in {"fake", "chatgpt", "codex"}:
        raise ValueError(f"Add a model after {vendor}:")
    if len(spec) > 12000:
        raise ValueError("Provider spec is too long.")
    return name, spec


def clean_profiles(value: object) -> dict:
    """Keep only the public profile fields; reject malformed records."""
    if not isinstance(value, dict):
        return {"profiles": [], "default": ""}
    profiles, seen = [], set()
    raw_profiles = value.get("profiles", [])
    if isinstance(raw_profiles, list):
        for item in raw_profiles[:100]:
            if not isinstance(item, dict) or type(item.get("enabled", True)) is not bool:
                continue
            try:
                name, spec = validate_profile(item.get("name", ""), item.get("spec", ""))
            except (TypeError, ValueError):
                continue
            if name.casefold() in seen:
                continue
            seen.add(name.casefold())
            profiles.append({"name": name, "spec": spec, "enabled": item.get("enabled", True)})
    requested_default = value.get("default", "")
    default = ""
    if isinstance(requested_default, str):
        default = next((p["name"] for p in profiles
                        if p["enabled"] and p["name"].casefold() == requested_default.casefold()), "")
    return {"profiles": profiles, "default": default}


def load_profiles(path: Path) -> dict:
    return load_profiles_with_error(path)[0]


def load_profiles_with_error(path: Path) -> tuple[dict, str | None]:
    """Load profiles and retain a user-facing error for malformed files."""
    try:
        return clean_profiles(json.loads(path.read_text(encoding="utf-8"))), None
    except FileNotFoundError:
        return {"profiles": [], "default": ""}, None
    except (OSError, ValueError) as exc:
        return {"profiles": [], "default": ""}, str(exc)


def save_profiles(path: Path, value: object) -> dict:
    clean = clean_profiles(value)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(prefix=path.name, suffix=".tmp", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(clean, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return clean


def upsert(value: object, name: str, spec: str, *, enabled: bool = True) -> dict:
    if type(enabled) is not bool:
        raise ValueError("enabled must be boolean")
    name, spec = validate_profile(name, spec)
    clean = clean_profiles(value)
    existing = next((p for p in clean["profiles"] if p["name"].casefold() == name.casefold()), None)
    if existing and existing["name"] != name:
        raise ValueError("Profile names are case insensitive.")
    clean["profiles"] = [p for p in clean["profiles"] if p["name"] != name]
    clean["profiles"].append({"name": name, "spec": spec, "enabled": enabled})
    if not enabled and clean["default"] == name:
        clean["default"] = ""
    return clean_profiles(clean)


def replace_profile(value: object, old_name: str, name: str, spec: str, *, enabled: bool | None = None) -> dict:
    """Replace one profile while preserving its enabled and default state."""
    clean = clean_profiles(value)
    old_name = str(old_name).strip()
    original = next((p for p in clean["profiles"] if p["name"].casefold() == old_name.casefold()), None)
    if original is None:
        raise ValueError("The model profile no longer exists.")
    clean["profiles"] = [p for p in clean["profiles"] if p["name"].casefold() != old_name.casefold()]
    replaced = upsert(clean, name, spec, enabled=original["enabled"] if enabled is None else enabled)
    if clean["default"] == original["name"]:
        replaced["default"] = replaced["profiles"][-1]["name"]
    return clean_profiles(replaced)


def set_default(value: object, name: str) -> dict:
    clean = clean_profiles(value)
    profile = next((p for p in clean["profiles"]
                    if p["name"].casefold() == str(name).casefold() and p["enabled"]), None)
    if profile is None:
        raise ValueError("Choose an enabled model profile as the default.")
    clean["default"] = profile["name"]
    return clean


def remove(value: object, name: str) -> dict:
    clean = clean_profiles(value)
    name = str(name).strip()
    removed = {p["name"] for p in clean["profiles"] if p["name"].casefold() == name.casefold()}
    clean["profiles"] = [p for p in clean["profiles"] if p["name"].casefold() != name.casefold()]
    if clean["default"] in removed:
        clean["default"] = ""
    return clean
