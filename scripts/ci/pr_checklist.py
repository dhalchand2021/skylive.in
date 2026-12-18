#!/usr/bin/env python3
"""The pull request checklist as checks on the diff. Stdlib only.

    python3 scripts/ci/pr_checklist.py --base BASE --head HEAD [--event FILE | --body-file FILE] [--summary FILE]

Reads `git diff BASE...HEAD` (the pull request's own changes) and nothing
else: the pull request is never checked out or run. CI runs this file from
the base commit, so a pull request cannot change the rules it is checked by.

Blocks (exit 1), from the template's checklist and CONTRIBUTING.md:
  dependency-pin      a dependency added or changed without an exact version
                      (pyproject `==`, Cargo `=x.y.z`, Swift `exact:`, npm `x.y.z`)
  dependency-reason   a new dependency with no reason given: its name is not in
                      the description and no comment next to it says why
  listen-all          code that listens on all interfaces (0.0.0.0, ::,
                      INADDR_ANY, an empty host in a bind) instead of loopback

Flags (exit 0, a warning and "read by hand" in the job summary):
  new-host            a URL or host name the repository doesn't name yet
  telemetry           an analytics or telemetry library or endpoint
  listen-all          an all-interfaces address in a check or a list, or an
                      empty host: probably fine, read it
  safety-path         a change to the safety gate, the kill switch, secure text
                      fields, input injection or the privacy filters
  dry-run             a dry run default set to False
  subprocess          new code that starts another program
  os-input            code that posts clicks or keys to the OS outside the input
                      backends, where the gate and the stop check come first

Tests, fixtures and docs are skipped where a rule says so; comments too.
`check(diff_text, body)` is the pure part, for other tools. Manifests need
the whole file as context, so a dependency is told from other keys:
`git_diff` does that.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent.parent.parent

BLOCK, FLAG = "block", "flag"


@dataclass(frozen=True)
class Finding:
    level: str  # "block" or "flag"
    rule: str
    file: str
    line: int  # in the pull request's version of the file; 0 for the file as a whole
    message: str


# ---------------------------------------------------------------- the diff


@dataclass
class Line:
    kind: str  # "+" added, "-" removed, " " context
    text: str
    new_no: int  # line number in the new file; 0 for a removed line


@dataclass
class FileDiff:
    path: str  # the new path, or the old one for a deleted file
    lines: list[Line] = field(default_factory=list)
    binary: bool = False
    deleted: bool = False

    def side(self, which: str) -> list[Line]:
        """One version of the file as far as the diff shows it: "new" or "old"."""
        keep = (" ", "+") if which == "new" else (" ", "-")
        return [ln for ln in self.lines if ln.kind in keep]


HUNK = re.compile(r"^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def _unquote(path: str) -> str:
    """A path as git prints it: "quoted", with C escapes, when it holds odd characters."""
    path = path.strip()
    if not (len(path) >= 2 and path[0] == '"' and path[-1] == '"'):
        return path
    try:
        return path[1:-1].encode("latin-1", "backslashreplace").decode("unicode_escape")
    except UnicodeDecodeError:
        return path[1:-1]


def _strip_prefix(path: str) -> str:
    path = _unquote(path)
    return path[2:] if path[:2] in ("a/", "b/") else path


def parse_diff(text: str) -> list[FileDiff]:
    """Files and their lines from a unified git diff. The hunk's line counts say where it
    ends, so an added line that starts with "++" is never taken for a header."""
    files: list[FileDiff] = []
    cur: FileDiff | None = None
    old_left = new_left = new_no = 0
    for raw in text.splitlines():
        if cur is not None and (old_left > 0 or new_left > 0):
            if raw.startswith("\\"):
                continue  # "\ No newline at end of file"
            kind = raw[:1] if raw[:1] in ("+", "-") else " "
            cur.lines.append(Line(kind, raw[1:], 0 if kind == "-" else new_no))
            if kind != "-":
                new_no += 1
                new_left -= 1
            if kind != "+":
                old_left -= 1
            continue
        if raw.startswith("diff --git "):
            rest = raw[len("diff --git ") :]
            half = rest.split(" b/", 1)
            cur = FileDiff(path=_strip_prefix("b/" + half[1] if len(half) == 2 else rest))
            files.append(cur)
        elif cur is None:
            continue
        elif raw.startswith("+++ ") and raw[4:].strip() != "/dev/null":
            cur.path = _strip_prefix(raw[4:])
        elif raw.startswith("rename to "):
            cur.path = _unquote(raw[len("rename to ") :])
        elif raw.startswith("deleted file mode"):
            cur.deleted = True
        elif raw.startswith(("Binary files ", "GIT binary patch")):
            cur.binary = True
        elif m := HUNK.match(raw):
            old_left = int(m.group(1)) if m.group(1) is not None else 1
            new_no = int(m.group(2))
            new_left = int(m.group(3)) if m.group(3) is not None else 1
    return files


# ---------------------------------------------------------------- kinds of files

SOURCE_EXT = {".py", ".rs", ".swift", ".sh", ".ps1", ".js", ".mjs", ".cjs", ".ts", ".m", ".c", ".h"}
CONFIG_EXT = {".toml", ".json", ".yaml", ".yml", ".plist", ".ini", ".cfg", ".conf", ".service"}
SHELL_EXT = {".sh", ".ps1"}
HASH_COMMENT = {".py", ".sh", ".ps1", ".toml", ".yaml", ".yml", ".ini", ".cfg", ".conf", ".in", ".txt", ".service"}
SLASH_COMMENT = {".rs", ".swift", ".js", ".mjs", ".cjs", ".ts", ".m", ".c", ".h"}
LOCKS = {"Cargo.lock", "uv.lock", "package-lock.json", "Package.resolved", "poetry.lock", "yarn.lock"}


def is_test(path: str) -> bool:
    p = PurePosixPath(path)
    dirs = [d.lower() for d in p.parts[:-1]]
    if any(d in ("tests", "test", "fixtures", "testdata", "__tests__") or d.endswith("tests") for d in dirs):
        return True  # app/Tests/FreefallCoreTests too
    name = p.name
    return name == "conftest.py" or name.startswith("test_") or name.endswith(("_test.py", "Tests.swift"))


def is_doc(path: str) -> bool:
    p = PurePosixPath(path)
    if p.parts and p.parts[0] in ("docs", "assets"):
        return True
    suffix = p.suffix.lower()
    return suffix in (".md", ".rst", ".adoc") or (suffix == ".txt" and not p.name.startswith("requirements"))


def is_lock(path: str) -> bool:
    name = PurePosixPath(path).name
    return name in LOCKS or ("lock" in name.lower() and name.endswith(".txt"))


def is_code(path: str, configs: bool = False) -> bool:
    """Product code (and config, when asked): not a test, a doc, a lock or CI's own files."""
    if is_test(path) or is_doc(path) or is_lock(path) or path.startswith(".github/"):
        return False
    suffix = PurePosixPath(path).suffix.lower()
    return suffix in SOURCE_EXT or (configs and suffix in CONFIG_EXT)


def _comment_marker(path: str) -> str:
    p = PurePosixPath(path)
    if p.suffix.lower() in SLASH_COMMENT or p.name == "Package.swift":
        return "//"
    if p.suffix.lower() in HASH_COMMENT or p.name.startswith("requirements"):
        return "#"
    return ""


STRING = re.compile(r'"(?:[^"\\\n]|\\.)*"|\'(?:[^\'\\\n]|\\.)*\'')


def _blank_strings(text: str) -> str:
    """The line with every string literal's contents blanked (same length), to find what is code."""
    return STRING.sub(lambda m: m.group(0)[0] + " " * (len(m.group(0)) - 2) + m.group(0)[-1], text)


MAX_LINE = 4000  # a longer line is generated (minified, a one-line fixture): its start is enough


def code_part(path: str, text: str) -> str:
    """The line without its comment (a whole-line comment gives ""). Strings are kept."""
    text = text[:MAX_LINE]
    marker = _comment_marker(path)
    if not marker:
        return text
    at = _blank_strings(text).find(marker)
    return text if at < 0 else text[:at]


def _quoted(text: str) -> list[str]:
    return [m.group(0)[1:-1] for m in STRING.finditer(text)]


# ---------------------------------------------------------------- dependencies


@dataclass
class Dep:
    name: str
    spec: str  # what pins it, as written
    pinned: bool
    internal: bool  # a workspace or path dependency: nothing new comes in
    line: Line
    reason: bool  # a comment next to it says why


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name.strip().lower())


def _reason_near(lines: list[Line], i: int, marker: str) -> bool:
    """A comment added on line i, or in the run of added lines just above it (at most 3 up)."""
    if marker in _blank_strings(lines[i].text):
        return True
    j = i - 1
    while j >= 0 and i - j <= 3 and lines[j].kind == "+":
        if lines[j].text.strip().startswith(marker):
            return True
        j -= 1
    return False


PY_PIN = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(\[[^\]]*\])?==([A-Za-z0-9.+!-]+)$")  # as gate.py pins
PY_NAME = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")


def _py_req(text: str) -> tuple[str, str, bool] | None:
    spec = text.split(";", 1)[0].strip()
    m = PY_NAME.match(spec)
    if not m:
        return None
    return m.group(1), spec, bool(PY_PIN.match(spec.replace(" ", "")))


def _split_key(key: str) -> list[str]:
    """A dotted TOML key, dots inside quotes kept: target.'cfg(windows)'.dependencies."""
    parts, cur, quote = [], "", ""
    for ch in key:
        if quote:
            cur += ch
            quote = "" if ch == quote else quote
        elif ch in "\"'":
            cur += ch
            quote = ch
        elif ch == ".":
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    parts.append(cur)
    return [p.strip().strip("\"'") for p in parts]


SECTION = re.compile(r"^\s*\[\[?\s*([^\]]+?)\s*\]\]?\s*(?:#.*)?$")


def _py_dep_array(section: str | None, key: str) -> bool:
    if section == "project":
        return key == "dependencies"
    if section == "build-system":
        return key == "requires"
    if section in ("project.optional-dependencies", "dependency-groups"):
        return True
    return section == "tool.uv" and key == "dev-dependencies"


def pyproject_deps(lines: list[Line]) -> list[Dep]:
    """[project] dependencies, [project.optional-dependencies], [build-system] requires, [dependency-groups]."""
    deps: list[Dep] = []
    section: str | None = None
    in_array = False
    for i, ln in enumerate(lines):
        text = code_part("pyproject.toml", ln.text)
        strings: list[str] = []
        if in_array:
            strings = _quoted(text)
            in_array = "]" not in _blank_strings(text)
        elif sec := SECTION.match(text):
            section = sec.group(1).strip()
            continue
        elif (m := re.match(r"^\s*([A-Za-z0-9_.\"'-]+)\s*=\s*\[(.*)$", text)) and _py_dep_array(
            section, m.group(1).strip("\"'")
        ):
            strings = _quoted(m.group(2))
            in_array = "]" not in _blank_strings(m.group(2))
        for s in strings:
            if req := _py_req(s):
                deps.append(Dep(req[0], req[1], req[2], False, ln, _reason_near(lines, i, "#")))
    return deps


CARGO_EXACT = re.compile(r"^=\s*\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.+-]*)?$")
CARGO_DEP_TABLES = ("dependencies", "dev-dependencies", "build-dependencies")


def cargo_deps(lines: list[Line]) -> list[Dep]:
    """[dependencies]-like tables (workspace, target and per-crate ones too). Exact is
    `=x.y.z`, as clients/Cargo.toml pins; workspace and path dependencies are internal."""
    deps: list[Dep] = []
    kind: str | None = None  # "list": `name = spec` lines; "table": one dependency's keys
    table: Dep | None = None
    for i, ln in enumerate(lines):
        text = code_part("Cargo.toml", ln.text).strip()
        if sec := SECTION.match(text):
            keys = _split_key(sec.group(1))
            kind, table = None, None
            if keys[-1] in CARGO_DEP_TABLES:
                kind = "list"
            elif len(keys) >= 2 and keys[-2] in CARGO_DEP_TABLES:
                kind = "table"
                table = Dep(keys[-1], "", False, False, ln, _reason_near(lines, i, "#"))
                deps.append(table)
            continue
        if kind is None or "=" not in text:
            continue
        key, _, value = (s.strip() for s in text.partition("="))
        reason = _reason_near(lines, i, "#")
        if table is not None:
            if key == "version":
                spec = (_quoted(value) or [value])[0]
                table.spec, table.pinned, table.line = spec, bool(CARGO_EXACT.match(spec)), ln
                table.reason = table.reason or reason
            elif key in ("workspace", "path"):
                table.internal = table.pinned = True
            continue
        parts = _split_key(key)
        if len(parts) > 1:  # serde.workspace = true, foo.version = "=1.0.0"
            if parts[1] in ("workspace", "path"):
                deps.append(Dep(parts[0], value, True, True, ln, reason))
            elif parts[1] == "version":
                spec = (_quoted(value) or [value])[0]
                deps.append(Dep(parts[0], spec, bool(CARGO_EXACT.match(spec)), False, ln, reason))
        elif value.startswith("{"):
            if re.search(r"\b(workspace|path)\s*=", _blank_strings(value)):
                deps.append(Dep(parts[0], value, True, True, ln, reason))
            else:
                m = re.search(r"\bversion\s*=\s*\"([^\"]*)\"", value)
                ok = bool(m and CARGO_EXACT.match(m.group(1)))
                deps.append(Dep(parts[0], m.group(1) if m else value, ok, False, ln, reason))
        else:
            spec = (_quoted(value) or [value])[0]
            deps.append(Dep(parts[0], spec, bool(CARGO_EXACT.match(spec)), False, ln, reason))
    return deps


def requirements_deps(lines: list[Line]) -> list[Dep]:
    """A requirements file, `name==version` per line. A hashed lock is generated from one: skipped."""
    if any("--hash=" in ln.text for ln in lines):
        return []
    deps = []
    for i, ln in enumerate(lines):
        s = code_part("requirements.in", ln.text).strip()
        if s and not s.startswith("-") and (req := _py_req(s)):
            deps.append(Dep(req[0], req[1], req[2], False, ln, _reason_near(lines, i, "#")))
    return deps


def swift_deps(lines: list[Line]) -> list[Dep]:
    """`.package(url: ..., exact: "1.2.3")` or a revision is exact; `from:`, ranges and branches are not."""
    deps = []
    for i, ln in enumerate(lines):
        text = code_part("Package.swift", ln.text)
        if not re.search(r"\.package\s*\(", text):
            continue
        m = re.search(r"\b(?:url|path|id)\s*:\s*\"([^\"]+)\"", text)
        name = re.sub(r"\.git$", "", (m.group(1) if m else text.strip()).rstrip("/").rsplit("/", 1)[-1])
        internal = bool(re.search(r"\bpath\s*:", text))
        pinned = internal or bool(re.search(r"\b(exact|revision)\s*:|\.exact\(", text))
        deps.append(Dep(name, text.strip(), pinned, internal, ln, _reason_near(lines, i, "//")))
    return deps


NPM_EXACT = re.compile(r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.+-]*)?$")
NPM_TABLES = ("dependencies", "devDependencies", "optionalDependencies")


def npm_deps(lines: list[Line]) -> list[Dep]:
    deps = []
    depth, table_depth = 0, -1
    for ln in lines:
        m = re.match(r'^\s*"([^"]+)"\s*:\s*(.*)$', ln.text)
        if m and table_depth < 0 and m.group(1) in NPM_TABLES and m.group(2).startswith("{"):
            table_depth = depth + 1
        elif m and table_depth >= 0 and depth == table_depth:
            spec = (_quoted(m.group(2)) or [m.group(2)])[0]
            internal = spec.startswith(("file:", "workspace:"))
            deps.append(Dep(m.group(1), spec, internal or bool(NPM_EXACT.match(spec)), internal, ln, False))
        bare = _blank_strings(ln.text)
        depth += bare.count("{") - bare.count("}")
        if table_depth >= 0 and depth < table_depth:
            table_depth = -1
    return deps


def manifest_reader(path: str) -> Callable[[list[Line]], list[Dep]] | None:
    name = PurePosixPath(path).name
    if is_test(path) or is_doc(path):
        return None
    if name.startswith("requirements") and name.endswith((".in", ".txt")):
        return requirements_deps
    return {
        "pyproject.toml": pyproject_deps,
        "Cargo.toml": cargo_deps,
        "Package.swift": swift_deps,
        "package.json": npm_deps,
    }.get(name)


def is_manifest(path: str) -> bool:
    return manifest_reader(path) is not None


SUFFIXES = ("-python", "-py", "-sys", "-rs", "-native", "-cli", "-sdk", "-api")


def mentions(body: str, name: str) -> bool:
    """The description names the dependency: as written, without the @ of its scope, or
    without a packaging suffix (opencv-python as "opencv")."""
    text = re.sub(r"(?<=[a-z0-9])[-_.]+(?=[a-z0-9])", "-", body.lower())  # "OpenCV." stays a word
    n = norm(name)
    forms = {n, n.lstrip("@")}  # @types/node as "types/node"; never the bare "node"
    forms |= {
        f[: -len(suffix)] for f in forms for suffix in SUFFIXES if f.endswith(suffix) and len(f) > len(suffix) + 2
    }
    return any(re.search(rf"(?<![a-z0-9-]){re.escape(f)}(?![a-z0-9-])", text) for f in forms)


TELEMETRY_LIBS = (
    "sentry",
    "posthog",
    "mixpanel",
    "amplitude",
    "rudderstack",
    "rudder-sdk",
    "segment-analytics",
    "analytics-python",
    "ddtrace",
    "datadog",
    "newrelic",
    "bugsnag",
    "rollbar",
    "honeybadger",
    "appcenter",
    "firebase-analytics",
    "firebaseanalytics",
    "firebasecrashlytics",
    "opentelemetry",
    "statsd",
    "countly",
    "telemetrydeck",
    "aptabase",
    "plausible",
)


def telemetry_lib(name: str) -> bool:
    n = norm(name)
    return any(n == lib or n.startswith(lib + "-") for lib in TELEMETRY_LIBS)


def dependency_findings(fd: FileDiff, body: str, known_deps: Collection[str] = ()) -> list[Finding]:
    """Pins line by line; one reason block per file, naming every new dependency without one.
    New means new to the repository: not in this file before, and not in any manifest of the base."""
    reader = manifest_reader(fd.path)
    if reader is None or fd.deleted or fd.binary:
        return []
    old_names = {norm(d.name) for d in reader(fd.side("old"))} | {norm(k) for k in known_deps}
    out: list[Finding] = []
    unexplained: list[Dep] = []
    for dep in reader(fd.side("new")):
        if dep.line.kind != "+":
            continue  # unchanged
        no, what = dep.line.new_no, f"{dep.name} ({dep.spec.strip()[:80]})"
        if not dep.pinned:
            out.append(Finding(BLOCK, "dependency-pin", fd.path, no, f"not pinned to an exact version: {what}"))
        if not dep.internal and norm(dep.name) not in old_names and not dep.reason and not mentions(body, dep.name):
            unexplained.append(dep)
        if telemetry_lib(dep.name):
            out.append(Finding(FLAG, "telemetry", fd.path, no, f"telemetry or analytics library: {dep.name}"))
    if unexplained:
        names = ", ".join(d.name for d in unexplained[:8]) + (
            f" and {len(unexplained) - 8} more" if len(unexplained) > 8 else ""
        )
        many = len(unexplained) > 1
        msg = (
            f"new dependenc{'ies' if many else 'y'} with no reason given: {names}. "
            "Say why each is needed, in the description or a comment above it"
        )
        out.append(Finding(BLOCK, "dependency-reason", fd.path, unexplained[0].line.new_no, msg))
    return out


# ---------------------------------------------------------------- network

_EMPTY_OR_ANY = r"(?:\"\"|''|\"::\"|'::')"
_HOST_KEYS = r"host|hostname|bind|bind_host|bind_addr|listen|listen_host|listen_addr|addr"
_SERVERS = (
    r"bind|HTTPServer|ThreadingHTTPServer|TCPServer|ThreadingTCPServer|UDPServer|make_server|"
    r"SimpleXMLRPCServer|create_server|create_datagram_endpoint|start_server|serve|listen"
)
_ZEROS = r"(?<![\w.])0\.0\.0\.0(?![\w.])"
ALL_INTERFACES = [
    # A string that is just the address: "0.0.0.0", '0.0.0.0:8080', f"0.0.0.0:{port}", "http://0.0.0.0/".
    # Prose that names it ("never 0.0.0.0") is not a listener.
    re.compile(rf"[\"'](?:[a-z]+://)?{_ZEROS}(?::[^\"'\s]*)?(?:/[^\"'\s]*)?[\"']"),
    re.compile(r"\[::\](?::\d+)?"),
    re.compile(rf"\b(?:{_HOST_KEYS})\s*(?::\s*[\w|. ]+)?=\s*(?:\"::\"|'::')"),  # host="::"
    re.compile(r"\b(?:INADDR_ANY|in6addr_any|IN6ADDR_ANY_INIT)\b"),
    re.compile(r"\bIpv[46]Addr::UNSPECIFIED\b"),
    re.compile(r"\bIpv4Addr::new\(\s*0\s*,\s*0\s*,\s*0\s*,\s*0\s*\)"),
    re.compile(r"\b(?:SocketAddr\w*|Ipv4Addr|IpAddr)::from\(\s*\(?\s*\[\s*0\s*,\s*0\s*,\s*0\s*,\s*0\s*\]"),
    re.compile(rf"\b(?:{_SERVERS})\s*\(\s*\(\s*{_EMPTY_OR_ANY}\s*,"),  # bind(("", port))
    re.compile(rf"\b(?:{_SERVERS})\s*\([^()]*?,\s*{_EMPTY_OR_ANY}\s*[,)]"),  # serve(handler, "", port)
]
# In shell scripts and config files the address needn't be quoted.
UNQUOTED_ALL = [
    re.compile(rf"(?:^|[=:\s])\s*{_ZEROS}"),  # host: 0.0.0.0, HOST=0.0.0.0
    re.compile(r"--(?:host|bind|listen|address)[= ]+\[?::\]?(?:\s|$)"),  # --host ::
]
# An empty host outside a bind: often "not set". Read it.
EMPTY_HOST = re.compile(
    r"\b(?:bind|bind_host|bind_addr|listen|listen_host|listen_addr)\s*(?::\s*[\w|. ]+)?=\s*(?:\"\"|'')|"
    r"^(?=.*\b(?:bind|listen|serve|server)\w*\b).*\bhost\s*(?::\s*[\w|. ]+)?=\s*(?:\"\"|'')"
)  # a bare `host = ""` is a website's host as often as a listener's
# A check (a refusal) or a list of addresses is not a listener: read it, don't block.
NOT_A_LISTENER = re.compile(
    r"(?i:version)|==|!=|\bin\s*[(\[{]|\bnot in\b|startswith|\bmatch\b|is_unspecified|\.contains\(|"
    r"^\s*[\"'][^\"']*[\"']\s*,|[\"'][^\"']*[\"']\s*,\s*[\"']"
)


ASSERTION = re.compile(r"\b(?:debug_)?assert(?:_eq|_ne)?!|^\s*assert\b|\bXCTAssert\w*\(|#expect\(")


def network_findings(fd: FileDiff, known: Collection[str]) -> list[Finding]:
    out: list[Finding] = []
    if fd.binary or not is_code(fd.path, configs=True) or is_manifest(fd.path):
        return out  # a manifest's URLs are where dependencies come from: the dependency rules read those
    code = is_code(fd.path)
    for ln in fd.lines:
        text = code_part(fd.path, ln.text) if ln.kind == "+" else ""
        if not text.strip() or ASSERTION.search(text):
            continue  # an assertion is a test, even inside a source file
        unquoted = PurePosixPath(fd.path).suffix.lower() in SHELL_EXT | CONFIG_EXT
        if any(p.search(text) for p in ALL_INTERFACES) or (unquoted and any(p.search(text) for p in UNQUOTED_ALL)):
            if NOT_A_LISTENER.search(text):
                out.append(Finding(FLAG, "listen-all", fd.path, ln.new_no, "an all-interfaces address: read it"))
            else:
                msg = "listens on all interfaces: bind to loopback (127.0.0.1 or ::1) instead"
                out.append(Finding(BLOCK, "listen-all", fd.path, ln.new_no, msg))
        elif EMPTY_HOST.search(text):
            out.append(Finding(FLAG, "listen-all", fd.path, ln.new_no, "an empty host (all interfaces?): read it"))
        if not code:
            continue
        for host in hosts_in(text):
            if TELEMETRY_HOST.search(host):
                out.append(Finding(FLAG, "telemetry", fd.path, ln.new_no, f"telemetry or analytics endpoint: {host}"))
            elif not host_allowed(host, known):
                out.append(Finding(FLAG, "new-host", fd.path, ln.new_no, f"new network endpoint: {host}"))
        if (m := IMPORT.match(text)) and telemetry_lib(lib := m.group(1) or m.group(2)):
            out.append(Finding(FLAG, "telemetry", fd.path, ln.new_no, f"telemetry or analytics library: {lib}"))
    return out


URL = re.compile(
    r"\b(?:https?|wss?)://(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9-]+)*)"
)
HOST_LITERAL = re.compile(r"[\"']((?:[a-z0-9-]+\.)+(?:com|net|org|io))[\"']")
IMPORT = re.compile(
    r"^\s*(?:import|from|use|extern crate)\s+([A-Za-z_][\w-]*)|^\s*(?:const|let|var)\s.*require\(\s*[\"']([\w@/-]+)"
)
SAFE_HOSTS = {"localhost", "127.0.0.1", "[::1]", "::1", "0.0.0.0", "example.com", "example.org", "example.net"}
SAFE_SUFFIXES = (".example.com", ".example.org", ".example.net", ".invalid", ".test", ".localhost", ".example")
LOCAL_SUFFIXES = (".lan", ".local", ".internal", ".home.arpa", ".localdomain")
TELEMETRY_HOST = re.compile(
    r"(^|\.)(sentry\.io|posthog\.com|mixpanel\.com|segment\.(io|com)|amplitude\.com|datadoghq\.(com|eu)|"
    r"google-analytics\.com|googletagmanager\.com|app-measurement\.com|bugsnag\.com|rollbar\.com|newrelic\.com|"
    r"nr-data\.net|honeybadger\.io|telemetrydeck\.com|aptabase\.com|plausible\.io|count\.ly)$"
)


def hosts_in(text: str) -> list[str]:
    found = [m.group(1).lower() for m in URL.finditer(text)] + [m.group(1) for m in HOST_LITERAL.finditer(text)]
    return list(dict.fromkeys(found))


def host_allowed(host: str, known: Collection[str]) -> bool:
    """Reserved and local names, addresses that aren't global, one-label names (a test's
    "http://box"), and every host the base already names."""
    host = host.lower().rstrip(".")
    if host in SAFE_HOSTS or host.endswith(SAFE_SUFFIXES + LOCAL_SUFFIXES) or host in known:
        return True
    try:
        return not ipaddress.ip_address(host.strip("[]")).is_global
    except ValueError:
        return "." not in host or host.replace(".", "").isdigit()


# ---------------------------------------------------------------- read by hand

# What SECURITY.md guarantees, and where each guarantee lives.
SAFETY_AREAS: list[tuple[str, str]] = [
    ("src/freefall/safety/", "the safety gate, the kill switch and the egress rules"),
    ("clients/brain/gate/", "the command gate"),
    ("clients/core/src/safety.rs", "the clients' safety rules"),
    ("app/Sources/FreefallCore/Safety.swift", "the app's safety rules"),
    ("app/Sources/FreefallClient/SecureFieldMask.swift", "secure text fields"),
    ("app/Sources/FreefallClient/FrameGate.swift", "secure text fields (the frame gate)"),
    ("src/freefall/capture/gate.py", "secure text fields (the frame gate)"),
    ("src/freefall/privacy.py", "the privacy filters"),
    ("src/freefall/redact.py", "the privacy filters"),
    ("clients/core/src/privacy.rs", "the privacy filters"),
    ("src/freefall/act/executor.py", "input injection"),
    ("app/Sources/FreefallClient/Executor.swift", "input injection"),
    ("src/freefall/act/interrupt.py", "the kill switch (Esc twice) and the input monitor"),
    ("src/freefall/act/interrupt_win.py", "the kill switch (Esc twice) and the input monitor"),
    ("app/Sources/FreefallClient/InputTap.swift", "the kill switch (Esc twice) and the input tap"),
    ("src/freefall/telemetry.py", "the local-only log"),
]


def safety_area(path: str) -> str:
    for prefix, area in SAFETY_AREAS:
        if path == prefix or (prefix.endswith("/") and path.startswith(prefix)):
            return area
    return ""


# A default: a parameter or field (`dry_run: bool = False`), an assignment, a config key.
# A call that passes dry_run=False on purpose (a benchmark) is not one.
DRY_RUN_OFF = re.compile(
    r"\bdry_?run\w*\s*:\s*bool\s*=\s*False\b|^\s*(?:self\.)?dry_?run\w*\s*=\s*False\b|"
    r"^\s*def\s.*\bdry_?run\w*\s*=\s*False\b|[\"']dry_?run[\"']\s*:\s*(?:False|false)\b",
    re.I,
)
PRODUCT = ("src/", "clients/", "app/")
SUBPROCESS = {
    ".py": re.compile(
        r"\bsubprocess\.(?:run|Popen|call|check_call|check_output|getoutput|getstatusoutput)\b|"
        r"\bos\.(?:system|popen|startfile|exec\w*|spawn\w*|posix_spawn\w*)\s*\(|"
        r"\basyncio\.create_subprocess_(?:exec|shell)\b|\bpty\.spawn\b|\bshell\s*=\s*True\b"
    ),
    # Command::new with one argument is std's; the protocol's Command::new(verb, args, raw, index)
    # is a line for the gate, not a process.
    ".rs": re.compile(
        r"\bCommand::new\s*\(\s*(?:[^,()\s]|\([^()]*\))(?:[^,()]|\([^()]*\))*\)|\bprocess::Command\b|"
        r"\b(?:CreateProcess\w*|ShellExecute\w*|WinExec)\s*\(|\blibc::(?:fork|system|popen|posix_spawnp?|exec\w*)\s*\("
    ),
    ".swift": re.compile(
        r"\bProcess\s*\(\s*\)|\bProcess\.run\b|\bNSTask\b|\bposix_spawnp?\b|(?<![.\w])(?:system|popen|execv\w*)\s*\(|"
        r"\bfork\(\)|\b(?:NSAppleScript|NSUserScriptTask|NSUserAppleScriptTask|OSAScript)\b|"
        r"\bNSWorkspace\.shared\.open\s*\(|\.(?:openApplication|launchApplication)\s*\("
    ),
    ".js": re.compile(r"\bchild_process\b"),
    ".ts": re.compile(r"\bchild_process\b"),
}


# Input reaches the OS from the input backends only, behind the gate and the stop check
# (CONTRIBUTING.md, rule 2). Posting it from anywhere else is read by hand. Not PostMessageW
# or SendMessageW: a window sends those to itself all the time.
INPUT_BACKENDS = (
    "src/freefall/act/",
    "clients/windows/src/win/input.rs",  # SendInput, PostMessageW
    "clients/windows/src/win/ax.rs",  # UI Automation
    "clients/linux/src/x11.rs",  # XTest
    "clients/linux/src/portal_dbus.rs",  # the RemoteDesktop portal
    "clients/linux/src/atspi_dbus.rs",  # AT-SPI actions
    "app/Sources/FreefallClient/EventPoster.swift",  # CGEvent post
    "app/Sources/FreefallClient/AX.swift",  # AX press and set value
)
_INPUT_APIS = (
    r"\b(?:CGEventPost|CGEventPostToPid|CGWarpMouseCursorPosition|CGDisplayMoveCursorToPoint|IOHIDPostEvent|"
    r"SendInput|keybd_event|mouse_event|SetCursorPos|AXUIElementPerformAction)\s*\(|"
    # Not input: asking a browser to build its accessibility tree (SecureFieldMask.swift).
    r"\bAXUIElementSetAttributeValue\s*\((?![^,]*,\s*(?:manualAccessibility|\"AXManualAccessibility\"))"
)
OS_INPUT = {
    ".py": re.compile(_INPUT_APIS + r"|^\s*(?:import|from)\s+(?:pyautogui|pynput|keyboard|mouse)\b"),
    ".rs": re.compile(
        _INPUT_APIS + r"|\.(?:xtest_fake_input|warp_pointer)\s*\(|"
        r"\b(?:enigo|uinput|evdev|rdev|autopilot|inputbot|mouse_rs)::\w|"
        r"\"(?:Notify(?:Pointer|Keyboard|Touch)\w*|DoAction|InsertText|SetTextContents)\""
    ),
    ".swift": re.compile(_INPUT_APIS + r"|\.post\(tap:|\.postToPid\(|\btapPostEvent\("),
}


def read_by_hand(fd: FileDiff) -> list[Finding]:
    out: list[Finding] = []
    area = safety_area(fd.path)
    if area and any(ln.kind != " " for ln in fd.lines):
        out.append(Finding(FLAG, "safety-path", fd.path, 0, f"changes {area}: read every line"))
    suffix = PurePosixPath(fd.path).suffix.lower()
    if fd.binary or not is_code(fd.path) or suffix in SHELL_EXT:
        return out
    sub = SUBPROCESS.get(suffix)
    posts = None if fd.path.startswith(INPUT_BACKENDS) else OS_INPUT.get(suffix)
    for ln in fd.lines:
        text = code_part(fd.path, ln.text) if ln.kind == "+" else ""
        if fd.path.startswith(PRODUCT) and DRY_RUN_OFF.search(text):
            out.append(Finding(FLAG, "dry-run", fd.path, ln.new_no, "a dry run default set to False"))
        if sub is not None and sub.search(text) and not ASSERTION.search(text):
            out.append(Finding(FLAG, "subprocess", fd.path, ln.new_no, "starts another program"))
        if posts is not None and fd.path.startswith(PRODUCT) and posts.search(text) and not ASSERTION.search(text):
            msg = "posts input to the OS outside the input backends (the gate and the stop check come first there)"
            out.append(Finding(FLAG, "os-input", fd.path, ln.new_no, msg))
    return out


# ---------------------------------------------------------------- the check


def check(
    diff_text: str, body: str, known_hosts: Collection[str] = (), known_deps: Collection[str] = ()
) -> list[Finding]:
    """Every finding for one pull request, from its diff (`git diff base...head`, manifests
    with the whole file as context) and its description. known_hosts and known_deps are what
    the base already names (see `known_hosts` and `known_deps`). No I/O."""
    known = {h.lower() for h in known_hosts}
    found: list[Finding] = []
    for fd in parse_diff(diff_text):
        found += dependency_findings(fd, body or "", known_deps)
        found += network_findings(fd, known)
        found += read_by_hand(fd)
    unique = list(dict.fromkeys(found))
    return sorted(unique, key=lambda f: (f.level != BLOCK, f.file, f.line, f.rule, f.message))


def collapse(findings: Iterable[Finding]) -> list[tuple[Finding, int]]:
    """Each block on its own; one flag per rule and file (per host), with how many lines."""
    out: list[tuple[Finding, int]] = []
    seen: dict[tuple[str, str, str], int] = {}
    for f in findings:
        if f.level == BLOCK:
            out.append((f, 1))
            continue
        key = (f.rule, f.file, f.message if f.rule in ("new-host", "telemetry") else "")
        if key in seen:
            first, n = out[seen[key]]
            out[seen[key]] = (first, n + 1)
        else:
            seen[key] = len(out)
            out.append((f, 1))
    return out


# ---------------------------------------------------------------- git and CI


def _git(args: list[str], cwd: Path) -> str:
    res = subprocess.run(
        ["git", "-c", "core.quotePath=false", *args], cwd=cwd, capture_output=True, check=True, timeout=600
    )
    return res.stdout.decode("utf-8", "replace")


DIFF = ["diff", "--no-color", "--no-ext-diff", "--no-textconv", "--find-renames"]


def git_diff(base: str, head: str, cwd: Path = ROOT) -> str:
    """The pull request's own changes (from the merge base); manifests with the whole file as context."""
    names = [n for n in _git([*DIFF, "--name-only", "-z", f"{base}...{head}"], cwd).split("\0") if n]
    manifests = [n for n in names if is_manifest(n)]
    rest = _git([*DIFF, "-U3", f"{base}...{head}", "--", ".", *(f":(exclude,literal){m}" for m in manifests)], cwd)
    if not manifests:
        return rest
    whole = _git([*DIFF, "-U1000000", f"{base}...{head}", "--", *(f":(literal){m}" for m in manifests)], cwd)
    return rest + whole


def known_hosts(base: str, cwd: Path = ROOT) -> set[str]:
    """Every host the base commit already names (URLs and quoted host names), anywhere in the tree."""
    hosts: set[str] = set()
    for pattern in (r"(https?|wss?)://[A-Za-z0-9.-]+", r"[\"']([a-z0-9-]+\.)+(com|net|org|io|ai|dev|cloud)[\"']"):
        try:
            text = _git(["grep", "-I", "-h", "-o", "-E", pattern, base, "--", "."], cwd)
        except subprocess.CalledProcessError:
            continue  # nothing matched
        for line in text.splitlines():
            hosts.update(hosts_in(line))
    return hosts


def known_deps(base: str, cwd: Path = ROOT) -> set[str]:
    """Every dependency any manifest of the base commit names (a new crate may use serde)."""
    names: set[str] = set()
    for path in _git(["ls-tree", "-r", "-z", "--name-only", base], cwd).split("\0"):
        reader = manifest_reader(path) if path else None
        if reader is None:
            continue
        text = _git(["show", f"{base}:{path}"], cwd)
        names |= {d.name for d in reader([Line(" ", t, i) for i, t in enumerate(text.splitlines(), 1)])}
    return names


def _esc_data(s: str) -> str:
    return s.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _esc_prop(s: str) -> str:
    return _esc_data(s).replace(":", "%3A").replace(",", "%2C")


def annotation(f: Finding) -> str:
    """A GitHub workflow command, every value escaped: a file name can't start another command."""
    kind = "error" if f.level == BLOCK else "warning"
    props = f"file={_esc_prop(f.file)}" + (f",line={f.line}" if f.line else "") + f",title={_esc_prop(f.rule)}"
    return f"::{kind} {props}::{_esc_data(f.message)}"


def _where(f: Finding) -> str:
    name = "`" + f.file.replace("`", "'").replace("\n", " ").replace("|", "\\|") + "`"
    return name + (f":{f.line}" if f.line else "")


def summary(findings: list[Finding]) -> str:
    lines = ["## Pull request checklist", ""]
    if not findings:
        return "\n".join([*lines, "Every checklist check passes.", ""])
    blocks = [f for f in findings if f.level == BLOCK]
    if blocks:
        lines += ["**Blocks the merge** (CONTRIBUTING.md, Rules):", ""]
        lines += [f"- {_where(f)}: {f.rule}: {f.message}" for f in blocks] + [""]
    flags = collapse(f for f in findings if f.level == FLAG)
    if flags:
        lines += ["**Read by hand:**", ""]
        lines += [f"- {_where(f)}: {f.rule}: {f.message}" + (f" ({n} lines)" if n > 1 else "") for f, n in flags]
        lines.append("")
    return "\n".join(lines)


def read_body(event: Path | None, body_file: Path | None) -> str:
    if body_file:
        return body_file.read_text(encoding="utf-8")
    if event:
        data = json.loads(event.read_text(encoding="utf-8"))
        return (data.get("pull_request") or {}).get("body") or ""
    return ""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--base", required=True, help="the base commit (the diff starts at the merge base)")
    ap.add_argument("--head", required=True, help="the pull request's head commit or ref")
    ap.add_argument("--event", type=Path, help="the pull_request event JSON, for the description")
    ap.add_argument("--body-file", type=Path, help="the description, as a file")
    ap.add_argument("--summary", type=Path, default=os.environ.get("GITHUB_STEP_SUMMARY") or None)
    args = ap.parse_args(argv)
    body = read_body(args.event, args.body_file)
    findings = check(git_diff(args.base, args.head), body, known_hosts(args.base), known_deps(args.base))
    shown = {BLOCK: 0, FLAG: 0}
    for f, n in collapse(findings):
        if shown[f.level] < 10:  # GitHub shows ten of each kind per step
            print(annotation(f))
            shown[f.level] += 1
        more = f" ({n} lines)" if n > 1 else ""
        print(f"{f.level}: {f.file}{':' + str(f.line) if f.line else ''}: {f.rule}: {f.message}{more}")
    if args.summary:
        with args.summary.open("a", encoding="utf-8") as out:
            out.write(summary(findings) + "\n")
    blocks = sum(f.level == BLOCK for f in findings)
    print(f"pr-checklist: {blocks} blocking, {len(findings) - blocks} to read by hand")
    return 1 if blocks else 0


if __name__ == "__main__":
    sys.exit(main())
