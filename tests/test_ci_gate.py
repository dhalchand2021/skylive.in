"""The CI gate's own checks (scripts/ci/gate.py) and the Windows skip list (tests/conftest.py)."""

from __future__ import annotations

import ast
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
GATE_PATH = ROOT / "scripts" / "ci" / "gate.py"

pytestmark = pytest.mark.skipif(sys.version_info < (3, 11), reason="gate.py needs tomllib")


@pytest.fixture(scope="module")
def gate():
    spec = importlib.util.spec_from_file_location("ci_gate", GATE_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


GOOD = """\
name: x
on:
  pull_request:
permissions:
  contents: read
jobs:
  a:
    runs-on: ubuntu-latest
    timeout-minutes: 5
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1  # v7.0.1
      - run: echo ok
"""


def problems_of(gate, tmp_path, text):
    wf = tmp_path / ".github" / "workflows"
    wf.mkdir(parents=True, exist_ok=True)
    path = wf / "w.yml"
    path.write_text(text)
    gate.ROOT = tmp_path
    try:
        return gate.workflow_problems(path)
    finally:
        gate.ROOT = ROOT


def test_a_clean_workflow_passes(gate, tmp_path):
    assert problems_of(gate, tmp_path, GOOD) == []


@pytest.mark.parametrize(
    "change, expected",
    [
        (("  pull_request:", "  pull_request_target:"), "pull_request_target"),
        (("@3d3c42e5aac5ba805825da76410c181273ba90b1", "@v7"), "not pinned by full commit SHA"),
        (("    timeout-minutes: 5\n", ""), "has no timeout-minutes"),
        (("  contents: read", "  contents: write"), "top-level permissions must be read-only"),
        (("permissions:\n  contents: read\n", ""), "no top-level permissions"),
        (("    timeout-minutes: 5\n", "    timeout-minutes: 5\n    continue-on-error: true\n"), "continue-on-error"),
    ],
)
def test_each_policy_rule_is_enforced(gate, tmp_path, change, expected):
    problems = problems_of(gate, tmp_path, GOOD.replace(*change))
    assert any(expected in p for p in problems), problems


def test_local_actions_need_no_pin(gate, tmp_path):
    assert (
        problems_of(
            gate,
            tmp_path,
            GOOD.replace("actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1", "./.github/actions/local"),
        )
        == []
    )


def test_the_repo_workflows_pass_the_policy(gate):
    assert gate.workflows() == []


def test_every_python_dependency_is_pinned_exactly(gate, tmp_path):
    out = tmp_path / "pins.txt"
    assert gate.pins(out) == []
    lines = out.read_text().splitlines()
    assert lines and all("==" in line and ";" not in line for line in lines)


def test_leak_patterns(gate):
    home = "/" + "Users/" + "someone/project"
    assert gate.MACHINE_PATH.search(home)
    assert gate.MACHINE_PATH.search("/" + "home/" + "someone")
    assert not gate.MACHINE_PATH.search("/" + "Users/" + "Shared/x")
    mail = "someone" + "@" + "mail.test"
    assert gate.EMAIL.search(mail) and not gate.EMAIL_OK.search(mail)
    for ok in ("a" + "@" + "example.com", "1+a" + "@" + "users.noreply.github.com"):
        assert gate.EMAIL_OK.search(gate.EMAIL.search(ok).group(0))
    assert not gate.EMAIL.search("cargo-deny" + "@" + "0.22.1")  # a version, not an address


def test_conflict_markers_are_found(gate, tmp_path):
    ours, base, mid, theirs = "<" * 7, "|" * 7, "=" * 7, ">" * 7
    text = f"intro\n{ours} HEAD\nmine\n{base} base\nold\n{mid}\nyours\n{theirs} origin/main\nend\n"
    found = gate.conflict_problems(text, "docs/safety.md")
    assert [p.split(": ", 1)[0] for p in found] == ["docs/safety.md:2", "docs/safety.md:4", "docs/safety.md:8"]
    # A bare marker line with nothing after it counts too.
    assert gate.conflict_problems(f"{ours}\nx\n{theirs}\n", "a.py") != []
    # Markdown headings, diff hunks in prose and arrows are not markers.
    clean = f"Title\n{mid}\n\n    {ours} indented in a code block\nx <<<<<<<< y\n{'>' * 8} eight\n-> and >> stay\n"
    assert gate.conflict_problems(clean, "README.md") == []


def test_the_repo_has_no_conflict_markers(gate):
    assert gate.conflicts() == []


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / "ci" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_release_fills_the_cask_version_and_sha256():
    fill = load_script("fill_cask").fill
    cask = 'cask "freefall" do\n  version "0.0.0"\n  sha256 "' + "0" * 64 + '"\nend\n'
    out = fill(cask, "1.2.3", "ab" * 32)
    assert '  version "1.2.3"' in out and '  sha256 "' + "ab" * 32 + '"' in out
    for bad in (("v1.2.3", "ab" * 32), ("1.2.3", "xyz"), ("1.2.3", "AB" * 32)):
        with pytest.raises(SystemExit):
            fill(cask, *bad)
    with pytest.raises(SystemExit):
        fill(cask.replace('  version "0.0.0"\n', ""), "1.2.3", "ab" * 32)


def test_the_real_cask_can_be_filled():
    cask = ROOT / "packaging" / "homebrew" / "freefall.rb"
    if not cask.is_file():
        pytest.skip("no cask in this tree (the public export has none)")
    out = load_script("fill_cask").fill(cask.read_text(), "1.2.3", "cd" * 32)
    assert 'version "1.2.3"' in out and "0" * 64 not in out


def test_windows_skip_list_names_only_tests_that_exist():
    """A stale entry would silently skip nothing; a typo would never skip. Both fail here."""
    conftest = ROOT / "tests" / "conftest.py"
    spec = importlib.util.spec_from_file_location("tests_conftest", conftest)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    missing = []
    for node_id, reason in mod.WINDOWS_KNOWN_FAILURES.items():
        assert reason.strip(), node_id
        rel, name = node_id.split("::")
        tree = ast.parse((ROOT / rel).read_text())
        names = {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        if name not in names:
            missing.append(node_id)
    assert missing == []


@pytest.mark.parametrize("key", ["  a:  # the only job\n", "  a :\n"])
def test_a_job_key_written_plainly_still_needs_a_timeout(gate, tmp_path, key):
    """YAML lets a job key carry a comment or a space before the colon. The gate
    must still see the job, or a missing timeout hides behind that spelling."""
    text = GOOD.replace("  a:\n", key).replace("    timeout-minutes: 5\n", "")
    problems = problems_of(gate, tmp_path, text)
    assert any("job a has no timeout-minutes" in p for p in problems), problems


# ---------------------------------------------------------------- gate coverage
# Every part of `make ci` must run in a CI job: a part no job runs is a check
# that passes a pull request green and only ever runs on the contributor's
# machine.
CI_WORKFLOW = """\
name: CI
on:
  pull_request:
permissions:
  contents: read
jobs:
  checks:
    runs-on: ubuntu-latest
    timeout-minutes: 5
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1  # v7.0.1
{steps}"""

MAKEFILE = """\
ci: ci-lint ci-tests
\t@echo "make ci: PASS"

ci-lint:
\truff check .

ci-tests:
\tpytest
"""


def gate_tree(tmp_path, makefile, steps):
    """A throwaway checkout: this Makefile, and one workflow whose steps are `steps`."""
    (tmp_path / "Makefile").write_text(makefile)
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True, exist_ok=True)
    (workflows / "ci.yml").write_text(CI_WORKFLOW.format(steps=steps))
    return tmp_path


def test_every_part_of_make_ci_runs_in_a_ci_job(gate):
    assert gate.uncovered_gate_targets() == []


def test_the_conflict_scan_is_reached_from_a_job(gate):
    """ci-conflicts has no job of its own: the leak-scan job runs the tree scans."""
    assert "ci-leaks" in gate.workflow_make_targets()
    assert "ci-conflicts" in gate.make_prerequisites(gate.ROOT / "Makefile")["ci-leaks"]


def test_a_gate_target_no_job_runs_is_reported(gate, tmp_path):
    root = gate_tree(tmp_path, MAKEFILE, "      - run: make ci-lint\n")
    assert gate.uncovered_gate_targets(root) == ["Makefile: ci-tests is part of make ci but no workflow job runs it"]


def test_a_target_only_printed_by_a_script_is_not_covered(gate, tmp_path):
    """`echo "make ci-lint"` names the target and runs nothing: a make call is a
    command, not a word inside one."""
    root = gate_tree(tmp_path, MAKEFILE, "      - run: echo make ci-lint is not run here\n")
    assert gate.uncovered_gate_targets(root) == [
        "Makefile: ci-lint is part of make ci but no workflow job runs it",
        "Makefile: ci-tests is part of make ci but no workflow job runs it",
    ]


def test_a_target_a_scheduled_workflow_runs_is_not_covered(gate, tmp_path):
    """Coverage is what a pull request is checked by. A job that only runs on a
    schedule does not check the pull request that changes the file."""
    root = gate_tree(tmp_path, MAKEFILE, "      - run: make ci\n")
    path = root / ".github" / "workflows" / "ci.yml"
    path.write_text(path.read_text().replace("  pull_request:\n", '  schedule:\n    - cron: "0 4 * * 1"\n'))

    assert gate.uncovered_gate_targets(root) == [
        "Makefile: ci-lint is part of make ci but no workflow job runs it",
        "Makefile: ci-tests is part of make ci but no workflow job runs it",
    ]


def test_a_prerequisite_of_a_target_a_job_runs_is_covered(gate, tmp_path):
    makefile = "ci: ci-lint\nci-lint: ci-style\nci-style:\n\truff check .\n"
    root = gate_tree(tmp_path, makefile, "      - run: make ci-lint\n")
    assert gate.uncovered_gate_targets(root) == []


def test_an_umbrella_target_is_covered_by_the_parts_a_job_runs(gate, tmp_path):
    """ci-security runs no check of its own: it stands for the scans it lists."""
    makefile = (
        "ci: ci-security\n"
        "ci-security: ci-leaks ci-conflicts\n"
        "ci-leaks:\n\tpython3 scripts/ci/gate.py leaks\n"
        "ci-conflicts:\n\tpython3 scripts/ci/gate.py conflicts\n"
    )
    root = gate_tree(tmp_path, makefile, "      - run: make ci-leaks\n")
    assert gate.uncovered_gate_targets(root) == [
        "Makefile: ci-conflicts is part of make ci but no workflow job runs it"
    ]


def test_a_comment_that_says_make_ci_covers_nothing(gate, tmp_path):
    root = gate_tree(tmp_path, MAKEFILE, "      - run: echo ok  # make ci\n      # make ci\n")
    assert sorted(gate.uncovered_gate_targets(root)) == [
        "Makefile: ci-lint is part of make ci but no workflow job runs it",
        "Makefile: ci-tests is part of make ci but no workflow job runs it",
    ]


def test_a_block_scalar_run_step_counts(gate, tmp_path):
    root = gate_tree(tmp_path, MAKEFILE, "      - run: |\n          echo start\n          make ci-tests\n")
    assert gate.uncovered_gate_targets(root) == ["Makefile: ci-lint is part of make ci but no workflow job runs it"]


def test_the_make_variable_counts_as_a_call(gate, tmp_path):
    root = gate_tree(tmp_path, MAKEFILE, "      - run: $(MAKE) ci-lint ci-tests\n")
    assert gate.uncovered_gate_targets(root) == []


def test_a_wrapped_prerequisite_line_still_counts(gate, tmp_path):
    makefile = "ci: ci-lint \\\n    ci-tests\nci-lint:\n\truff check .\nci-tests:\n\tpytest\n"
    root = gate_tree(tmp_path, makefile, "      - run: make ci-lint ci-tests\n")
    assert gate.uncovered_gate_targets(root) == []


def test_a_variable_is_not_a_target(gate, tmp_path):
    makefile = "PY := .venv/bin/python\nci: ci-lint\nci-lint:\n\t$(PY) -m ruff check .\n"
    root = gate_tree(tmp_path, makefile, "      - run: make ci-lint\n")
    assert gate.make_prerequisites(root / "Makefile") == {"ci": {"ci-lint"}, "ci-lint": set()}
    assert gate.uncovered_gate_targets(root) == []


def test_a_makefile_with_no_ci_target_fails_closed(gate, tmp_path):
    root = gate_tree(tmp_path, "test:\n\tpytest\n", "      - run: make test\n")
    assert gate.uncovered_gate_targets(root) == ["Makefile: the ci target has no prerequisites to check"]
