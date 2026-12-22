"""Compare the app's localizable strings with each Resources/<lang>.lproj/Localizable.strings.

Called by scripts/l10n.sh with the folder of .stringsdata files the Swift
compiler wrote (-emit-localized-strings). Exits 1 when a key the code uses has
no translation, or a translation's placeholders differ from its key's.
"""

import glob
import json
import os
import re
import subprocess
import sys

SPEC = re.compile(r"%(?:(\d+)\$)?[-+ 0#']*\d*(?:\.\d+)?(hh|h|ll|l|q|z|t|j)?([@dDiuUxXoOfFeEgGcCsSpaA%])")


def code_keys(folder: str) -> set[str]:
    keys: set[str] = set()
    for path in glob.glob(os.path.join(folder, "*.stringsdata")):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        for entry in data.get("tables", {}).get("Localizable", []):
            keys.add(entry["key"])
    return keys


def has_words(key: str) -> bool:
    """Keys such as %lld, + or an empty key need no translation; "%@." may have one."""
    return re.search(r"[^\W\d_]", SPEC.sub("", key)) is not None


def read_strings(path: str) -> dict[str, str]:
    out = subprocess.run(["plutil", "-convert", "json", "-o", "-", path], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def placeholders(text: str) -> list[str]:
    """The argument types in order; %1$@ style positions are honoured."""
    seq: list[str] = []
    placed: dict[int, str] = {}
    for m in SPEC.finditer(text):
        if m.group(3) == "%":
            continue
        kind = (m.group(2) or "") + m.group(3)
        if m.group(1):
            placed[int(m.group(1))] = kind
        else:
            seq.append(kind)
    if placed:
        return [placed[i] for i in sorted(placed)] + seq
    return seq


def main() -> int:
    folder = sys.argv[1]
    keys = code_keys(folder)
    if "--keys" in sys.argv[2:]:
        for k in sorted(keys):
            print(json.dumps(k, ensure_ascii=False))
        return 0
    app = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    failed = False
    for path in sorted(glob.glob(os.path.join(app, "Resources", "*.lproj", "Localizable.strings"))):
        lang = os.path.basename(os.path.dirname(path)).removesuffix(".lproj")
        table = read_strings(path)
        missing = sorted(k for k in keys if k not in table and has_words(k))
        unused = sorted(k for k in table if k not in keys)
        wrong = sorted(k for k in keys & table.keys() if placeholders(k) != placeholders(table[k]))
        need = sum(1 for k in keys if has_words(k))
        print(f"{lang}: {need - len(missing)} of {need} keys translated, {len(unused)} unused")
        for k in missing:
            print(f"  missing: {json.dumps(k, ensure_ascii=False)}")
        for k in wrong:
            print(f"  placeholders differ: {json.dumps(k, ensure_ascii=False)}")
        for k in unused:
            print(f"  unused: {json.dumps(k, ensure_ascii=False)}")
        failed = failed or bool(missing or wrong)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
