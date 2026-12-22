"""Sanity checks for the macOS shell. Also render --render-onboarding on a Mac."""

import json
import re
from pathlib import Path

RESOURCES = Path(__file__).resolve().parents[1] / "app" / "Resources"


def strings(name):
    pairs = []
    for line in (RESOURCES / "zh-Hans.lproj" / name).read_text(encoding="utf-8").splitlines():
        key, value = line.removesuffix(";").split(" = ", 1)
        pairs.append((json.loads(key), json.loads(value)))
    assert len(pairs) == len(dict(pairs))
    return dict(pairs)


def test_modes_and_consent_have_distinct_chinese_labels():
    labels = strings("Localizable.strings")
    keys = ["Dry-run", "Background", "Guide", "Drive", "I understand", "Whole screen", "Private mode: one app"]
    assert len({labels[k] for k in keys}) == len(keys)
    assert all(re.search(r"[一-龥]", labels[k]) for k in keys)
    assert "不会" in labels["Shows what it would do. Nothing is clicked."]
    assert "中文" in labels["Smallest, 99 languages. About 2 s a sentence on an Intel Mac; weak on single words."]


def test_usage_descriptions_match_application():
    import plistlib

    info = plistlib.loads((RESOURCES / "Freefall-Info.plist").read_bytes())
    translations = strings("InfoPlist.strings")
    assert set(translations) == {k for k in info if k.endswith("UsageDescription")}
    assert all(re.search(r"[一-龥]", v) for v in translations.values())
