"""On-device speech-to-text: catalog and install, offline."""

import ast
import asyncio
import hashlib
import os
import re
import subprocess
import tomllib
from pathlib import Path

import httpx
import pytest

from freefall.audio import local_speech
from freefall.audio.stt import make_stt
from freefall.cli import main
from freefall.config import Config

SPEC = "whisper:small"


@pytest.fixture
def files(monkeypatch, tmp_path):
    data = {"a.onnx": b"a" * 5000, "vocab.txt": b"b" * 10}
    remote = {"a.onnx": "onnx/a.onnx", "vocab.txt": "vocab.txt"}
    files = {n: (remote[n], len(d), hashlib.sha256(d).hexdigest()) for n, d in data.items()}
    monkeypatch.setitem(
        local_speech.MODELS, SPEC, local_speech.LocalModel("tiny", "org/tiny", "abc123", files, "whisper", "int8")
    )
    monkeypatch.setattr(local_speech, "other_copies", lambda: [])
    monkeypatch.setenv("FREEFALL_MODELS_DIR", str(tmp_path / "models"))
    return data


def web(data, seen=None):
    def handler(request):
        name = request.url.path.rsplit("/", 1)[-1]
        if seen is not None:
            seen.append(str(request.url))
        return httpx.Response(200, content=data[name]) if name in data else httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_install_downloads_a_pinned_revision_and_reports_progress(files):
    seen, steps = [], []
    assert not local_speech.installed(SPEC)
    folder = local_speech.install(SPEC, steps.append, http=web(files, seen))
    assert local_speech.installed(SPEC) and (folder / "a.onnx").read_bytes() == files["a.onnx"]
    assert all(u.startswith("https://huggingface.co/org/tiny/resolve/abc123/") for u in seen)
    assert steps == sorted(steps) and steps[-1] == 1.0
    local_speech.remove(SPEC)
    assert not local_speech.installed(SPEC)


def test_overlapping_speech_installs_keep_each_download_intact(files):
    second_folder = None

    def progress(_):
        nonlocal second_folder
        if second_folder is None:
            # Pause the first write while the other installer completes.
            with web(files) as other_client:
                second_folder = local_speech.install(SPEC, http=other_client)

    with web(files) as client:
        folder = local_speech.install(SPEC, progress, http=client)

    assert folder == second_folder
    assert all((folder / name).read_bytes() == data for name, data in files.items())
    assert not list(folder.glob("*.part"))


def test_a_wrong_or_failed_download_never_looks_installed(files):
    with pytest.raises(local_speech.LocalSpeechError, match="not the expected"):
        local_speech.install(SPEC, http=web({**files, "a.onnx": b"x" * 5000}))
    with pytest.raises(local_speech.LocalSpeechError, match="Download failed"):
        local_speech.install(SPEC, http=web({"a.onnx": files["a.onnx"]}))
    assert not local_speech.installed(SPEC) and not list(local_speech.model_dir(SPEC).glob("*.part"))


def test_install_reuses_a_verified_copy(files, tmp_path):
    other = tmp_path / "other"
    (other / "tiny/onnx").mkdir(parents=True)
    (other / "tiny/onnx/a.onnx").write_bytes(files["a.onnx"])
    (other / "tiny/vocab.txt").write_bytes(b"z" * 10)  # right size, wrong content
    seen = []
    local_speech.install(SPEC, copies=[other], http=web(files, seen))
    assert local_speech.installed(SPEC) and [u.rsplit("/", 1)[-1] for u in seen] == ["vocab.txt"]


def test_install_downloads_when_an_optional_local_copy_cannot_be_read(files, tmp_path, monkeypatch):
    other = tmp_path / "other"
    locked = other / "tiny/onnx/a.onnx"
    locked.parent.mkdir(parents=True)
    locked.write_bytes(files["a.onnx"])
    (other / "tiny/vocab.txt").write_bytes(files["vocab.txt"])
    old_open = Path.open

    def open_path(path, *args, **kwargs):
        if path == locked:
            raise PermissionError("unreadable copy")
        return old_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", open_path)
    seen = []
    with web(files, seen) as client:
        local_speech.install(SPEC, copies=[other], http=client)

    assert local_speech.installed(SPEC)
    assert [url.rsplit("/", 1)[-1] for url in seen] == ["a.onnx"]
    assert not list(local_speech.model_dir(SPEC).glob("*.part"))


def test_speech_model_command(files, monkeypatch, capsys):
    monkeypatch.setattr(local_speech, "python_supported", lambda: True)
    monkeypatch.setattr(local_speech, "runtime_available", lambda: True)
    assert main(["speech-model", "status"]) == 0
    out = capsys.readouterr().out
    assert f"{SPEC} missing\n" in out and "needs-runtime" not in out
    monkeypatch.setattr(local_speech, "installed", lambda spec: True)
    monkeypatch.setattr(local_speech, "runtime_available", lambda: False)
    assert main(["speech-model", "status"]) == 0
    out = capsys.readouterr().out  # a model without the extra cannot run, so it is offered again
    assert out.startswith("needs-runtime\n") and f"{SPEC} missing\n" in out
    monkeypatch.setattr(local_speech, "python_supported", lambda: False)
    assert main(["speech-model", "status"]) == 0 and capsys.readouterr().out == "unavailable\n"
    assert (
        main(["speech-model", "install", SPEC]) == 1
        and "error On-device speech needs Python 3.12" in capsys.readouterr().out
    )


@pytest.fixture
def no_extra(monkeypatch):
    """A brain without the local-stt extra. Any attempt to install Python
    packages at runtime fails the test: the extra ships with the brain."""
    monkeypatch.setattr(local_speech, "python_supported", lambda: True)
    monkeypatch.setattr(local_speech, "runtime_available", lambda: False)
    for module, name in (
        (subprocess, "run"),
        (subprocess, "Popen"),
        (subprocess, "call"),
        (subprocess, "check_call"),
        (subprocess, "check_output"),
        (os, "system"),
        (asyncio, "create_subprocess_exec"),
        (asyncio, "create_subprocess_shell"),
    ):
        monkeypatch.setattr(module, name, lambda *a, _n=name, **k: pytest.fail(f"{_n} ran {a[:1]!r} at runtime"))


def test_without_the_extra_install_says_so_and_installs_nothing(files, no_extra, monkeypatch, capsys):
    monkeypatch.setattr(local_speech, "install", lambda *a: pytest.fail("downloaded a model that cannot run"))
    assert main(["speech-model", "install", SPEC]) == 1
    out = capsys.readouterr().out
    assert out.startswith("error On-device speech is not part of this brain") and "make app" in out


def test_nothing_installs_python_packages_at_runtime():
    for name in ("install_runtime", "runtime_pins", "_installer"):
        assert not hasattr(local_speech, name), name


# An installer in an argv list ("pip", "-m", "ensurepip", "uv") or a shell
# command line that starts with one. Hints such as "... needs pip install ..."
# in an error message are words in a sentence and do not match.
INSTALLER_ARG = {"pip", "pip3", "uv", "ensurepip", "get-pip.py"}
INSTALLER_SHELL = re.compile(r"^\s*(\S*/)?(pip3?|uv|python3?\s+-m\s+(pip|ensurepip))(\s|$)")


def installer_uses(source: str) -> list[str]:
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import | ast.ImportFrom):
            names = [a.name for a in node.names] + [getattr(node, "module", None) or ""]
            found += [f"import {n}" for n in names if n.split(".")[0] in {"pip", "ensurepip"}]
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if node.value in INSTALLER_ARG or INSTALLER_SHELL.match(node.value):
                found.append(repr(node.value))
    return found


def test_the_guard_catches_an_installer_in_code_and_skips_hints():
    assert installer_uses('subprocess.run([sys.executable, "-m", "pip", "install", "x"])') == ["'pip'"]
    assert installer_uses('os.system("uv pip install x")') == ["'uv pip install x'"]
    assert installer_uses("import ensurepip") == ["import ensurepip"]
    assert installer_uses('raise RuntimeError("needs the extra: pip install x")') == []


def test_no_brain_code_runs_an_installer():
    # The brain ships its extras; no code path may install packages at
    # runtime, whatever it would call (subprocess, os.system, asyncio).
    src = Path(__file__).parents[1] / "src"
    hits = [
        f"{p.relative_to(src)}: {u}"
        for p in sorted(src.rglob("*.py"))
        for u in installer_uses(p.read_text(encoding="utf-8"))
    ]
    assert hits == []


def test_a_missing_extra_is_explained(files, no_extra, capsys):
    with pytest.raises(local_speech.LocalSpeechError, match="not part of this brain .the local-stt extra."):
        local_speech._run(SPEC, b"")
    assert main(["run", "--voice-file", "x.wav", "--stt", SPEC, "--provider", "fake:demo"]) == 2


def test_the_extra_stays_out_of_the_default_install():
    project = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    extra = {p.split("==")[0] for p in project["optional-dependencies"]["local-stt"]}
    assert {"onnx-asr", "onnxruntime", "numpy"} <= extra
    assert not extra & {p.split("==")[0] for p in project["dependencies"]}


def test_local_speech_needs_no_key():
    from freefall.cli import serve_notes

    cfg = Config(provider="fake:demo", decider="local", stt="parakeet:v3")
    assert serve_notes(cfg) == [] and cfg.stt == "parakeet:v3"


def test_the_catalog_is_pinned_and_each_spec_makes_a_recognizer():
    for spec, m in local_speech.MODELS.items():
        assert len(m.revision) == 40 and all(len(sha) == 64 and size > 0 for _, size, sha in m.files.values())
        assert make_stt(spec, Config()).name == spec
    assert len({m.folder for m in local_speech.MODELS.values()}) == len(local_speech.MODELS)


def test_language_follows_the_user(monkeypatch):
    monkeypatch.setenv("FREEFALL_SPEECH_LANGUAGE", "fr-FR")
    assert local_speech.language(("en", "de", "es", "fr")) == "fr"


def test_language_handles_windows_crt_locale_names(monkeypatch):
    import locale

    monkeypatch.delenv("FREEFALL_SPEECH_LANGUAGE", raising=False)
    monkeypatch.delenv("LANG", raising=False)
    monkeypatch.setattr(local_speech.sys, "platform", "win32")
    monkeypatch.setattr(locale, "getlocale", lambda: ("Chinese (Simplified)_China", "936"))
    assert local_speech.language(("en", "zh", "fr")) == "zh"
    monkeypatch.setattr(locale, "getlocale", lambda: ("German_Germany", "1252"))
    assert local_speech.language(("en", "de", "es", "fr")) == "de"


@pytest.mark.parametrize("status", [404, 410])
def test_missing_upstream_model_files_report_not_found_not_connection(files, status):
    # Public #2059: a 404/410 from Hugging Face means the pinned revision is
    # gone upstream, not that the user's connection dropped.
    client = httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(status)))
    with pytest.raises(local_speech.LocalSpeechError, match="not found upstream") as exc_info:
        local_speech.install(SPEC, http=client)
    assert "Check your connection" not in str(exc_info.value)


def test_transient_http_error_still_suggests_checking_connection(files):
    client = httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(503)))
    with pytest.raises(local_speech.LocalSpeechError, match="HTTP 503.*Check your connection"):
        local_speech.install(SPEC, http=client)


def test_import_from_flat_and_nested_folder_verifies_sha256(files, tmp_path):
    # Flat directory with saved filenames.
    flat = tmp_path / "flat_model"
    flat.mkdir()
    for name, data in files.items():
        (flat / name).write_bytes(data)
    steps = []
    folder = local_speech.import_model(SPEC, flat, steps.append)
    assert local_speech.installed(SPEC)
    assert all((folder / n).read_bytes() == d for n, d in files.items())
    assert steps == sorted(steps) and steps[-1] == 1.0
    local_speech.remove(SPEC)

    # HuggingFace-style nested directory (parent/tiny/onnx/a.onnx).
    nested = tmp_path / "hf_dump"
    (nested / "tiny/onnx").mkdir(parents=True)
    (nested / "tiny/onnx/a.onnx").write_bytes(files["a.onnx"])
    (nested / "tiny/vocab.txt").write_bytes(files["vocab.txt"])
    local_speech.import_model(SPEC, nested)
    assert local_speech.installed(SPEC)


def test_import_from_zip_verifies_sha256_and_rejects_traversal_or_bomb(files, tmp_path):
    import zipfile

    # Wrapped zip archive succeeds.
    good_zip = tmp_path / "good.zip"
    with zipfile.ZipFile(good_zip, "w") as zf:
        zf.writestr("wrapper/onnx/a.onnx", files["a.onnx"])
        zf.writestr("wrapper/vocab.txt", files["vocab.txt"])
    local_speech.import_model(SPEC, good_zip)
    assert local_speech.installed(SPEC)
    local_speech.remove(SPEC)

    # Traversal entry is ignored, causing missing file error.
    evil_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil_zip, "w") as zf:
        zf.writestr("../a.onnx", files["a.onnx"])
        zf.writestr("vocab.txt", files["vocab.txt"])
    with pytest.raises(local_speech.LocalSpeechError, match="Missing required model file"):
        local_speech.import_model(SPEC, evil_zip)
    assert not local_speech.installed(SPEC)

    # Oversized zip entry fails size cap cleanly.
    bomb_zip = tmp_path / "bomb.zip"
    with zipfile.ZipFile(bomb_zip, "w") as zf:
        zf.writestr("a.onnx", b"a" * 6000)
        zf.writestr("vocab.txt", files["vocab.txt"])
    with pytest.raises(local_speech.LocalSpeechError, match="larger than expected"):
        local_speech.import_model(SPEC, bomb_zip)
    assert not local_speech.installed(SPEC) and not list(local_speech.model_dir(SPEC).glob("*.part"))

    # Unix symlink entries inside a zip archive are skipped so they cannot impersonate weights.
    sym_zip = tmp_path / "symlink.zip"
    with zipfile.ZipFile(sym_zip, "w") as zf:
        info = zipfile.ZipInfo("a.onnx")
        info.external_attr = (0o120777) << 16
        zf.writestr(info, "/etc/passwd")
        zf.writestr("vocab.txt", files["vocab.txt"])
    with pytest.raises(local_speech.LocalSpeechError, match="Missing required model file"):
        local_speech.import_model(SPEC, sym_zip)
    assert not local_speech.installed(SPEC) and not list(local_speech.model_dir(SPEC).glob("*.part"))


def test_import_failure_is_transactional_on_sha256_mismatch(files, tmp_path):
    # Pre-install a valid model first.
    good = tmp_path / "good"
    good.mkdir()
    for name, data in files.items():
        (good / name).write_bytes(data)
    local_speech.import_model(SPEC, good)
    assert local_speech.installed(SPEC)

    # Now attempt an import where a.onnx is valid but vocab.txt has wrong SHA-256.
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "a.onnx").write_bytes(files["a.onnx"])
    (bad / "vocab.txt").write_bytes(b"z" * len(files["vocab.txt"]))
    with pytest.raises(local_speech.LocalSpeechError, match="SHA-256 mismatch for vocab.txt"):
        local_speech.import_model(SPEC, bad)

    # Existing valid install remains intact and no .part files remain.
    assert local_speech.installed(SPEC)
    assert (local_speech.model_dir(SPEC) / "vocab.txt").read_bytes() == files["vocab.txt"]
    assert not list(local_speech.model_dir(SPEC).glob("*.part"))


def test_speech_model_import_cli(files, tmp_path, monkeypatch, capsys):
    src = tmp_path / "src"
    src.mkdir()
    for name, data in files.items():
        (src / name).write_bytes(data)
    monkeypatch.setattr(local_speech, "python_supported", lambda: True)
    monkeypatch.setattr(local_speech, "runtime_available", lambda: True)

    assert main(["speech-model", "import", SPEC]) == 1
    assert "error Provide --from PATH" in capsys.readouterr().out

    assert main(["speech-model", "import", SPEC, "--from", str(src)]) == 0
    out = capsys.readouterr().out
    assert "ready\n" in out and local_speech.installed(SPEC)


def test_speech_model_import_cli_without_extra_refuses(files, tmp_path, no_extra, capsys):
    src = tmp_path / "src"
    src.mkdir()
    for name, data in files.items():
        (src / name).write_bytes(data)
    assert main(["speech-model", "import", SPEC, "--from", str(src)]) == 1
    out = capsys.readouterr().out
    assert out.startswith("error On-device speech is not part of this brain")
