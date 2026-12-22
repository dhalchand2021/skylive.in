"""The release preflight accepts only the tagged commit's successful main CI."""

import importlib.util
import io
import json
from http.client import HTTPResponse
from pathlib import Path
from unittest.mock import Mock
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("release_ci", ROOT / "scripts" / "ci" / "release_ci.py")
release_ci = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release_ci)

SHA = "a" * 40
REPO = "example/freefall"


def run(number=1, **fields):
    return {
        "run_number": number,
        "id": 1000 + number,
        "head_sha": SHA,
        "head_branch": "main",
        "event": "push",
        "status": "completed",
        "conclusion": "success",
        **fields,
    }


def respond(monkeypatch, *runs, total_count=None):
    def get(request, *, timeout):
        url = urlsplit(request.full_url)
        assert url.netloc == "api.github.com"
        assert url.path == f"/repos/{REPO}/actions/workflows/ci.yml/runs"
        assert parse_qs(url.query) == {"branch": ["main"], "event": ["push"], "head_sha": [SHA], "per_page": ["100"]}
        assert request.get_header("Authorization") is None
        assert timeout == 15
        payload = {"total_count": len(runs) if total_count is None else total_count, "workflow_runs": runs}
        return io.BytesIO(json.dumps(payload).encode())

    monkeypatch.setattr(release_ci, "urlopen", get)


def test_accepts_the_exact_successful_main_run(monkeypatch):
    respond(monkeypatch, run(2), run(1, conclusion="failure"))
    assert release_ci.main(REPO, SHA) == 0


@pytest.mark.parametrize(
    "state",
    [
        {"status": "queued", "conclusion": None},
        {"status": "in_progress", "conclusion": None},
        {"conclusion": "failure"},
        {"conclusion": "cancelled"},
        {"conclusion": "skipped"},
    ],
)
def test_an_older_success_cannot_hide_a_newer_non_success(monkeypatch, capsys, state):
    respond(monkeypatch, run(1), run(2, **state))
    assert release_ci.main(REPO, SHA) == 1
    assert f"https://github.com/{REPO}/actions/runs/1002" in capsys.readouterr().err


@pytest.mark.parametrize("fields", [{"head_sha": "b" * 40}, {"head_branch": "topic"}, {"event": "pull_request"}])
def test_other_successful_runs_do_not_count(monkeypatch, fields):
    respond(monkeypatch, run(**fields))
    assert release_ci.main(REPO, SHA) == 1


def test_missing_or_incomplete_results_fail_closed(monkeypatch):
    respond(monkeypatch)
    assert release_ci.main(REPO, SHA) == 1
    respond(monkeypatch, run(), total_count=2)
    assert release_ci.main(REPO, SHA) == 1


def short_response():
    # A complete-looking success is still truncated if the server promised more bytes.
    body = json.dumps({"total_count": 1, "workflow_runs": [run()]}).encode()
    headers = f"HTTP/1.1 200 OK\r\nContent-Length: {len(body) + 1}\r\n\r\n".encode()
    sock = Mock()
    sock.makefile.return_value = io.BytesIO(headers + body)
    response = HTTPResponse(sock)
    response.begin()
    return response


@pytest.mark.parametrize("kind", ["timeout", "short read"])
def test_an_api_failure_cannot_pass(monkeypatch, capsys, kind):
    attempts = []

    def unavailable(*_args, **_kwargs):
        attempts.append(1)
        if kind == "short read":
            return short_response()
        raise TimeoutError("API timed out")

    monkeypatch.setattr(release_ci, "urlopen", unavailable)
    monkeypatch.setattr(release_ci, "sleep", lambda _: None, raising=False)
    assert release_ci.main(REPO, SHA) == 1
    assert len(attempts) == 2
    assert f"Release CI check failed for {SHA}" in capsys.readouterr().err


@pytest.mark.parametrize("kind", ["timeout", "wrapped timeout", "short read", "gateway error", "denied"])
@pytest.mark.parametrize("conclusion", ["success", "failure"])
def test_only_transient_metadata_failures_are_retried(monkeypatch, kind, conclusion):
    attempts = []
    delays = []

    def get(request, *, timeout):
        attempts.append(request.full_url)
        if len(attempts) == 1:
            if kind == "timeout":
                raise TimeoutError("API timed out")
            if kind == "wrapped timeout":
                raise URLError(TimeoutError("API timed out"))
            if kind == "short read":
                return short_response()
            status = 502 if kind == "gateway error" else 403
            raise HTTPError(request.full_url, status, "fixture HTTP error", {}, io.BytesIO())
        return io.BytesIO(json.dumps({"total_count": 1, "workflow_runs": [run(conclusion=conclusion)]}).encode())

    monkeypatch.setattr(release_ci, "urlopen", get)
    monkeypatch.setattr(release_ci, "sleep", delays.append, raising=False)

    assert release_ci.main(REPO, SHA) == int(kind == "denied" or conclusion != "success")
    if kind == "denied":
        assert len(attempts) == 1 and delays == []
    else:
        assert attempts == [attempts[0], attempts[0]] and delays == [1]


def test_release_checks_ci_before_any_packaging_job():
    workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text()
    version = workflow.split("\n  version:\n", 1)[1].split("\n  dmg:\n", 1)[0]
    assert 'python3 scripts/ci/release_ci.py "$(git rev-parse HEAD)"' in version
    for name in ("dmg", "appimage", "msi"):
        job = workflow.split(f"\n  {name}:\n", 1)[1].split("\n\n", 1)[0]
        assert "\n    needs: version\n" in job
