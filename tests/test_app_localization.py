"""The Mac app's interface languages, checked: the Korean files are well formed,
every key has a translation, every line the Swift code asks for exists, and no
English behaviour depends on a language being installed.
"""

import re
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / "app"
SOURCES = APP / "Sources"
KO = APP / "Resources" / "ko.lproj"
PLIST = APP / "Resources" / "Freefall-Info.plist"
BUNDLE = APP / "scripts" / "bundle.sh"

ENTRY = re.compile(r'^"((?:[^"\\]|\\.)*)"\s*=\s*"((?:[^"\\]|\\.)*)"\s*;$')
L10N = re.compile(r"L10n\.(?:string|format)\(")
CONVERSION = re.compile(r"%(?:\d+\$)?[-+ #0]*[0-9.]*(?:hh|h|ll|l|q|L|z|j|t)?[@dDiuUxXoOfeEgGcCsSpaA]")
ESCAPES = {"n": "\n", "t": "\t", '"': '"', "\\": "\\", "'": "'"}


def unescape(literal: str) -> str:
    out = []
    i = 0
    while i < len(literal):
        char = literal[i]
        if char != "\\":
            out.append(char)
            i += 1
            continue
        nxt = literal[i + 1]
        if nxt == "u" and literal[i + 2] == "{":
            end = literal.index("}", i)
            out.append(chr(int(literal[i + 3 : end], 16)))
            i = end + 1
        else:
            out.append(ESCAPES.get(nxt, nxt))
            i += 2
    return "".join(out)


def swift_literal(text: str, start: int) -> tuple[str, int] | None:
    """The Swift string literal that starts at `start`, unescaped, and where it ends."""
    if start >= len(text) or text[start] != '"':
        return None
    i = start + 1
    out = []
    while i < len(text):
        char = text[i]
        if char == "\\":
            out.append(text[i : i + 2])
            i += 2
            continue
        if char == '"':
            return unescape("".join(out)), i + 1
        if char == "\n":
            return None
        out.append(char)
        i += 1
    return None


def swift_sources() -> dict[str, str]:
    return {str(path): path.read_text(encoding="utf-8") for path in SOURCES.rglob("*.swift")}


def parse_strings(path: Path) -> dict[str, str]:
    """The key = value pairs, and a failure for every line that is not one."""
    table: dict[str, str] = {}
    for number, line in enumerate(path.read_text(encoding="utf-8").split("\n"), 1):
        text = line.strip()
        if not text or text.startswith("/*") or text.endswith("*/"):
            continue
        match = ENTRY.match(text)
        assert match, f"{path.name}:{number}: not a key = value; line: {text[:80]}"
        key, value = unescape(match.group(1)), unescape(match.group(2))
        assert key not in table, f"{path.name}:{number}: {key!r} is defined twice"
        table[key] = value
    return table


def conversions(line: str) -> list[str]:
    """Every printf conversion, its positional index dropped: only the kinds must match."""
    return sorted(re.sub(r"%\d+\$", "%", found.group(0)) for found in CONVERSION.finditer(line))


def requested_keys() -> dict[str, set[str]]:
    """Every key the Swift code passes to L10n, and where."""
    keys: dict[str, set[str]] = {}
    for path, text in swift_sources().items():
        for match in L10N.finditer(text):
            literal = swift_literal(text, match.end())
            if literal:
                keys.setdefault(literal[0], set()).add(Path(path).name)
    return keys


def literal_keys() -> set[str]:
    """Every string literal in the tree: SwiftUI looks its own literals up."""
    keys = set()
    for text in swift_sources().values():
        for match in re.finditer('"', text):
            literal = swift_literal(text, match.start())
            if literal:
                keys.add(literal[0])
    return keys


def test_korean_lines_are_well_formed() -> None:
    assert parse_strings(KO / "Localizable.strings"), "no Korean lines at all"
    assert parse_strings(KO / "InfoPlist.strings"), "no Korean permission prompts"


def test_every_placeholder_survives_translation() -> None:
    for key, value in parse_strings(KO / "Localizable.strings").items():
        assert conversions(key) == conversions(value), f"{key!r} -> {value!r}"


def test_every_line_the_code_asks_for_is_translated() -> None:
    table = parse_strings(KO / "Localizable.strings")
    missing = {key: where for key, where in requested_keys().items() if key not in table}
    assert not missing, f"no Korean line for {missing}"


def test_every_translation_belongs_to_a_line_in_the_app() -> None:
    """A key the interface never shows is a leftover from a rename."""
    literals = literal_keys()
    orphans = [key for key in parse_strings(KO / "Localizable.strings") if key not in literals]
    assert not orphans, f"nothing in app/Sources uses {orphans}"


def test_permission_prompts_cover_the_plist() -> None:
    plist = PLIST.read_text(encoding="utf-8")
    usage = set(re.findall(r"<key>(NS\w*UsageDescription)</key>", plist))
    assert usage == set(parse_strings(KO / "InfoPlist.strings")), "a usage prompt is not translated"


def test_the_app_declares_english_and_korean() -> None:
    plist = PLIST.read_text(encoding="utf-8")
    declared = re.search(r"<key>CFBundleLocalizations</key>\s*<array>(.*?)</array>", plist, re.S)
    assert declared, "CFBundleLocalizations is missing: macOS would never pick Korean"
    languages = set(re.findall(r"<string>(\w+)</string>", declared.group(1)))
    assert languages == {"en", "ko"}, languages
    assert "<key>CFBundleDevelopmentRegion</key>\n\t<string>en</string>" in plist, "English must stay the fallback"


def test_the_app_bundle_carries_the_language_folders() -> None:
    script = BUNDLE.read_text(encoding="utf-8")
    assert "Resources/*.lproj" in script, "bundle.sh does not copy the .lproj folders into Freefall.app"
