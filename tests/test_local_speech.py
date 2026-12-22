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


def test_install_falls_back_to_china_mirror_and_sticks_to_it(files, monkeypatch):
    monkeypatch.delenv("HF_ENDPOINT", raising=False)
    seen, steps = [], []

    def handler(request):
        seen.append(str(request.url))
        if request.url.host == "huggingface.co":
            raise httpx.ConnectTimeout("official hub blocked")
        name = request.url.path.rsplit("/", 1)[-1]
        return httpx.Response(200, content=files[name])

    client = httpx.Client(transport=httpx.MockTransport(handler))
    folder = local_speech.install(SPEC, steps.append, http=client)
    assert local_speech.installed(SPEC)
    assert (folder / "a.onnx").read_bytes() == files["a.onnx"]
    # Official tried once on file 1 -> fell back to China mirror -> file 2 went straight to China mirror.
    assert seen == [
        "https://huggingface.co/org/tiny/resolve/abc123/onnx/a.onnx",
        "https://hf-mirror.com/org/tiny/resolve/abc123/onnx/a.onnx",
        "https://hf-mirror.com/org/tiny/resolve/abc123/vocab.txt",
    ]
    assert steps == sorted(steps) and steps[-1] == 1.0


def test_install_falls_back_to_china_mirror_on_corrupt_or_503_official(files, monkeypatch):
    monkeypatch.delenv("HF_ENDPOINT", raising=False)
    seen = []

    def handler_503(request):
        seen.append(str(request.url))
        if request.url.host == "huggingface.co":
            return httpx.Response(503)
        name = request.url.path.rsplit("/", 1)[-1]
        return httpx.Response(200, content=files[name])

    local_speech.install(SPEC, http=httpx.Client(transport=httpx.MockTransport(handler_503)))
    assert local_speech.installed(SPEC)
    assert seen[0].startswith("https://huggingface.co/") and seen[1].startswith("https://hf-mirror.com/")
    local_speech.remove(SPEC)

    # Corrupted bytes from official fail SHA-256 and automatically recover from China mirror.
    steps = []

    def handler_corrupt(request):
        name = request.url.path.rsplit("/", 1)[-1]
        if request.url.host == "huggingface.co":
            return httpx.Response(200, content=b"x" * len(files[name]))
        return httpx.Response(200, content=files[name])

    local_speech.install(SPEC, steps.append, http=httpx.Client(transport=httpx.MockTransport(handler_corrupt)))
    assert local_speech.installed(SPEC)
    assert steps == sorted(steps) and steps[-1] == 1.0


def test_hf_endpoint_override_is_validated_and_ordered(monkeypatch):
    monkeypatch.delenv("HF_ENDPOINT", raising=False)
    assert local_speech.download_bases() == [local_speech.HF_OFFICIAL, local_speech.HF_MIRROR_CN]

    monkeypatch.setenv("HF_ENDPOINT", "https://example.org/")
    assert local_speech.download_bases() == [
        "https://example.org",
        local_speech.HF_OFFICIAL,
        local_speech.HF_MIRROR_CN,
    ]

    # Loopback HTTP allowed for local mirror/test servers; remote cleartext HTTP or credentials ignored.
    monkeypatch.setenv("HF_ENDPOINT", "http://127.0.0.1:8080/")
    assert local_speech.download_bases()[0] == "http://127.0.0.1:8080"

    for bad in ("http://example.org", "https://user:pass@example.org", "https://example.org?x=1"):
        monkeypatch.setenv("HF_ENDPOINT", bad)
        assert local_speech.download_bases() == [local_speech.HF_OFFICIAL, local_speech.HF_MIRROR_CN]


def test_freedive_catalog_additions_and_whisper_alias():
    from freefall.audio.stt import voice_stays_local
    from freefall.cli import build_parser, serve_notes

    for spec in ("whisper:medium", "qwen3-asr:0.6b", "qwen3-asr:1.7b"):
        assert spec in local_speech.MODELS
        assert local_speech.is_local(spec)
        assert voice_stays_local(Config(stt=spec))
        cfg = Config(provider="fake:demo", decider="local", stt=spec)
        assert serve_notes(cfg) == [] and cfg.stt == spec
        parsed = build_parser().parse_args(["speech-model", "install", spec])
        assert parsed.model == spec

    # Alias whisper:large-v3-turbo maps cleanly to whisper:turbo everywhere.
    assert local_speech.canonical_spec("whisper:large-v3-turbo") == "whisper:turbo"
    assert local_speech.is_local("whisper:large-v3-turbo")
    assert voice_stays_local(Config(stt="whisper:large-v3-turbo"))
    assert make_stt("whisper:large-v3-turbo", Config()).name == "whisper:turbo"
    assert build_parser().parse_args(["speech-model", "install", "whisper:large-v3-turbo"]).model == (
        "whisper:large-v3-turbo"
    )


def test_qwen3_asr_problem_and_worker_extract_text(monkeypatch, tmp_path):
    from freefall.audio import qwen_asr_worker

    monkeypatch.setenv("FREEFALL_MODELS_DIR", str(tmp_path / "models"))
    monkeypatch.setattr(local_speech, "find_qwen_asr_python", lambda: None)

    assert "not downloaded" in (local_speech.problem("qwen3-asr:0.6b") or "")
    monkeypatch.setattr(local_speech, "installed", lambda spec: spec == "qwen3-asr:0.6b")
    assert "torch and qwen-asr" in (local_speech.problem("qwen3-asr:0.6b") or "")

    monkeypatch.setattr(local_speech, "find_qwen_asr_python", lambda: "/usr/bin/python3")
    assert local_speech.problem("qwen3-asr:0.6b") is None

    # Verify worker text extraction handles string, list of objects, dicts, and empty results.
    class Seg:
        def __init__(self, text):
            self.text = text

    assert qwen_asr_worker._extract_text([Seg("打开"), Seg("记事本")]) == "打开 记事本"
    assert qwen_asr_worker._extract_text({"text": "  hello world  "}) == "hello world"
    assert qwen_asr_worker._extract_text(" plain ") == "plain"
    assert qwen_asr_worker._extract_text([]) == ""


def test_windows_built_in_speech_offline(monkeypatch):
    from types import SimpleNamespace

    from freefall.audio import stt as stt_mod
    from freefall.cli import serve_notes, voice_check

    cfg = Config(provider="fake:demo", decider="local", stt="windows:zh-CN")
    assert stt_mod.voice_stays_local(cfg)
    assert stt_mod.is_windows_speech("windows:zh-CN")
    rec = make_stt("windows:zh-CN", cfg)
    assert rec.name == "windows:zh-CN" and not stt_mod.missing_key(rec)
    assert make_stt("windows:auto", Config(stt_language="zh")).name == "windows:zh-CN"
    assert make_stt("windows", Config()).name == "windows:auto"
    notes = serve_notes(cfg)
    assert len(notes) == 1 and "Windows built-in offline recognition" in notes[0]

    # Reject command-injection / invalid locale strings.
    with pytest.raises(ValueError, match="invalid Windows speech locale"):
        make_stt("windows:zh-CN; calc.exe", cfg)

    # Non-Windows host refuses execution cleanly.
    monkeypatch.setattr(stt_mod.sys, "platform", "darwin")
    with pytest.raises(RuntimeError, match="only available on Windows"):
        asyncio.run(rec.transcribe(b"\x01\x00" * 1600, 16000))
    line, fix = voice_check(cfg)
    assert "unavailable on this OS" in line and fix is not None

    # Mocked Windows subprocess passes wav path & locale via env vars (never interpolated) and cleans up temp wav.
    captured = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["env"] = kwargs["env"]
        wav_path = Path(kwargs["env"]["FREEFALL_WIN_STT_WAV"])
        assert wav_path.is_file() and wav_path.read_bytes().startswith(b"RIFF")
        return SimpleNamespace(returncode=0, stdout="打开浏览器\n", stderr="")

    monkeypatch.setattr(stt_mod.sys, "platform", "win32")
    monkeypatch.setattr(stt_mod.subprocess, "run", fake_run)
    text = asyncio.run(rec.transcribe(b"\x01\x00" * 2400, 24000))
    assert text == "打开浏览器"
    assert captured["env"]["FREEFALL_WIN_STT_LOCALE"] == "zh-CN"
    assert not Path(captured["env"]["FREEFALL_WIN_STT_WAV"]).exists()

    # Missing Windows speech pack yields an actionable message.
    monkeypatch.setattr(
        stt_mod.subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(returncode=3, stdout="", stderr="NO_RECOGNIZER:en-US"),
    )
    with pytest.raises(local_speech.LocalSpeechError, match="speech pack for zh-CN is not installed.*en-US"):
        asyncio.run(rec.transcribe(b"\x01\x00" * 1600, 16000))

    # Very short clip (< 0.1 s) returns empty without spawning PowerShell.
    monkeypatch.setattr(stt_mod.subprocess, "run", lambda *a, **k: pytest.fail("should not spawn PowerShell"))
    assert asyncio.run(rec.transcribe(b"\x01\x00" * 100, 16000)) == ""


def test_round1_to_round4_hardening(files, monkeypatch, tmp_path):
    import sys

    from freefall.audio import early

    # Round 1: invalid HF_ENDPOINT port rejected; cleartext downgrade redirect refused;
    # Content-Length mismatch immediately falls back to mirror; progress stays < 1.0 until verified commit;
    # orphaned .pid<dead>.part files are cleaned up while live-PID .part files remain untouched.
    monkeypatch.setenv("HF_ENDPOINT", "https://example.org:99999")
    assert local_speech.download_bases() == [local_speech.HF_OFFICIAL, local_speech.HF_MIRROR_CN]
    monkeypatch.delenv("HF_ENDPOINT", raising=False)

    downgrade = httpx.Response(
        302,
        headers={"location": "http://example.org/evil.bin"},
        request=httpx.Request("GET", "https://huggingface.co/org/tiny/resolve/abc123/vocab.txt"),
    )
    with pytest.raises(httpx.UnsupportedProtocol, match="cleartext HTTP downgrade"):
        local_speech._verify_download_redirect(downgrade)

    folder = local_speech.model_dir(SPEC)
    folder.mkdir(parents=True, exist_ok=True)
    dead_part = folder / "a.onnx.pid99999999.dead.part"
    live_part = folder / f"a.onnx.pid{os.getpid()}.live.part"
    dead_part.write_bytes(b"stale")
    live_part.write_bytes(b"active")

    seen_progress = []
    official_body_read = False

    def handler_cl_mismatch(request):
        nonlocal official_body_read
        name = request.url.path.rsplit("/", 1)[-1]
        if request.url.host == "huggingface.co":
            # Wrong Content-Length (e.g. captive portal HTML) triggers instant mirror fallback.
            return httpx.Response(200, headers={"content-length": "9999999"}, content=b"<html>login</html>")
        return httpx.Response(200, content=files[name])

    local_speech.install(
        SPEC,
        seen_progress.append,
        http=httpx.Client(transport=httpx.MockTransport(handler_cl_mismatch)),
    )
    assert not official_body_read
    assert not dead_part.exists() and live_part.exists()
    live_part.unlink()
    assert seen_progress == sorted(seen_progress) and seen_progress[-1] == 1.0

    # Round 3: preload catches load failures and forwards them to on_problem instead of crashing thread;
    # early_enabled auto-disables speculative passes for Windows PowerShell and Qwen3-ASR.
    problems = []
    monkeypatch.setattr(local_speech, "problem", lambda _: None)
    monkeypatch.setattr(
        local_speech, "_run", lambda *a, **k: (_ for _ in ()).throw(local_speech.LocalSpeechError("corrupt onnx"))
    )
    local_speech.preload(SPEC, on_problem=problems.append)
    # Wait briefly for daemon preload thread to report via on_problem.
    import time

    for _ in range(50):
        if problems:
            break
        time.sleep(0.01)
    assert problems == ["corrupt onnx"]

    assert early.early_enabled(Config(stt="whisper:medium", stt_early="auto")) is True
    assert early.early_enabled(Config(stt="windows:zh-CN", stt_early="auto")) is False
    assert early.early_enabled(Config(stt="qwen3-asr:0.6b", stt_early="auto")) is False
    assert early.early_enabled(Config(stt="windows:zh-CN", stt_early="on")) is True

    # Round 4: sanitized_subprocess_env scrubs API keys/tokens and forces PYTHONUTF8=1.
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret-value")
    monkeypatch.setenv("CUSTOM_OPENAPI_KEY", "sk-custom-value")
    monkeypatch.setenv("FREEFALL_OWNER_TOKEN", "deadbeef")
    monkeypatch.setenv("FREEFALL_APP_KEYS", "MY_CUSTOM_SECRET")
    monkeypatch.setenv("MY_CUSTOM_SECRET", "top-secret")
    env = local_speech.sanitized_subprocess_env()
    for secret in (
        "OPENAI_API_KEY",
        "CUSTOM_OPENAPI_KEY",
        "FREEFALL_OWNER_TOKEN",
        "FREEFALL_APP_KEYS",
        "MY_CUSTOM_SECRET",
    ):
        assert secret not in env
    assert env["PYTHONUTF8"] == "1"

    # Round 4: Qwen3ASRModelRunner handles heavy stderr output without deadlocking, transcribes via JSONL, and enforces timeouts.
    fake_worker = tmp_path / "fake_qwen_worker.py"
    fake_worker.write_text(
        "import json, sys\n"
        "for line in sys.stdin:\n"
        "    req = json.loads(line)\n"
        "    sys.stderr.write('warn ' * 2000 + '\\n')\n"
        "    sys.stderr.flush()\n"
        "    if req['cmd'] == 'load':\n"
        "        print(json.dumps({'ok': True}), flush=True)\n"
        "    elif req['cmd'] == 'transcribe':\n"
        "        print(json.dumps({'ok': True, 'text': '你好世界'}), flush=True)\n"
        "    elif req['cmd'] == 'quit':\n"
        "        print(json.dumps({'ok': True}), flush=True)\n"
        "        break\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(local_speech, "find_qwen_asr_python", lambda: sys.executable)
    monkeypatch.setattr(local_speech.Qwen3ASRModelRunner, "_worker_script", lambda self: fake_worker)
    runner = local_speech.Qwen3ASRModelRunner("qwen3-asr:0.6b")
    try:
        assert runner.transcribe(b"\x01\x00" * 3200, 16000, "zh") == "你好世界"
        assert runner.transcribe(b"\x01\x00" * 100, 16000, "zh") == ""
    finally:
        runner.close()

    # Round 4: wedged Qwen3-ASR worker hits timeout, kills child, and raises LocalSpeechError.
    hang_worker = tmp_path / "hang_qwen_worker.py"
    hang_worker.write_text("import time\ntime.sleep(30)\n", encoding="utf-8")
    monkeypatch.setattr(local_speech.Qwen3ASRModelRunner, "_worker_script", lambda self: hang_worker)
    monkeypatch.setattr(local_speech.Qwen3ASRModelRunner, "LOAD_TIMEOUT_S", 0.2)
    with pytest.raises(local_speech.LocalSpeechError, match="timed out"):
        local_speech.Qwen3ASRModelRunner("qwen3-asr:0.6b")


def test_qwen_asr_venv_readiness_status_and_setup_script(files, monkeypatch, tmp_path, capsys):
    # Partial venv without ready marker or torch+qwen_asr must NOT report ready.
    monkeypatch.delenv("FREEFALL_QWEN_ASR_PYTHON", raising=False)
    monkeypatch.setattr(local_speech.importlib.util, "find_spec", lambda _: None)
    venv_root = tmp_path / "qwen-asr-venv"
    venv_py = venv_root / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    venv_py.parent.mkdir(parents=True)
    venv_py.write_bytes(b"")
    site_pkgs = venv_root / ("Lib/site-packages" if os.name == "nt" else "lib/python3.12/site-packages")
    site_pkgs.mkdir(parents=True)
    assert local_speech.find_qwen_asr_python() is None

    # Installing torch alone is still incomplete.
    (site_pkgs / "torch").mkdir()
    assert local_speech.find_qwen_asr_python() is None

    # Installing both torch and qwen_asr marks the isolated venv ready.
    (site_pkgs / "qwen_asr").mkdir()
    assert local_speech.find_qwen_asr_python() == str(venv_py)

    # Ready marker alone also works when site-packages exists (e.g. editable install).
    (site_pkgs / "qwen_asr").rmdir()
    assert local_speech.find_qwen_asr_python() is None
    (venv_root / local_speech.QWEN_ASR_READY_MARKER).write_text("torch=2.6.0 cuda=False\n", encoding="ascii")
    assert local_speech.find_qwen_asr_python() == str(venv_py)

    # `speech-model status` reports `qwen-asr-runtime ready|missing`.
    monkeypatch.setattr(local_speech, "python_supported", lambda: True)
    monkeypatch.setattr(local_speech, "runtime_available", lambda: True)
    assert main(["speech-model", "status"]) == 0
    assert "qwen-asr-runtime ready\n" in capsys.readouterr().out

    (venv_root / local_speech.QWEN_ASR_READY_MARKER).unlink()
    assert main(["speech-model", "status"]) == 0
    assert "qwen-asr-runtime missing\n" in capsys.readouterr().out

    # Setup script exists, is pure ASCII (PowerShell 5.1 safe), defaults to China mirrors first
    # with HTTPS-only official fallback, auto-detects local PSF-signed Python 3.13 installers,
    # and aborts stalled downloads via curl --speed-limit.
    script = Path(__file__).parents[1] / "scripts" / "setup-qwen-asr.ps1"
    raw = script.read_text(encoding="ascii")
    assert "https://download.pytorch.org/whl/" in raw
    assert "https://mirror.nju.edu.cn/pytorch/whl/" in raw
    assert "https://mirrors.aliyun.com/pytorch-wheels/" in raw
    assert "https://pypi.org/simple" in raw
    assert "https://repo.huaweicloud.com/repository/pypi/simple" in raw
    assert "https://mirror.nju.edu.cn/pypi/web/simple" in raw
    assert "https://pypi.tuna.tsinghua.edu.cn/simple" in raw
    assert "--prefer-binary" in raw
    assert "https://www.python.org/ftp/python/" in raw
    assert "https://mirrors.huaweicloud.com/python/" in raw
    assert "https://registry.npmmirror.com/-/binary/python/" in raw
    assert "https://mirror.nju.edu.cn/github-release/astral-sh/python-build-standalone/" in raw
    assert "UV_PYTHON_INSTALL_MIRROR" in raw
    assert "Get-AuthenticodeSignature" in raw
    assert "Python Software Foundation" in raw
    assert "Find-LocalPythonInstaller" in raw
    assert "Test-VerifiedPythonInstaller" in raw
    assert "Install-PortablePython313" in raw
    assert "Add-RegistryPythonCandidates" in raw
    assert "Get-FileHash" in raw
    assert "cu128" in raw
    assert '[string]$MirrorPreference = "china"' in raw
    assert '"--speed-limit"' in raw
    assert '"=https"' in raw
    assert "http://" not in raw
    assert local_speech.QWEN_ASR_READY_MARKER in raw
    # Execute the actual inline Python probe from Test-PythonCandidate to catch AttributeError/syntax regressions.
    import re
    import subprocess
    import sys

    m = re.search(r'\$code\s*=\s*"([^"]+)"', raw)
    assert m is not None
    probe_out = subprocess.check_output([sys.executable, "-c", m.group(1)], text=True).strip()
    parts = probe_out.split("|")
    assert (
        len(parts) == 5 and parts[1] in {"32", "64"} and parts[2] in {"0", "1"} and parts[3] in {"0", "1"} and parts[4]
    )

    # On unsupported brain Python (e.g. 3.14), default `status` stays exact "unavailable\n",
    # while `--all-runtimes` still exposes Qwen3-ASR models and runtime, and Qwen3-ASR install stays allowed.
    monkeypatch.setattr(local_speech, "python_supported", lambda: False)
    assert main(["speech-model", "status"]) == 0
    assert capsys.readouterr().out == "unavailable\n"
    assert main(["speech-model", "status", "--all-runtimes"]) == 0
    out_314 = capsys.readouterr().out
    assert out_314.startswith("unavailable\n")
    assert "qwen3-asr:0.6b missing\n" in out_314
    assert "qwen3-asr:1.7b missing\n" in out_314
    assert "qwen-asr-runtime missing\n" in out_314
    # ONNX install is still blocked on 3.14, while Qwen3-ASR weight install proceeds independently.
    assert main(["speech-model", "install", SPEC]) == 1
    assert "error On-device speech needs Python 3.12" in capsys.readouterr().out
    installed_qwen: list[str] = []
    monkeypatch.setattr(local_speech, "install", lambda s, progress=lambda _: None: installed_qwen.append(s))
    assert main(["speech-model", "install", "qwen3-asr:0.6b"]) == 0
    assert capsys.readouterr().out == "ready\n"
    assert installed_qwen == ["qwen3-asr:0.6b"]


class _ChunkStream(httpx.SyncByteStream):
    """Offline byte stream that yields chunks and optionally raises an error mid-transfer."""

    def __init__(self, chunks: list[bytes], error: Exception | None = None):
        self._chunks = chunks
        self._error = error

    def __iter__(self):
        yield from self._chunks
        if self._error is not None:
            raise self._error


def _parse_range_start(request: httpx.Request) -> int | None:
    raw = request.headers.get("range", "")
    if not raw.startswith("bytes=") or not raw.endswith("-"):
        return None
    return int(raw[len("bytes=") : -1])


def test_install_resumes_across_interrupted_runs_and_reports_partial_status(files, monkeypatch, capsys):
    monkeypatch.delenv("HF_ENDPOINT", raising=False)
    monkeypatch.setattr(local_speech, "python_supported", lambda: True)
    monkeypatch.setattr(local_speech, "runtime_available", lambda: True)

    # Run 1: official delivers 2000/5000 bytes of a.onnx then times out; subsequent Range attempts fail on all mirrors.
    run1_ranges: list[tuple[str, str | None]] = []
    sent_first_chunk = False

    def handler_run1(request):
        nonlocal sent_first_chunk
        run1_ranges.append((request.url.host, request.headers.get("range")))
        name = request.url.path.rsplit("/", 1)[-1]
        if name == "a.onnx" and not sent_first_chunk:
            sent_first_chunk = True
            return httpx.Response(
                200,
                headers={"content-length": str(len(files["a.onnx"]))},
                stream=_ChunkStream([files["a.onnx"][:2000]], httpx.ReadTimeout("stalled mid-stream")),
            )
        raise httpx.ReadTimeout("still offline")

    with pytest.raises(local_speech.LocalSpeechError, match="ReadTimeout.*Partial progress was saved"):
        local_speech.install(SPEC, http=httpx.Client(transport=httpx.MockTransport(handler_run1)))

    # Model is not installed yet, partial .resume file is preserved, and status emits `partial <spec> <frac>`.
    assert not local_speech.installed(SPEC)
    resumes = list(local_speech.model_dir(SPEC).glob("*.resume"))
    assert len(resumes) == 1 and resumes[0].stat().st_size == 2000
    assert 0.39 <= local_speech.partial_progress(SPEC) <= 0.41
    assert main(["speech-model", "status"]) == 0
    out = capsys.readouterr().out
    assert f"{SPEC} missing\n" in out
    assert f"partial {SPEC} 0.40\n" in out

    # Run 2: resumes directly from byte 2000 via HTTP Range + 206 Partial Content and finishes cleanly.
    run2_requests: list[tuple[str, str | None, str | None]] = []
    steps: list[float] = []

    def handler_run2(request):
        run2_requests.append(
            (
                request.url.path.rsplit("/", 1)[-1],
                request.headers.get("range"),
                request.headers.get("accept-encoding"),
            )
        )
        name = request.url.path.rsplit("/", 1)[-1]
        blob = files[name]
        start = _parse_range_start(request)
        if start is not None:
            part = blob[start:]
            return httpx.Response(
                206,
                headers={
                    "content-range": f"bytes {start}-{len(blob) - 1}/{len(blob)}",
                    "content-length": str(len(part)),
                },
                content=part,
            )
        return httpx.Response(200, content=blob)

    folder = local_speech.install(SPEC, steps.append, http=httpx.Client(transport=httpx.MockTransport(handler_run2)))
    assert local_speech.installed(SPEC)
    assert local_speech.partial_progress(SPEC) == 0.0
    assert (folder / "a.onnx").read_bytes() == files["a.onnx"]
    assert (folder / "vocab.txt").read_bytes() == files["vocab.txt"]
    assert not list(folder.glob("*.resume")) and not list(folder.glob("*.part"))
    assert run2_requests == [
        ("a.onnx", "bytes=2000-", "identity"),
        ("vocab.txt", None, "gzip, deflate"),
    ] or (run2_requests[0] == ("a.onnx", "bytes=2000-", "identity") and run2_requests[1][0] == "vocab.txt")
    assert steps == sorted(steps) and steps[0] >= 0.39 and steps[-1] == 1.0


def test_install_auto_continues_in_session_and_fails_over_mirror_from_offset(files, monkeypatch):
    monkeypatch.delenv("HF_ENDPOINT", raising=False)
    seen: list[tuple[str, str, str | None]] = []

    def handler(request):
        name = request.url.path.rsplit("/", 1)[-1]
        seen.append((request.url.host, name, request.headers.get("range")))
        blob = files[name]
        if name == "a.onnx":
            if request.url.host == "huggingface.co":
                if "range" not in request.headers:
                    # Stream first 1500 bytes, then drop TCP.
                    return httpx.Response(
                        200,
                        headers={"content-length": str(len(blob))},
                        stream=_ChunkStream([blob[:1500]], httpx.RemoteProtocolError("peer reset")),
                    )
                raise httpx.ConnectTimeout("official blocked after drop")
            # China mirror serves the remainder across two bounded 206 Range chunks.
            start = _parse_range_start(request)
            assert start is not None
            end = min(len(blob) - 1, start + 1999)
            chunk = blob[start : end + 1]
            return httpx.Response(
                206,
                headers={
                    "content-range": f"bytes {start}-{end}/{len(blob)}",
                    "content-length": str(len(chunk)),
                },
                content=chunk,
            )
        return httpx.Response(200, content=blob)

    steps: list[float] = []
    local_speech.install(SPEC, steps.append, http=httpx.Client(transport=httpx.MockTransport(handler)))
    assert local_speech.installed(SPEC)
    assert seen == [
        ("huggingface.co", "a.onnx", None),
        ("huggingface.co", "a.onnx", "bytes=1500-"),
        ("hf-mirror.com", "a.onnx", "bytes=1500-"),
        ("hf-mirror.com", "a.onnx", "bytes=3500-"),
        ("hf-mirror.com", "vocab.txt", None),
    ]
    assert steps == sorted(steps) and steps[-1] == 1.0
    assert not list(local_speech.model_dir(SPEC).glob("*.resume"))


def test_install_handles_200_ignore_range_416_corrupt_resume_and_bad_206(files, monkeypatch):
    monkeypatch.delenv("HF_ENDPOINT", raising=False)
    folder = local_speech.model_dir(SPEC)
    folder.mkdir(parents=True, exist_ok=True)
    a_sha = local_speech.MODELS[SPEC].files["a.onnx"][2]

    def seed_resume(data: bytes, tag: str = "prev") -> Path:
        p = folder / f"a.onnx.{a_sha[:12]}.pid99999999.{tag}.resume"
        p.write_bytes(data)
        return p

    # 1) Server ignores Range and returns 200 OK with full valid file -> succeeds and cleans up .resume.
    seed_resume(files["a.onnx"][:2000], "case1")
    local_speech.install(SPEC, http=web(files))
    assert local_speech.installed(SPEC) and not list(folder.glob("*.resume"))
    local_speech.remove(SPEC)

    # 2) Official returns 200 OK that aborts early (< existing 2000 bytes) -> keeps 2000-byte .resume for China mirror.
    folder.mkdir(parents=True, exist_ok=True)
    seed_resume(files["a.onnx"][:2000], "case2")
    mirror_ranges: list[str | None] = []

    def handler_200_abort(request):
        name = request.url.path.rsplit("/", 1)[-1]
        blob = files[name]
        if request.url.host == "huggingface.co":
            return httpx.Response(
                200,
                headers={"content-length": str(len(blob))},
                stream=_ChunkStream([blob[:500]], httpx.ReadError("reset")),
            )
        mirror_ranges.append(request.headers.get("range"))
        start = _parse_range_start(request)
        if start is not None:
            part = blob[start:]
            return httpx.Response(
                206,
                headers={
                    "content-range": f"bytes {start}-{len(blob) - 1}/{len(blob)}",
                    "content-length": str(len(part)),
                },
                content=part,
            )
        return httpx.Response(200, content=blob)

    local_speech.install(SPEC, http=httpx.Client(transport=httpx.MockTransport(handler_200_abort)))
    assert local_speech.installed(SPEC) and mirror_ranges[0] == "bytes=2000-"
    local_speech.remove(SPEC)

    # 3) HTTP 416 without conflicting total restarts cleanly from byte 0 on same mirror.
    folder.mkdir(parents=True, exist_ok=True)
    seed_resume(files["a.onnx"][:2000], "case3")
    seen_416: list[tuple[str, str | None]] = []

    def handler_416(request):
        name = request.url.path.rsplit("/", 1)[-1]
        seen_416.append((name, request.headers.get("range")))
        if name == "a.onnx" and "range" in request.headers:
            return httpx.Response(416)
        return httpx.Response(200, content=files[name])

    local_speech.install(SPEC, http=httpx.Client(transport=httpx.MockTransport(handler_416)))
    assert local_speech.installed(SPEC)
    assert seen_416 == [("a.onnx", "bytes=2000-"), ("a.onnx", None), ("vocab.txt", None)]
    local_speech.remove(SPEC)

    # 4) Corrupt .resume self-heals automatically on the same mirror when final SHA-256 mismatches.
    folder.mkdir(parents=True, exist_ok=True)
    seed_resume(b"z" * 2000, "case4")
    seen_heal: list[tuple[str, str, str | None]] = []

    def handler_heal(request):
        name = request.url.path.rsplit("/", 1)[-1]
        seen_heal.append((request.url.host, name, request.headers.get("range")))
        blob = files[name]
        start = _parse_range_start(request)
        if start is not None:
            part = blob[start:]
            return httpx.Response(
                206,
                headers={
                    "content-range": f"bytes {start}-{len(blob) - 1}/{len(blob)}",
                    "content-length": str(len(part)),
                },
                content=part,
            )
        return httpx.Response(200, content=blob)

    local_speech.install(SPEC, http=httpx.Client(transport=httpx.MockTransport(handler_heal)))
    assert local_speech.installed(SPEC)
    assert seen_heal == [
        ("huggingface.co", "a.onnx", "bytes=2000-"),
        ("huggingface.co", "a.onnx", None),
        ("huggingface.co", "vocab.txt", None),
    ]
    local_speech.remove(SPEC)

    # 5) Already-complete valid .resume commits locally with zero HTTP requests for that file;
    #    oversized / obsolete-revision .resume files are purged automatically.
    folder.mkdir(parents=True, exist_ok=True)
    seed_resume(files["a.onnx"], "full")
    obsolete = folder / "a.onnx.000000000000.pid99999999.old.resume"
    oversized = folder / f"a.onnx.{a_sha[:12]}.pid99999999.huge.resume"
    obsolete.write_bytes(b"stale")
    oversized.write_bytes(b"a" * 6000)
    seen_full: list[str] = []
    local_speech.install(SPEC, http=web(files, seen_full))
    assert local_speech.installed(SPEC)
    assert [u.rsplit("/", 1)[-1] for u in seen_full] == ["vocab.txt"]
    assert not obsolete.exists() and not oversized.exists() and not list(folder.glob("*.resume"))
    local_speech.remove(SPEC)

    # 6) Malformed/mismatched 206 Content-Range on official falls back safely without corrupting .resume.
    folder.mkdir(parents=True, exist_ok=True)
    seed_resume(files["a.onnx"][:2000], "case6")
    fallback_ranges: list[str | None] = []

    def handler_bad_206(request):
        name = request.url.path.rsplit("/", 1)[-1]
        blob = files[name]
        if request.url.host == "huggingface.co":
            # Wrong start offset in Content-Range (0 instead of 2000).
            return httpx.Response(
                206,
                headers={"content-range": f"bytes 0-{len(blob) - 1}/{len(blob)}"},
                content=blob,
            )
        fallback_ranges.append(request.headers.get("range"))
        start = _parse_range_start(request)
        if start is not None:
            part = blob[start:]
            return httpx.Response(
                206,
                headers={
                    "content-range": f"bytes {start}-{len(blob) - 1}/{len(blob)}",
                    "content-length": str(len(part)),
                },
                content=part,
            )
        return httpx.Response(200, content=blob)

    local_speech.install(SPEC, http=httpx.Client(transport=httpx.MockTransport(handler_bad_206)))
    assert local_speech.installed(SPEC) and fallback_ranges[0] == "bytes=2000-"


def test_install_enospc_cli_partial_on_error_and_import_cleans_resumes(files, monkeypatch, tmp_path, capsys):
    import errno as _errno

    monkeypatch.delenv("HF_ENDPOINT", raising=False)
    monkeypatch.setattr(local_speech, "python_supported", lambda: True)
    monkeypatch.setattr(local_speech, "runtime_available", lambda: True)

    # Simulate ENOSPC during write after an earlier resume file already exists.
    folder = local_speech.model_dir(SPEC)
    folder.mkdir(parents=True, exist_ok=True)
    a_sha = local_speech.MODELS[SPEC].files["a.onnx"][2]
    (folder / f"a.onnx.{a_sha[:12]}.pid99999999.keep.resume").write_bytes(files["a.onnx"][:2000])

    orig_open = Path.open

    def enospc_open(path, mode="r", *args, **kwargs):
        if "r+b" in mode and path.name.endswith(".resume"):
            raise OSError(_errno.ENOSPC, "No space left on device")
        return orig_open(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", enospc_open)

    def handler_206(request):
        name = request.url.path.rsplit("/", 1)[-1]
        blob = files[name]
        start = _parse_range_start(request)
        part = blob[start:] if start is not None else blob
        headers = (
            {"content-range": f"bytes {start}-{len(blob) - 1}/{len(blob)}", "content-length": str(len(part))}
            if start is not None
            else {}
        )
        return httpx.Response(206 if start is not None else 200, headers=headers, content=part)

    with pytest.raises(local_speech.LocalSpeechError, match="Cannot save.*not enough disk space.*Partial progress"):
        local_speech.install(SPEC, http=httpx.Client(transport=httpx.MockTransport(handler_206)))
    monkeypatch.undo()
    monkeypatch.setitem(
        local_speech.MODELS,
        SPEC,
        local_speech.LocalModel(
            "tiny",
            "org/tiny",
            "abc123",
            {
                n: ("onnx/a.onnx" if n == "a.onnx" else n, len(d), hashlib.sha256(d).hexdigest())
                for n, d in files.items()
            },
            "whisper",
            "int8",
        ),
    )
    monkeypatch.setattr(local_speech, "other_copies", lambda: [])
    monkeypatch.setenv("FREEFALL_MODELS_DIR", str(tmp_path / "models"))
    monkeypatch.setattr(local_speech, "python_supported", lambda: True)
    monkeypatch.setattr(local_speech, "runtime_available", lambda: True)

    # CLI `speech-model install` emits `error ...` followed by `partial <spec> <frac>` when partial bytes remain.
    monkeypatch.setattr(
        local_speech,
        "install",
        lambda spec, progress=lambda _: None: (_ for _ in ()).throw(
            local_speech.LocalSpeechError("Download failed (ReadTimeout). Check your connection and try again.")
        ),
    )
    assert main(["speech-model", "install", SPEC]) == 1
    out_lines = capsys.readouterr().out.splitlines()
    assert out_lines[0].startswith("error Download failed (ReadTimeout)")
    assert out_lines[1] == f"partial {SPEC} 0.40"

    # Importing a verified local folder cleans up leftover `.resume` files.
    src = tmp_path / "local_src"
    src.mkdir()
    for name, data in files.items():
        (src / name).write_bytes(data)
    local_speech.import_model(SPEC, src)
    assert local_speech.installed(SPEC) and not list(local_speech.model_dir(SPEC).glob("*.resume"))


def test_resume_round1_to_round3_audit_fixes(files, monkeypatch):
    monkeypatch.delenv("HF_ENDPOINT", raising=False)
    folder = local_speech.model_dir(SPEC)
    folder.mkdir(parents=True, exist_ok=True)
    a_sha = local_speech.MODELS[SPEC].files["a.onnx"][2]

    # Audit R1-A: 206 stream exceeding its declared Content-Range end (even while < total file size)
    # must roll back to start_offset and fall back cleanly to China mirror.
    seed = folder / f"a.onnx.{a_sha[:12]}.saved.r1a.resume"
    seed.write_bytes(files["a.onnx"][:2000])
    mirror_ranges: list[str | None] = []

    def handler_cr_overflow(request):
        name = request.url.path.rsplit("/", 1)[-1]
        blob = files[name]
        if name == "a.onnx" and request.url.host == "huggingface.co":
            # Declares bytes 2000-2999 (1000 B) but actually streams 1500 B.
            return httpx.Response(
                206,
                headers={"content-range": f"bytes 2000-2999/{len(blob)}"},
                stream=_ChunkStream([blob[2000:3500]]),
            )
        mirror_ranges.append(request.headers.get("range"))
        start = _parse_range_start(request)
        if start is not None:
            part = blob[start:]
            return httpx.Response(
                206,
                headers={
                    "content-range": f"bytes {start}-{len(blob) - 1}/{len(blob)}",
                    "content-length": str(len(part)),
                },
                content=part,
            )
        return httpx.Response(200, content=blob)

    local_speech.install(SPEC, http=httpx.Client(transport=httpx.MockTransport(handler_cr_overflow)))
    assert local_speech.installed(SPEC) and mirror_ranges[0] == "bytes=2000-"
    local_speech.remove(SPEC)

    # Audit R1-B: If a pre-existing .resume is purged on 416 and the clean retry fails with 503 (0 bytes saved),
    # the error must NOT falsely claim partial progress was saved.
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"a.onnx.{a_sha[:12]}.saved.r1b.resume").write_bytes(files["a.onnx"][:2000])

    def handler_416_then_503(request):
        if "range" in request.headers:
            return httpx.Response(416)
        return httpx.Response(503)

    with pytest.raises(local_speech.LocalSpeechError) as exc_info:
        local_speech.install(SPEC, http=httpx.Client(transport=httpx.MockTransport(handler_416_then_503)))
    assert "HTTP 503" in str(exc_info.value)
    assert "Partial progress was saved" not in str(exc_info.value)
    assert not list(folder.glob("*.resume"))

    # Audit R2-A: Clean failure detaches `.pid<N>.` -> `.saved.` (immune to PID reuse),
    # and an untouched foreign-PID `.resume` older than _STALE_PID_RESUME_S is still reclaimable.
    sent_once = False

    def handler_drop_once(request):
        nonlocal sent_once
        if not sent_once:
            sent_once = True
            return httpx.Response(
                200,
                headers={"content-length": str(len(files["a.onnx"]))},
                stream=_ChunkStream([files["a.onnx"][:1000]], httpx.ReadTimeout("drop")),
            )
        raise httpx.ReadTimeout("still down")

    with pytest.raises(local_speech.LocalSpeechError, match="Partial progress was saved"):
        local_speech.install(SPEC, http=httpx.Client(transport=httpx.MockTransport(handler_drop_once)))
    detached = list(folder.glob("*.resume"))
    assert len(detached) == 1 and ".saved." in detached[0].name and ".pid" not in detached[0].name
    detached[0].unlink()

    # Simulate Windows PID reuse on a hard-killed `.pid<live_foreign>.resume` whose mtime is > 180s old.
    reused_pid_part = folder / f"a.onnx.{a_sha[:12]}.pid424242.old.resume"
    reused_pid_part.write_bytes(files["a.onnx"][:2500])
    old_ts = os.path.getmtime(reused_pid_part) - (local_speech._STALE_PID_RESUME_S + 30.0)
    os.utime(reused_pid_part, (old_ts, old_ts))
    monkeypatch.setattr(local_speech, "_pid_alive", lambda pid: True)
    assert not local_speech._is_resume_active(reused_pid_part)
    reclaimed_ranges: list[str | None] = []

    def handler_reclaim(request):
        name = request.url.path.rsplit("/", 1)[-1]
        blob = files[name]
        reclaimed_ranges.append(request.headers.get("range"))
        start = _parse_range_start(request)
        if start is not None:
            part = blob[start:]
            return httpx.Response(
                206,
                headers={
                    "content-range": f"bytes {start}-{len(blob) - 1}/{len(blob)}",
                    "content-length": str(len(part)),
                },
                content=part,
            )
        return httpx.Response(200, content=blob)

    local_speech.install(SPEC, http=httpx.Client(transport=httpx.MockTransport(handler_reclaim)))
    assert local_speech.installed(SPEC) and reclaimed_ranges[0] == "bytes=2500-"
    local_speech.remove(SPEC)

    # Audit R3: When official ignores Range with 200 OK and drops AFTER progressing further than
    # the old `.resume` (3200 > 2000), the larger partial is promoted so China mirror resumes from 3200.
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"a.onnx.{a_sha[:12]}.saved.r3.resume").write_bytes(files["a.onnx"][:2000])
    promoted_ranges: list[str | None] = []

    def handler_promote_200(request):
        name = request.url.path.rsplit("/", 1)[-1]
        blob = files[name]
        if name == "a.onnx" and request.url.host == "huggingface.co":
            return httpx.Response(
                200,
                headers={"content-length": str(len(blob))},
                stream=_ChunkStream([blob[:3200]], httpx.ReadError("dropped at 3200")),
            )
        promoted_ranges.append(request.headers.get("range"))
        start = _parse_range_start(request)
        if start is not None:
            part = blob[start:]
            return httpx.Response(
                206,
                headers={
                    "content-range": f"bytes {start}-{len(blob) - 1}/{len(blob)}",
                    "content-length": str(len(part)),
                },
                content=part,
            )
        return httpx.Response(200, content=blob)

    local_speech.install(SPEC, http=httpx.Client(transport=httpx.MockTransport(handler_promote_200)))
    assert local_speech.installed(SPEC) and promoted_ranges[0] == "bytes=3200-"


def test_qwen_asr_worker_gpu_selection_kwarg_fallback_and_runtime_logging(monkeypatch, tmp_path, capsys):
    import sys
    from types import SimpleNamespace

    from freefall.audio import early, qwen_asr_worker

    # 1. Multi-GPU selection prefers discrete NVIDIA GPU with largest free VRAM and supports env overrides.
    class FakeCuda:
        def __init__(self, avail=True):
            self._avail = avail

        def is_available(self):
            return self._avail

        def device_count(self):
            return 2

        def get_device_name(self, idx):
            return ["Integrated Graphics", "NVIDIA GeForce RTX 5060 Laptop GPU"][idx]

        def get_device_capability(self, idx):
            return [(8, 0), (12, 0)][idx]

        def mem_get_info(self, idx):
            mb = 1024 * 1024
            return [(512 * mb, 1024 * mb), (7800 * mb, 8151 * mb)][idx]

        def memory_allocated(self, idx):
            return 4500 * 1024 * 1024

        def memory_reserved(self, idx):
            return 4800 * 1024 * 1024

    fake_torch = SimpleNamespace(__version__="2.11.0+cu128", version=SimpleNamespace(cuda="12.8"), cuda=FakeCuda(True))
    monkeypatch.delenv("FREEFALL_QWEN_ASR_DEVICE", raising=False)
    idx, summaries, reason = qwen_asr_worker._select_cuda_device(fake_torch)
    assert idx == 1 and reason == "" and len(summaries) == 2 and "RTX 5060" in summaries[1]

    monkeypatch.setenv("FREEFALL_QWEN_ASR_DEVICE", "cuda:0")
    idx_forced, _, _ = qwen_asr_worker._select_cuda_device(fake_torch)
    assert idx_forced == 0

    monkeypatch.setenv("FREEFALL_QWEN_ASR_DEVICE", "cpu")
    idx_cpu, _, reason_cpu = qwen_asr_worker._select_cuda_device(fake_torch)
    assert idx_cpu is None and "FREEFALL_QWEN_ASR_DEVICE=cpu" in reason_cpu

    monkeypatch.delenv("FREEFALL_QWEN_ASR_DEVICE", raising=False)
    fake_cpu_torch = SimpleNamespace(__version__="2.11.0+cpu", version=SimpleNamespace(cuda=None), cuda=FakeCuda(False))
    idx_none, _, reason_none = qwen_asr_worker._select_cuda_device(fake_cpu_torch)
    assert idx_none is None and "2.11.0+cpu" in reason_none

    # 2. _from_pretrained_local strips unsupported attn_implementation / local_files_only and maps dtype -> torch_dtype.
    calls: list[dict[str, object]] = []

    class FakeModelCls:
        @classmethod
        def from_pretrained(cls, path, **kwargs):
            calls.append(dict(kwargs))
            if "attn_implementation" in kwargs:
                raise ValueError("attn_implementation='sdpa' is not supported")
            if "local_files_only" in kwargs:
                raise TypeError("unexpected keyword argument 'local_files_only'")
            if "dtype" in kwargs:
                raise TypeError("unexpected keyword argument 'dtype'")
            return SimpleNamespace(
                model=SimpleNamespace(
                    parameters=lambda: [SimpleNamespace(device="cuda:1", dtype="torch.bfloat16")],
                    config=SimpleNamespace(_attn_implementation="sdpa"),
                )
            )

    loaded = qwen_asr_worker._from_pretrained_local(
        FakeModelCls,
        tmp_path,
        {"dtype": "bf16", "device_map": "cuda:1", "attn_implementation": "sdpa", "local_files_only": True},
    )
    assert len(calls) == 4 and calls[-1].get("torch_dtype") == "bf16" and calls[-1].get("device_map") == "cuda:1"
    runtime = qwen_asr_worker._inspect_model_runtime(loaded, fake_torch, "cuda:1", "torch.bfloat16")
    assert runtime["device"] == "cuda:1"
    assert runtime["gpu_name"] == "NVIDIA GeForce RTX 5060 Laptop GPU"
    assert runtime["dtype"] == "torch.bfloat16"
    assert runtime["attn"] == "sdpa"
    assert runtime["vram_allocated_mb"] == 4500.0

    # 3. Qwen3ASRModelRunner logs GPU telemetry, keeps speech text out of stderr logs, and unlocks CUDA early_enabled.
    cuda_worker = tmp_path / "cuda_worker.py"
    cuda_worker.write_text(
        "import json, sys\n"
        "for line in sys.stdin:\n"
        "    req = json.loads(line)\n"
        "    if req['cmd'] == 'load':\n"
        "        print(json.dumps({\n"
        "            'ok': True, 'device': 'cuda:0', 'gpu_name': 'NVIDIA GeForce RTX 5060 Laptop GPU',\n"
        "            'dtype': 'torch.bfloat16', 'attn': 'sdpa', 'torch_version': '2.11.0+cu128',\n"
        "            'cuda_version': '12.8', 'cuda_available': True,\n"
        "            'cuda_devices': ['cuda:0: NVIDIA GeForce RTX 5060 Laptop GPU (free=7800MiB/total=8151MiB, sm_120)'],\n"
        "            'vram_allocated_mb': 4620.0, 'vram_reserved_mb': 4800.0,\n"
        "            'load_ms': 2850.0, 'warmup_ms': 420.0, 'fallback_reason': ''\n"
        "        }), flush=True)\n"
        "    elif req['cmd'] == 'transcribe':\n"
        "        print(json.dumps({'ok': True, 'text': '秘密口令测试', 'device': 'cuda:0', 'transcribe_ms': 190.0}), flush=True)\n"
        "    elif req['cmd'] == 'quit':\n"
        "        print(json.dumps({'ok': True}), flush=True)\n"
        "        break\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(local_speech, "find_qwen_asr_python", lambda: sys.executable)
    monkeypatch.setattr(local_speech.Qwen3ASRModelRunner, "_worker_script", lambda self: cuda_worker)
    capsys.readouterr()
    runner = local_speech.Qwen3ASRModelRunner("qwen3-asr:1.7b")
    try:
        assert runner.is_cuda is True
        monkeypatch.setattr(local_speech, "_model", runner)
        assert early.early_enabled(Config(stt="qwen3-asr:1.7b", stt_early="auto")) is True
        assert runner.transcribe(b"\x01\x00" * 3200, 16000, "zh") == "秘密口令测试"
    finally:
        monkeypatch.setattr(local_speech, "_model", None)
        runner.close()
    err_cuda = capsys.readouterr().err
    assert "ready on cuda:0" in err_cuda and "RTX 5060" in err_cuda and "warmup=420 ms" in err_cuda
    assert "transcribed 0.20s audio in 190 ms" in err_cuda and "chars=6" in err_cuda
    assert "秘密口令测试" not in err_cuda  # never leak user speech into brain.log

    # 4. CPU fallback worker logs clear WARNING + fallback reason and keeps early_enabled False.
    cpu_worker = tmp_path / "cpu_worker.py"
    cpu_worker.write_text(
        "import json, sys\n"
        "for line in sys.stdin:\n"
        "    req = json.loads(line)\n"
        "    if req['cmd'] == 'load':\n"
        "        sys.stderr.write('qwen_asr_worker: CUDA load on cuda:0 failed (OutOfMemoryError: OOM), falling back to CPU\\n')\n"
        "        sys.stderr.flush()\n"
        "        print(json.dumps({\n"
        "            'ok': True, 'device': 'cpu', 'gpu_name': '', 'dtype': 'torch.float32',\n"
        "            'attn': 'sdpa', 'torch_version': '2.11.0+cu128', 'cuda_version': '12.8',\n"
        "            'cuda_available': True, 'cuda_devices': [], 'load_ms': 4100.0, 'warmup_ms': 0.0,\n"
        "            'fallback_reason': 'OutOfMemoryError: OOM'\n"
        "        }), flush=True)\n"
        "    elif req['cmd'] == 'quit':\n"
        "        print(json.dumps({'ok': True}), flush=True)\n"
        "        break\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(local_speech.Qwen3ASRModelRunner, "_worker_script", lambda self: cpu_worker)
    cpu_runner = local_speech.Qwen3ASRModelRunner("qwen3-asr:1.7b")
    try:
        assert cpu_runner.is_cuda is False
        monkeypatch.setattr(local_speech, "_model", cpu_runner)
        assert early.early_enabled(Config(stt="qwen3-asr:1.7b", stt_early="auto")) is False
    finally:
        monkeypatch.setattr(local_speech, "_model", None)
        cpu_runner.close()
    err_cpu = capsys.readouterr().err
    assert "WARNING qwen3-asr:1.7b running on cpu" in err_cpu
    assert "OutOfMemoryError: OOM" in err_cpu


def test_qwen_asr_context_merges_custom_vocab_and_forwards_to_worker(tmp_path, monkeypatch, capsys):
    import json
    import sys

    from freefall.server.session import history_hint

    # Custom vocab terms are appended cleanly and capped to the context budget.
    (tmp_path / "custom_vocab.json").write_text(
        json.dumps({"推波箱": "标签页", "达斯": "DaaSBank"}),
        encoding="utf-8",
    )
    ctx_zh = local_speech.qwen_asr_context("zh-CN", tmp_path)
    assert ctx_zh.startswith("标签页, DaaSBank")  # user custom vocab takes priority before defaults
    assert "记事本" in ctx_zh and "浏览器" in ctx_zh and "WPS" in ctx_zh
    assert len(ctx_zh) <= local_speech._QWEN_ASR_CONTEXT_MAX_CHARS
    ctx_en = local_speech.qwen_asr_context("en-US", tmp_path)
    assert ctx_en.startswith("标签页, DaaSBank") and "Notepad" in ctx_en

    # Worker receives both language and context; stderr diagnostics log lang/ctx counts without speech text.
    seen_file = tmp_path / "seen.json"
    ctx_worker = tmp_path / "ctx_worker.py"
    ctx_worker.write_text(
        "import json, pathlib, sys\n"
        f"seen = pathlib.Path({str(seen_file)!r})\n"
        "for line in sys.stdin:\n"
        "    req = json.loads(line)\n"
        "    if req['cmd'] == 'load':\n"
        "        print(json.dumps({'ok': True, 'device': 'cuda:0', 'dtype': 'bfloat16', 'attn': 'sdpa'}), flush=True)\n"
        "    elif req['cmd'] == 'transcribe':\n"
        "        seen.write_text(json.dumps({'language': req.get('language'), 'context': req.get('context')}), encoding='utf-8')\n"
        "        print(json.dumps({'ok': True, 'text': '打开浏览器', 'device': 'cuda:0', 'transcribe_ms': 120.0}), flush=True)\n"
        "    elif req['cmd'] == 'quit':\n"
        "        print(json.dumps({'ok': True}), flush=True)\n"
        "        break\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(local_speech, "find_qwen_asr_python", lambda: sys.executable)
    monkeypatch.setattr(local_speech.Qwen3ASRModelRunner, "_worker_script", lambda self: ctx_worker)
    capsys.readouterr()
    runner = local_speech.Qwen3ASRModelRunner("qwen3-asr:1.7b")
    try:
        import math
        import struct

        # Voiced 200 ms tone (~-18 dBFS @ 440 Hz) triggers context hotword biasing.
        voiced_pcm = b"".join(
            struct.pack("<h", int(5800 * math.sin(2.0 * math.pi * 440.0 * i / 16000.0))) for i in range(3200)
        )
        monkeypatch.setattr(local_speech, "_model", runner)
        stt = local_speech.LocalTranscription("qwen3-asr:1.7b", "zh", data_dir=tmp_path)
        out = asyncio.run(stt.transcribe(voiced_pcm, 16000))
        assert out == "打开浏览器"
    finally:
        monkeypatch.setattr(local_speech, "_model", None)
        runner.close()

    got = json.loads(seen_file.read_text(encoding="utf-8"))
    assert got["language"] == "Chinese"
    assert "DaaSBank" in (got["context"] or "") and "记事本" in (got["context"] or "")
    err = capsys.readouterr().err
    assert "lang=Chinese" in err and "ctx=" in err and "打开浏览器" not in err

    # Quiet near-silent clip omits hotword context so Qwen3-ASR cannot echo the prompt.
    runner2 = local_speech.Qwen3ASRModelRunner("qwen3-asr:1.7b")
    try:
        monkeypatch.setattr(local_speech, "_model", runner2)
        stt2 = local_speech.LocalTranscription("qwen3-asr:1.7b", "zh", data_dir=tmp_path)
        _ = asyncio.run(stt2.transcribe(b"\x01\x00" * 3200, 16000))
    finally:
        monkeypatch.setattr(local_speech, "_model", None)
        runner2.close()
    got_quiet = json.loads(seen_file.read_text(encoding="utf-8"))
    assert got_quiet["context"] is None

    # History hint explicitly forbids reopening closed earlier apps on unclear/misheard commands.
    hint = history_hint([("打开记事本", "done", True)])
    assert "NEVER reopen that earlier app" in hint


def test_qwen_asr_worker_falls_back_cleanly_when_model_rejects_context(tmp_path):
    import json
    import os
    import subprocess
    import sys
    import wave

    stub_dir = tmp_path / "stubs"
    stub_dir.mkdir()
    (stub_dir / "torch.py").write_text(
        "float32 = 'float32'\nclass cuda:\n    @staticmethod\n    def is_available(): return False\n",
        encoding="utf-8",
    )
    calls_file = tmp_path / "calls.json"
    (stub_dir / "qwen_asr.py").write_text(
        "import json, pathlib\n"
        f"LOG = pathlib.Path({str(calls_file)!r})\n"
        "class _Res:\n"
        "    def __init__(self, text): self.text = text\n"
        "class Qwen3ASRModel:\n"
        "    @classmethod\n"
        "    def from_pretrained(cls, path, **kw): return cls()\n"
        "    def transcribe(self, **kwargs):\n"
        "        prev = json.loads(LOG.read_text('utf-8')) if LOG.exists() else []\n"
        "        prev.append(sorted(kwargs.keys()))\n"
        "        LOG.write_text(json.dumps(prev), encoding='utf-8')\n"
        "        if 'context' in kwargs:\n"
        "            raise TypeError(\"unexpected keyword argument 'context'\")\n"
        "        return [_Res('打开浏览器')]\n",
        encoding="utf-8",
    )
    model_dir = tmp_path / "model"
    model_dir.mkdir()
    wav_path = tmp_path / "clip.wav"
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x01\x00" * 3200)

    worker_script = Path(local_speech.__file__).with_name("qwen_asr_worker.py")
    env = {**os.environ, "PYTHONPATH": str(stub_dir)}
    reqs = "\n".join(
        json.dumps(r, ensure_ascii=False)
        for r in (
            {"cmd": "load", "model_dir": str(model_dir)},
            {"cmd": "transcribe", "wav_path": str(wav_path), "language": "Chinese", "context": "记事本, 浏览器"},
            {"cmd": "transcribe", "wav_path": str(wav_path), "language": "Chinese", "context": "记事本, 浏览器"},
            {"cmd": "quit"},
        )
    )
    proc = subprocess.run(
        [sys.executable, "-u", "-X", "utf8", str(worker_script)],
        input=reqs + "\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=15,
        check=True,
    )
    replies = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    assert len(replies) == 4 and all(r["ok"] for r in replies)
    assert replies[1]["text"] == "打开浏览器" and replies[2]["text"] == "打开浏览器"
    # Call 1 tried with context -> TypeError -> retried without context; Call 2 skipped context immediately.
    assert json.loads(calls_file.read_text("utf-8")) == [
        ["audio", "context", "language"],
        ["audio", "language"],
        ["audio", "language"],
    ]


def test_qwen_context_echo_filter_blocks_hotword_dump_and_preserves_normal_speech():
    ctx = local_speech.qwen_asr_context("zh")
    # Exact hallucination captured on quiet -45 dB room noise: Qwen3-ASR echoed the context list.
    echo = (
        "记事本, 浏览器, 谷歌浏览器, Edge, Chrome, WPS, 微信, 钉钉, 标签页, 新建标签页, "
        "新窗口, 地址栏, 百度, 搜索, 打开, 关闭, 输入, 换行, 回车, 保存, 不保存, 确认, 取消, 停止, 设置, 任务管理器, 文件资源管理器。"
    )
    assert local_speech.is_qwen_context_echo(echo, ctx, audio_s=0.78, speech_dbfs=-39.7) is True
    # Truncated echo (after max_new_tokens cap) is still caught by exact-token & contiguous-run checks.
    truncated_echo = "记事本, 浏览器, 谷歌浏览器, Edge, Chrome, WPS, 微信, 钉钉"
    assert local_speech.is_qwen_context_echo(truncated_echo, ctx, audio_s=1.2, speech_dbfs=-30.0) is True
    # Multi-word English hotword list echo (out of order) is also caught via comma-phrase overlap.
    ctx_en = local_speech.qwen_asr_context("en")
    en_echo = "Task Manager, New tab, Address bar, File Explorer, New window"
    assert local_speech.is_qwen_context_echo(en_echo, ctx_en, audio_s=1.5, speech_dbfs=-30.0) is True
    # Quiet noise burst emitting 40 chars in 0.8s without hotwords is also rejected.
    assert local_speech.is_qwen_context_echo("我" * 40, "", audio_s=0.8, speech_dbfs=-42.0) is True
    # Normal spoken desktop commands using MANY overlapping hotwords MUST NOT be falsely rejected!
    assert (
        local_speech.is_qwen_context_echo("打开谷歌浏览器新建标签页搜索百度", ctx, audio_s=2.4, speech_dbfs=-26.0)
        is False
    )
    assert (
        local_speech.is_qwen_context_echo(
            "打开记事本，然后新建标签页，输入我爱你，关闭记事本", ctx, audio_s=3.5, speech_dbfs=-25.0
        )
        is False
    )
    assert local_speech.is_qwen_context_echo("打开记事本和浏览器", ctx, audio_s=1.8, speech_dbfs=-28.0) is False
    assert local_speech.is_qwen_context_echo("打开WPS新建一个Word文档", ctx, audio_s=2.1, speech_dbfs=-27.0) is False
    assert local_speech.is_qwen_context_echo("输入一二三。", ctx, audio_s=1.2, speech_dbfs=-29.0) is False
