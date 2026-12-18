"""The pull request checklist checks (scripts/ci/pr_checklist.py): each rule, a hit and a near miss."""

from __future__ import annotations

import difflib
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "ci" / "pr_checklist.py"


@pytest.fixture(scope="module")
def pc():
    spec = importlib.util.spec_from_file_location("ci_pr_checklist", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # dataclasses look their module up there
    spec.loader.exec_module(mod)
    yield mod
    sys.modules.pop(spec.name, None)


def change(path: str, old: str, new: str, context: int = 1_000_000) -> str:
    """A git-style diff of one file; the whole file as context by default, as git_diff gives manifests."""
    body = difflib.unified_diff(
        old.splitlines(keepends=True), new.splitlines(keepends=True), f"a/{path}", f"b/{path}", n=context
    )
    lines = [f"diff --git a/{path} b/{path}\n"] + [ln if ln.endswith("\n") else ln + "\n" for ln in body]
    return "".join(lines)


def added(path: str, new: str) -> str:
    return change(path, "", new).replace(f"--- a/{path}", "--- /dev/null")


def rules(findings, level=None) -> list[tuple[str, str, int]]:
    return [(f.rule, f.level, f.line) for f in findings if level is None or f.level == level]


# ---------------------------------------------------------------- the diff parser


def test_parser_counts_hunk_lines_so_plus_plus_is_content(pc):
    diff = change("src/x.py", "a = 1\n", "a = 1\n++b\n--c\n", context=3)
    (fd,) = pc.parse_diff(diff)
    assert fd.path == "src/x.py"
    assert [(ln.kind, ln.text, ln.new_no) for ln in fd.lines] == [(" ", "a = 1", 1), ("+", "++b", 2), ("+", "--c", 3)]


def test_parser_renames_deletions_binaries_and_quoted_paths(pc):
    diff = (
        "diff --git a/old.py b/new.py\nsimilarity index 100%\nrename from old.py\nrename to new.py\n"
        "diff --git a/gone.py b/gone.py\ndeleted file mode 100644\n--- a/gone.py\n+++ /dev/null\n"
        "@@ -1 +0,0 @@\n-x = 1\n"
        "diff --git a/img.png b/img.png\nBinary files a/img.png and b/img.png differ\n"
        'diff --git "a/sp ace.py" "b/sp ace.py"\n--- "a/sp ace.py"\n+++ "b/sp ace.py"\n@@ -0,0 +1 @@\n+y = 2\n'
        "\\ No newline at end of file\n"
    )
    renamed, gone, img, spaced = pc.parse_diff(diff)
    assert renamed.path == "new.py" and not renamed.lines
    assert gone.path == "gone.py" and gone.deleted and gone.lines[0].kind == "-"
    assert img.binary
    assert spaced.path == "sp ace.py" and [ln.text for ln in spaced.lines] == ["y = 2"]


# ---------------------------------------------------------------- dependencies

PYPROJECT = """\
[project]
name = "freefall"
dependencies = [
  # Speaks HTTP to the providers.
  "httpx==0.29.0",
]

[project.optional-dependencies]
dev = [
  "pytest==9.0.0",
]

[tool.ruff.lint]
select = ["E4", "E7"]
"""


def test_pyproject_unpinned_new_dependency_blocks_twice(pc):
    new = PYPROJECT.replace('  "httpx==0.29.0",\n', '  "httpx==0.29.0",\n  "requests>=2",\n')
    found = pc.check(change("pyproject.toml", PYPROJECT, new), body="")
    assert rules(found) == [("dependency-pin", "block", 6), ("dependency-reason", "block", 6)]


def test_pyproject_pinned_dependency_with_a_reason(pc):
    new = PYPROJECT.replace('  "httpx==0.29.0",\n', '  "httpx==0.29.0",\n  "requests==2.33.0",\n')
    assert pc.check(change("pyproject.toml", PYPROJECT, new), body="Adds requests for the update check.") == []
    commented = PYPROJECT.replace('  "httpx==0.29.0",\n', '  "httpx==0.29.0",\n  # For X.\n  "requests==2.33.0",\n')
    assert pc.check(change("pyproject.toml", PYPROJECT, commented), body="") == []


def test_pyproject_bump_needs_a_pin_but_no_reason(pc):
    bump = PYPROJECT.replace("httpx==0.29.0", "httpx==0.30.0")
    assert pc.check(change("pyproject.toml", PYPROJECT, bump), body="") == []
    loose = PYPROJECT.replace("httpx==0.29.0", "httpx>=0.30")
    assert rules(pc.check(change("pyproject.toml", PYPROJECT, loose), body="")) == [("dependency-pin", "block", 5)]


def test_pyproject_extras_count_and_other_arrays_do_not(pc):
    dev = PYPROJECT.replace('  "pytest==9.0.0",\n', '  "pytest==9.0.0",\n  "hypothesis",\n')
    assert ("dependency-pin", "block", 11) in rules(pc.check(change("pyproject.toml", PYPROJECT, dev), body=""))
    ruff = PYPROJECT.replace('select = ["E4", "E7"]', 'select = ["E4", "E7", "B"]')
    assert pc.check(change("pyproject.toml", PYPROJECT, ruff), body="") == []


CARGO = """\
[package]
name = "freefall-linux-client"
version = "0.3.0"

[dependencies]
freefall-client-core.workspace = true
jpeg-encoder = "=0.6.1"

[target.'cfg(target_os = "linux")'.dependencies]
x11rb = { version = "=0.13.2", default-features = false }

[target.'cfg(windows)'.dependencies.windows]
version = "=0.62.2"
features = ["Foundation"]
"""


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        ('jpeg-encoder = "=0.6.1"', 'jpeg-encoder = "=0.6.2"', []),  # an exact bump
        ('jpeg-encoder = "=0.6.1"', 'jpeg-encoder = "0.6"', [("dependency-pin", "block", 7)]),
        ('x11rb = { version = "=0.13.2"', 'x11rb = { version = "^0.14"', [("dependency-pin", "block", 10)]),
        ('version = "=0.62.2"', 'version = "0.63"', [("dependency-pin", "block", 13)]),  # a dependency table
        ('version = "0.3.0"', 'version = "0.4.0"', []),  # the crate's own version
        (
            'jpeg-encoder = "=0.6.1"',
            'jpeg-encoder = "=0.6.1"\nzstd = { git = "https://github.com/x/zstd" }',
            [("dependency-pin", "block", 8), ("dependency-reason", "block", 8)],
        ),
        ("freefall-client-core.workspace = true", "freefall-client-core.workspace = true\nserde.workspace = true", []),
        ('jpeg-encoder = "=0.6.1"', 'jpeg-encoder = "=0.6.1"\nlocal = { path = "../local" }', []),
    ],
)
def test_cargo_pins(pc, before, after, expected):
    new = CARGO.replace(before, after)
    assert rules(pc.check(change("clients/linux/Cargo.toml", CARGO, new), body="")) == expected


def test_a_dependency_the_repository_already_uses_is_not_new(pc):
    crate = '[package]\nname = "shell"\n\n[dependencies]\nserde = { version = "=1.0.230" }\ntauri-build = "=2.8.1"\n'
    found = pc.check(added("clients/app/shell/Cargo.toml", crate), body="", known_deps={"serde"})
    assert [f.rule for f in found] == ["dependency-reason"]
    assert found[0].message.startswith("new dependency with no reason given: tauri-build. Say")


def test_one_reason_block_per_file_names_every_dependency(pc):
    pkg = json.dumps({"dependencies": {"a-lib": "1.0.0", "b-lib": "2.0.0", "@types/node": "26.6.12"}}, indent=2)
    found = pc.check(added("desktop/package.json", pkg + "\n"), body="a-lib parses; node is the runtime")
    assert len(found) == 1 and found[0].rule == "dependency-reason" and found[0].line == 4
    assert "b-lib, @types/node" in found[0].message


def test_a_dependency_can_be_named_without_its_packaging_suffix(pc):
    new = PYPROJECT.replace('  "httpx==0.29.0",\n', '  "httpx==0.29.0",\n  "opencv-python==5.1.0.95",\n')
    assert pc.check(change("pyproject.toml", PYPROJECT, new), body="Template matching with OpenCV.") == []


def test_cargo_new_dependency_named_in_the_description(pc):
    new = CARGO.replace('jpeg-encoder = "=0.6.1"', 'jpeg-encoder = "=0.6.1"\nflate2 = "=1.1.5"')
    assert rules(pc.check(change("clients/linux/Cargo.toml", CARGO, new), body="")) == [
        ("dependency-reason", "block", 8)
    ]
    assert pc.check(change("clients/linux/Cargo.toml", CARGO, new), body="flate2 compresses the frames.") == []


def test_requirements_in_pins_and_hashed_locks_are_skipped(pc):
    old = "# tools\nruff==0.17.6\n"
    found = pc.check(change("scripts/ci/requirements-tools.in", old, old + "zizmor>=1\n"), body="zizmor")
    assert rules(found) == [("dependency-pin", "block", 3)]
    lock = "ruff==0.17.6 \\\n    --hash=sha256:00\n"
    assert (
        pc.check(change("scripts/ci/requirements-tools.txt", lock, lock + "x>=1 \\\n    --hash=sha256:11\n"), "") == []
    )


def test_swift_and_npm(pc):
    swift = '    .package(url: "https://github.com/x/swift-y.git", from: "1.0.0"),\n'
    found = pc.check(added("app/Package.swift", swift), body="swift-y")
    assert rules(found) == [("dependency-pin", "block", 1)]
    assert pc.check(added("app/Package.swift", swift.replace("from:", "exact:")), body="swift-y") == []
    pkg = json.dumps({"scripts": {"x": "^1"}, "dependencies": {"left-pad": "^1.3.0", "ok": "1.0.0"}}, indent=2)
    found = pc.check(added("tools/package.json", pkg + "\n"), body="left-pad and ok")
    assert rules(found) == [("dependency-pin", "block", 6)]


def test_manifests_in_tests_are_skipped(pc):
    assert pc.check(added("tests/fixtures/pyproject.toml", '[project]\ndependencies = ["x"]\n'), body="") == []


def test_telemetry_dependency_is_flagged(pc):
    new = PYPROJECT.replace('  "httpx==0.29.0",\n', '  "httpx==0.29.0",\n  "sentry-sdk==2.40.0",\n')
    found = pc.check(change("pyproject.toml", PYPROJECT, new), body="sentry-sdk reports crashes")
    assert rules(found) == [("telemetry", "flag", 6)]


# ---------------------------------------------------------------- listening on all interfaces


@pytest.mark.parametrize(
    ("path", "line", "expected"),
    [
        ("src/freefall/server/x.py", 'server = HTTPServer(("0.0.0.0", port), Handler)', ("listen-all", "block", 1)),
        ("src/freefall/server/x.py", 'uvicorn.run(app, host="0.0.0.0", port=8000)', ("listen-all", "block", 1)),
        ("src/freefall/server/x.py", 'sock.bind(("", port))', ("listen-all", "block", 1)),
        ("src/freefall/server/x.py", 'await websockets.serve(handler, "", port)', ("listen-all", "block", 1)),
        ("src/freefall/server/x.py", 'host = "::"', ("listen-all", "block", 1)),
        ("src/freefall/server/x.py", "addr.sin_addr.s_addr = INADDR_ANY", ("listen-all", "block", 1)),
        ("clients/core/src/x.rs", 'let l = TcpListener::bind("0.0.0.0:0")?;', ("listen-all", "block", 1)),
        ("clients/core/src/x.rs", "let a = SocketAddr::from(([0, 0, 0, 0], port));", ("listen-all", "block", 1)),
        ("clients/core/src/x.rs", "let ip = Ipv6Addr::UNSPECIFIED;", ("listen-all", "block", 1)),
        ("packaging/freefall.toml", 'listen = "0.0.0.0:8080"', ("listen-all", "block", 1)),
        ("packaging/freefall.yml", "host: 0.0.0.0", ("listen-all", "block", 1)),
        ("scripts/serve.sh", "python3 -m http.server --bind 0.0.0.0 8000", ("listen-all", "block", 1)),
        ("src/freefall/server/x.py", 'url = f"http://0.0.0.0:{port}/ws"', ("listen-all", "block", 1)),
        ("clients/windows/packaging/b.ps1", 'catch { [version]"0.0.0.0" }', ("listen-all", "flag", 1)),
        ("src/freefall/server/x.py", 'if host == "0.0.0.0": raise ValueError(host)', ("listen-all", "flag", 1)),
        ("src/freefall/server/x.py", 'BLOCKED = ("localhost", "0.0.0.0")', ("listen-all", "flag", 1)),
        ("src/freefall/server/x.py", 'bind_host: str = ""', ("listen-all", "flag", 1)),
        ("src/freefall/server/x.py", 'def serve(host: str = "", port: int = 0):', ("listen-all", "flag", 1)),
    ],
)
def test_listen_all_hits(pc, path, line, expected):
    assert expected in rules(pc.check(added(path, line + "\n"), body=""))


@pytest.mark.parametrize(
    ("path", "line"),
    [
        ("src/freefall/server/x.py", 'server = HTTPServer(("127.0.0.1", port), Handler)'),
        ("src/freefall/server/x.py", 'parts = name.split("::")'),
        ("src/freefall/server/x.py", 'version = "10.0.0.0"'),
        ("src/freefall/server/x.py", "x = 1  # never bind 0.0.0.0"),
        ("src/freefall/server/x.py", "# 0.0.0.0 would listen everywhere"),
        ("tests/test_server.py", 'server = HTTPServer(("0.0.0.0", port), Handler)'),
        ("docs/notes.md", "listen on 0.0.0.0"),
        ("clients/core/src/x.rs", 'let p = format!("{}::{}", a, b);'),
        ("src/freefall/server/x.py", 'name = ""'),
        ("app/Sources/FreefallClient/SavedLogins.swift", 'public init?(name: String, host: String = "",'),
        # From the real pile: prose, a help text, and a clip rectangle in a Rust test.
        ("src/freefall/pairing.py", "The service binds one private LAN IPv4 interface (not 0.0.0.0) and refuses"),
        ("src/freefall/server/x.py", "loopback address prevents an accidental ``--host 0.0.0.0`` exposure;"),
        ("src/freefall/cli.py", 'p.add_argument("--host", help="never 0.0.0.0: loopback only")'),
        ("clients/linux/src/x11.rs", "assert_eq!(window_clip([0, 0, 0, 0], region, size), None);"),
    ],
)
def test_listen_all_near_misses(pc, path, line):
    assert [f for f in pc.check(added(path, line + "\n"), body="") if f.rule == "listen-all"] == []


# ---------------------------------------------------------------- read by hand


def test_new_hosts_are_flagged_unless_known_or_reserved(pc):
    src = 'BASE = "https://api.newvendor.ai/v1"\nDOCS = "https://example.com/x"\nLOCAL = "http://127.0.0.1:8080"\n'
    found = pc.check(added("src/freefall/providers/newvendor.py", src), body="", known_hosts=())
    assert [(f.rule, f.message) for f in found] == [("new-host", "new network endpoint: api.newvendor.ai")]
    assert pc.check(added("src/freefall/providers/newvendor.py", src), body="", known_hosts={"api.newvendor.ai"}) == []
    assert pc.check(added("tests/test_newvendor.py", src), body="") == []
    assert pc.check(added("src/freefall/x.py", "x = 1  # see https://api.newvendor.ai\n"), body="") == []


@pytest.mark.parametrize(
    "line",
    [
        'u = "http://box/v1"',  # one label: a test's placeholder
        'u = "https://192.168.1.5:8443"',  # not a global address
        'u = "https://[::ffff:127.0.0.1]:80"',
        'u = "ws://brain.lan:8765/ws"',
        'Text(L10n.t("speech.cloud")).tag("")',  # a localization key, not a host
        'assert valid("https://api.other.ai/v1")',  # an assertion is a test
    ],
)
def test_hosts_that_are_not_new_endpoints(pc, line):
    assert [f for f in pc.check(added("src/freefall/x.py", line + "\n"), body="") if f.rule == "new-host"] == []


def test_telemetry_imports_and_endpoints(pc):
    found = pc.check(added("src/freefall/x.py", "import sentry_sdk\nURL = 'https://o1.ingest.sentry.io/api'\n"), "")
    assert rules(found) == [("telemetry", "flag", 1), ("telemetry", "flag", 2)]
    assert pc.check(added("src/freefall/audio/x.py", "amplitude = peak / 2\n"), body="") == []


def test_safety_paths_are_flagged_once_per_file(pc):
    old = "def allowed(cmd):\n    return False\n"
    found = pc.check(change("src/freefall/safety/gate.py", old, old.replace("False", "True")), body="")
    assert rules(found) == [("safety-path", "flag", 0)]
    assert "safety gate" in found[0].message
    removal = change("app/Sources/FreefallClient/SecureFieldMask.swift", "let a = 1\nlet b = 2\n", "let a = 1\n")
    assert rules(pc.check(removal, body="")) == [("safety-path", "flag", 0)]
    assert pc.check(change("src/freefall/draw.py", old, old.replace("False", "True")), body="") == []


def test_dry_run_off_and_subprocess(pc):
    found = pc.check(added("src/freefall/x.py", "dry_run: bool = False\nsubprocess.run(['ls'])\n"), body="")
    assert rules(found) == [("dry-run", "flag", 1), ("subprocess", "flag", 2)]
    assert pc.check(added("src/freefall/x.py", "if dry_run == False:\n    pass\n"), body="") == []
    call = "config = BrainConfig(dry_run=False, max_turns=2)\n"  # passed on purpose, not a default
    assert pc.check(added("src/freefall/x.py", call), body="") == []
    assert pc.check(added("scripts/bench_x.py", "dry_run: bool = False\n"), body="") == []
    assert pc.check(added("scripts/build.sh", "subprocess.run x\n"), body="") == []
    assert pc.check(added("tests/test_x.py", "subprocess.run(['ls'])\n"), body="") == []
    rust = pc.check(added("clients/linux/src/x.rs", 'let o = Command::new("xdotool").output()?;\n'), body="")
    assert rules(rust) == [("subprocess", "flag", 1)]


@pytest.mark.parametrize(
    ("path", "line"),
    [
        ("clients/linux/src/x.rs", 'let o = Command::new("xdotool").output()?;'),
        ("clients/windows/tests/e2e.rs", 'let c = Command::new(env!("CARGO_BIN_EXE_freefall-windows")).spawn();'),
        ("clients/windows/src/x.rs", "unsafe { ShellExecuteW(hwnd, verb, file, None, None, SW_SHOW) };"),
        ("app/Sources/FreefallApp/X.swift", "let script = NSAppleScript(source: text)"),
        ("app/Sources/FreefallApp/X.swift", "NSWorkspace.shared.open(url)"),
        ("src/freefall/x.py", "os.startfile(path)"),
    ],
)
def test_subprocess_hits(pc, path, line):
    found = rules(pc.check(added(path, line + "\n"), body=""))
    assert found == ([] if path.startswith("clients/windows/tests/") else [("subprocess", "flag", 1)])


@pytest.mark.parametrize(
    "line",
    [
        "let c = Command::new(verb, a, raw, index);",  # the protocol's Command: a line for the gate
        "Command::new(&cmd.verb, a, &cmd.raw, cmd.index)",
        'assert!(StartedBrain::start(Command::new("freefall-no-such-python")).is_err());',
    ],
)
def test_subprocess_near_misses(pc, line):
    assert pc.check(added("clients/brain/lines/src/x.rs", line + "\n"), body="") == []


def test_swift_system_font_is_not_a_process(pc):
    line = "Image(systemName: icon).font(.system(size: 11, weight: .semibold))\n"
    assert pc.check(added("app/Sources/FreefallApp/X.swift", line), body="") == []
    assert rules(pc.check(added("app/Sources/FreefallApp/X.swift", "let rc = system(cmd)\n"), body="")) == [
        ("subprocess", "flag", 1)
    ]


@pytest.mark.parametrize(
    ("path", "line"),
    [
        ("src/freefall/x.py", "Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)"),
        ("src/freefall/x.py", "import pyautogui"),
        ("clients/windows/src/ui/x.rs", "unsafe { SendInput(&inputs, size_of::<INPUT>() as i32) };"),
        ("clients/linux/src/x.rs", "let mut e = enigo::Enigo::new(&settings)?;"),
        ("clients/linux/src/x.rs", 'proxy.call("NotifyPointerMotion", &(session, dx, dy))?;'),
        ("app/Sources/FreefallApp/X.swift", "event.post(tap: .cghidEventTap)"),
        ("app/Sources/FreefallApp/X.swift", "AXUIElementSetAttributeValue(el, kAXValueAttribute as CFString, v)"),
    ],
)
def test_os_input_outside_the_backends(pc, path, line):
    assert rules(pc.check(added(path, line + "\n"), body="")) == [("os-input", "flag", 1)]


@pytest.mark.parametrize(
    ("path", "line"),
    [
        ("src/freefall/act/quartz.py", "Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)"),  # the backend itself
        ("clients/windows/src/win/input.rs", "unsafe { SendInput(&inputs, size_of::<INPUT>() as i32) };"),
        ("app/Sources/FreefallClient/EventPoster.swift", "event.post(tap: .cghidEventTap)"),
        (
            "app/Sources/FreefallApp/X.swift",
            'AXUIElementSetAttributeValue(app, "AXManualAccessibility" as CFString, v)',
        ),
        ("tests/test_x.py", "import pyautogui"),
        ("src/freefall/x.py", "import keyboard_layouts"),
        ("clients/windows/src/win/gui/app.rs", "let _ = PostMessageW(Some(hwnd), WM_APP_EVENT, WPARAM(0), LPARAM(0));"),
    ],
)
def test_os_input_near_misses(pc, path, line):
    assert [f for f in pc.check(added(path, line + "\n"), body="") if f.rule == "os-input"] == []


def test_a_huge_one_line_file_stays_fast(pc):
    import time

    line = '{"cases": [' + ", ".join(f'"server{i} bind listen x host"' for i in range(40_000)) + "]}"
    start = time.monotonic()
    pc.check(added("src/freefall/model_picks.json", line + "\n"), body="")
    pc.check(added("src/freefall/x.py", "x = " + repr(line) + "\n"), body="")
    assert time.monotonic() - start < 2


# ---------------------------------------------------------------- output


def test_flags_collapse_per_file_and_blocks_do_not(pc):
    src = "".join(f"subprocess.run(['x{i}'])\n" for i in range(3)) + 'a = ("0.0.0.0", 1)\nb = ("0.0.0.0", 2)\n'
    found = pc.check(added("src/freefall/x.py", src), body="")
    collapsed = pc.collapse(found)
    assert [(f.rule, f.level, n) for f, n in collapsed] == [
        ("listen-all", "block", 1),
        ("listen-all", "block", 1),
        ("subprocess", "flag", 3),
    ]
    text = pc.summary(found)
    assert "**Blocks the merge**" in text and "(3 lines)" in text


def test_annotations_escape_what_the_pull_request_controls(pc):
    f = pc.Finding("block", "listen-all", "src/a,b:c.py", 3, "line one\n::error::injected %")
    line = pc.annotation(f)
    assert line == "::error file=src/a%2Cb%3Ac.py,line=3,title=listen-all::line one%0A::error::injected %25"
    assert "\n" not in line


def test_main_reads_the_description_and_fails_on_a_block(pc, tmp_path, monkeypatch, capsys):
    diff = added("src/freefall/x.py", 'sock.bind(("0.0.0.0", 9))\nsubprocess.run(["ls"])\n')
    monkeypatch.setattr(pc, "git_diff", lambda base, head: diff)
    monkeypatch.setattr(pc, "known_hosts", lambda base: set())
    monkeypatch.setattr(pc, "known_deps", lambda base: set())
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"pull_request": {"body": None}}))
    summary = tmp_path / "summary.md"
    assert pc.main(["--base", "b", "--head", "h", "--event", str(event), "--summary", str(summary)]) == 1
    out = capsys.readouterr().out
    assert "::error file=src/freefall/x.py,line=1" in out and "pr-checklist: 1 blocking, 1 to read by hand" in out
    assert "Read by hand" in summary.read_text()
    monkeypatch.setattr(pc, "git_diff", lambda base, head: added("src/freefall/x.py", "x = 1\n"))
    assert pc.main(["--base", "b", "--head", "h", "--summary", str(summary)]) == 0
