#!/usr/bin/env python3
"""Small checks of the CI gate (make ci) that no off-the-shelf tool does. Stdlib only.

    python3 scripts/ci/gate.py pins [--out FILE]   every Python dependency is pinned exactly;
                                                   writes them (markers dropped) for pip-audit
    python3 scripts/ci/gate.py leaks               no machine paths or personal emails in tracked text files
    python3 scripts/ci/gate.py conflicts           no merge conflict markers in any tracked text file
    python3 scripts/ci/gate.py workflows           workflow policy: no pull_request_target, actions
                                                   pinned by commit, read-only token by default,
                                                   a timeout on every job, no continue-on-error;
                                                   and every part of `make ci` runs in a job

Exit code 0 when the check passes, 1 with one line per problem otherwise.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent


# ---------------------------------------------------------------- pins
PIN = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(\[[^\]]*\])?==([A-Za-z0-9.+!-]+)$")


def pins(out: Path | None) -> list[str]:
    """Every requirement in pyproject.toml (runtime, build and every extra) must be `name==version`."""
    data = tomllib.loads((ROOT / "pyproject.toml").read_text())
    reqs = list(data["project"].get("dependencies", []))
    for extra in data["project"].get("optional-dependencies", {}).values():
        reqs += extra
    reqs += data.get("build-system", {}).get("requires", [])
    problems, lines = [], []
    for req in reqs:
        spec = req.split(";", 1)[0].strip()
        m = PIN.match(spec.replace(" ", ""))
        if not m:
            problems.append(f"pyproject.toml: not pinned to an exact version: {req}")
            continue
        line = f"{m.group(1)}=={m.group(3)}"
        if line not in lines:
            lines.append(line)
    if out and not problems:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("".join(line + "\n" for line in sorted(lines, key=str.lower)))
    return problems


# ---------------------------------------------------------------- leaks
# A home folder of a real machine, and an email that is not a placeholder or
# a GitHub noreply address. The same rules the public tree is exported under.
MACHINE_PATH = re.compile(
    r"/Users/(?!Shared\b)[A-Za-z0-9._-]+|/home/[a-z][a-z0-9._-]+|[A-Z]:\\{1,2}Users\\{1,2}(?!runneradmin\b)\w+"
)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[A-Za-z][\w.-]*")
EMAIL_OK = re.compile(r"@(example\.(com|org|net)|users\.noreply\.github\.com)$")
SKIP_DIRS = ("docs/",)  # the website: generated from a template the export already scanned


def tracked_text_files(skip: tuple[str, ...] = SKIP_DIRS) -> list[Path]:
    res = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, check=True, capture_output=True)
    files = []
    for rel in res.stdout.decode().split("\0"):
        if not rel or (skip and rel.startswith(skip)):
            continue
        p = ROOT / rel
        if p.is_file() and not p.is_symlink():
            files.append(p)
    return files


def leaks() -> list[str]:
    problems = []
    for p in tracked_text_files():
        try:
            text = p.read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            continue  # binary
        rel = p.relative_to(ROOT)
        for i, line in enumerate(text.splitlines(), start=1):
            if MACHINE_PATH.search(line):
                problems.append(f"{rel}:{i}: machine path: {line.strip()[:160]}")
            for m in EMAIL.finditer(line):
                if not EMAIL_OK.search(m.group(0)):
                    problems.append(f"{rel}:{i}: email: {line.strip()[:160]}")
    return problems


# ---------------------------------------------------------------- conflicts
# The lines git writes around a conflict: `<<<<<<< ours`, `||||||| base`
# (diff3) and `>>>>>>> theirs`, at the start of a line. A bare `=======` is
# not flagged on its own: Markdown and reStructuredText underline headings
# with it, and it never appears without the other two.
CONFLICT_MARKER = re.compile(r"^(<{7}|\|{7}|>{7})(?: |$)")


def conflict_problems(text: str, rel: str) -> list[str]:
    return [
        f"{rel}:{i}: merge conflict marker: {line.strip()[:80]}"
        for i, line in enumerate(text.splitlines(), start=1)
        if CONFLICT_MARKER.match(line)
    ]


def conflicts() -> list[str]:
    """Every tracked text file, the website under docs/ included."""
    problems = []
    for p in tracked_text_files(skip=()):
        try:
            text = p.read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            continue  # binary
        problems += conflict_problems(text, str(p.relative_to(ROOT)))
    return problems


# ---------------------------------------------------------------- workflows
USES = re.compile(r"^\s*(?:-\s+)?uses:\s*['\"]?([^'\"\s#]+)")
PINNED = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")
TOP_KEY = re.compile(r"^([A-Za-z_][\w-]*):")
JOB_KEY = re.compile(r"^  ([A-Za-z_][\w-]*)\s*:(?:\s*(?:#.*)?)$")
READ_ONLY = re.compile(r"^permissions:\s*(\{\s*\}|read-all)?\s*$")


def workflow_problems(path: Path) -> list[str]:
    rel = path.relative_to(ROOT)
    lines = path.read_text().splitlines()
    problems = []
    top_perms: list[str] | None = None
    jobs: dict[str, list[str]] = {}
    section, job = None, None
    for i, line in enumerate(lines, start=1):
        if line.strip().startswith("#") or not line.strip():
            continue
        if "pull_request_target" in line:
            problems.append(f"{rel}:{i}: pull_request_target is not allowed")
        if re.match(r"^\s*continue-on-error:", line):
            problems.append(f"{rel}:{i}: continue-on-error is not allowed (skip the one test instead)")
        m = USES.match(line)
        if m and not m.group(1).startswith("./") and not PINNED.match(m.group(1)):
            problems.append(f"{rel}:{i}: action not pinned by full commit SHA: {m.group(1)}")
        top = TOP_KEY.match(line)
        if top:
            section, job = top.group(1), None
            if section == "permissions":
                top_perms = [line]
            continue
        if section == "permissions" and top_perms is not None:
            top_perms.append(line)
        if section == "jobs":
            jm = JOB_KEY.match(line)
            if jm:
                job = jm.group(1)
                jobs[job] = []
            elif job:
                jobs[job].append(line)
    if top_perms is None:
        problems.append(f"{rel}: no top-level permissions (want contents: read or {{}})")
    else:
        head = top_perms[0]
        body = [l.strip() for l in top_perms[1:]]
        if not (READ_ONLY.match(head) and (body == [] or all(re.fullmatch(r"[\w-]+:\s*(read|none)", b) for b in body))):
            problems.append(f"{rel}: top-level permissions must be read-only: {' '.join([head.strip(), *body])}")
    for name, body in jobs.items():
        if not any(re.match(r"^    timeout-minutes:\s*\d+", l) for l in body):
            problems.append(f"{rel}: job {name} has no timeout-minutes")
    return problems


# ---------------------------------------------------------------- gate coverage
# A part of `make ci` that no workflow job runs is a check nobody runs on a pull
# request: it passes CI green and only ever runs on the contributor's machine.
# The Makefile's prerequisites say what each target stands for (ci-lint runs
# ci-style and ci-types); the workflows say what runs there.
MAKE_TARGET = re.compile(r"^([A-Za-z0-9_][A-Za-z0-9_.-]*)\s*:(?!=)")
# A make call is a command, not a word: `echo "make ci-lint"` prints the name and
# runs nothing, so only a command start or a shell separator introduces one.
MAKE_CALL = re.compile(r"(?:^|&&|\|\||;|\|)\s*(?:\$\(MAKE\)|\bmake\b)([^\n]*)")
MAKE_WORD = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")
RUN_STEP = re.compile(r"^(\s*)(?:-\s+)?run:\s*(.*)$")


def make_prerequisites(path: Path) -> dict[str, set[str]]:
    """Each target's prerequisites, from a Makefile. Recipes and variables are not targets."""
    text = path.read_text().replace("\\\n", " ")  # a wrapped prerequisite line is one line
    prereqs: dict[str, set[str]] = {}
    for line in text.splitlines():
        if not line.strip() or line.startswith("\t") or line.lstrip().startswith("#"):
            continue
        m = MAKE_TARGET.match(line)
        if not m:
            continue
        words = line.split("#", 1)[0].split()[1:]
        prereqs.setdefault(m.group(1), set()).update(w for w in words if MAKE_WORD.match(w))
    return prereqs


def _run_commands(text: str) -> list[str]:
    """The shell a workflow's `run:` steps execute, block scalars included."""
    commands: list[str] = []
    block_indent: int | None = None
    for line in text.splitlines():
        stripped = line.strip()
        indent = len(line) - len(line.lstrip(" "))
        if block_indent is not None:
            if stripped and indent > block_indent:
                if not stripped.startswith("#"):  # a shell comment runs nothing
                    commands.append(stripped.split(" #", 1)[0])
                continue
            block_indent = None
        m = RUN_STEP.match(line)
        if not m:
            continue
        command = m.group(2).strip()
        if command in ("|", ">", "|-", ">-", "|+", ">+"):
            block_indent = len(m.group(1))
        elif command and not command.startswith("#"):
            commands.append(command.split(" #", 1)[0])
    return commands


def workflow_triggers(text: str) -> set[str]:
    """The events a workflow runs on, from its `on:` block."""
    triggers: set[str] = set()
    in_on = False
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if re.match(r"^on:", line):
            rest = line.split(":", 1)[1].split("#", 1)[0].strip()
            triggers.update(w.strip("'\"[] ") for w in rest.split(",") if w.strip("'\"[] "))
            in_on = True
            continue
        if in_on:
            if not line.startswith((" ", "\t")):  # the next top-level key ends the block
                in_on = False
                continue
            m = re.match(r"^\s+([\w-]+):", line)
            if m:
                triggers.add(m.group(1))
    return triggers


def workflow_make_targets(root: Path | None = None) -> set[str]:
    """Every make target a pull-request workflow runs.

    A comment that says `make ci` runs nothing, and neither does a workflow that
    only runs on a schedule: the question is what a pull request is checked by."""
    root = ROOT if root is None else root
    runs: set[str] = set()
    for path in sorted((root / ".github" / "workflows").glob("*.y*ml")):
        text = path.read_text()
        if "pull_request" not in workflow_triggers(text):
            continue
        for command in _run_commands(text):
            for call in MAKE_CALL.findall(command):
                for word in call.split():
                    if word.startswith("-") or "=" in word or "$" in word:
                        continue  # a flag, a variable assignment or $(abspath ...)
                    if MAKE_WORD.match(word):
                        runs.add(word)
    return runs


def uncovered_gate_targets(root: Path | None = None) -> list[str]:
    """Parts of `make ci` that no workflow job runs, directly or through a target it runs."""
    root = ROOT if root is None else root
    makefile = root / "Makefile"
    if not makefile.is_file():
        return ["Makefile: missing, so nothing checks that make ci runs in CI"]
    prereqs = make_prerequisites(makefile)
    gate = sorted(prereqs.get("ci", ()))
    if not gate:
        return ["Makefile: the ci target has no prerequisites to check"]
    covered: set[str] = set()

    def cover(name: str) -> None:
        for dep in prereqs.get(name, ()):
            if dep not in covered:
                covered.add(dep)
                cover(dep)

    for name in workflow_make_targets(root):
        if name in prereqs:
            covered.add(name)
            cover(name)

    problems: list[str] = []

    def walk(name: str, seen: tuple[str, ...] = ()) -> None:
        if name in covered or name in seen:
            return
        parts = sorted(d for d in prereqs.get(name, ()) if d.startswith("ci") and d not in seen)
        if parts:  # an umbrella target stands for the parts it runs
            for part in parts:
                walk(part, (*seen, name))
            return
        problems.append(f"Makefile: {name} is part of make ci but no workflow job runs it")

    for part in gate:
        walk(part)
    return problems


def workflows() -> list[str]:
    files = sorted((ROOT / ".github" / "workflows").glob("*.y*ml"))
    if not files:
        return ["no workflows found in .github/workflows"]
    problems = []
    for f in files:
        problems += workflow_problems(f)
    problems += uncovered_gate_targets()
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pins")
    p.add_argument("--out", type=Path)
    sub.add_parser("leaks")
    sub.add_parser("conflicts")
    sub.add_parser("workflows")
    args = ap.parse_args(argv)
    if args.cmd == "pins":
        problems = pins(args.out)
    elif args.cmd == "leaks":
        problems = leaks()
    elif args.cmd == "conflicts":
        problems = conflicts()
    else:
        problems = workflows()
    for line in problems:
        print(line)
    print(f"{args.cmd}: " + ("ok" if not problems else f"{len(problems)} problem(s)"))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
