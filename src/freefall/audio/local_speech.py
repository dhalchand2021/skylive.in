"""Speech-to-text on this computer: a small catalog of open models, run by
ONNX Runtime on the CPU through onnx-asr.

Specs: `parakeet:v3`, `canary:180m-flash`, `whisper:small`, `whisper:turbo`.
A model is fetched once with `freefall speech-model install <spec>`, pinned to
one revision and checked against the hashes below. After that nothing leaves
the machine to transcribe.

Needs the `local-stt` extra (onnx-asr, onnxruntime, numpy). Freefall.dmg's
brain ships with it (hashed in scripts/brain-lock.txt) and install.sh adds it
on Python 3.12 or 3.13. Nothing installs Python packages at runtime: only
the model files are downloaded, each checked against its SHA-256.
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib
import importlib.metadata
import locale
import os
import shutil
import stat
import sys
import tempfile
import threading
import time
import zipfile
import zlib
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Callable, Iterable

import httpx

RATE = 16_000
THREADS = 4  # more is slower for Parakeet on the machines measured
CHUNK = 1 << 20


if sys.platform == "win32":
    UNSUPPORTED = (
        "On-device speech needs Python 3.12 or 3.13; Freefall runs on "
        f"{sys.version_info[0]}.{sys.version_info[1]} here. Install Python 3.12 or 3.13 and rebuild the .venv."
    )
    NO_RUNTIME = (
        "On-device speech is not part of this brain (the local-stt extra). "
        "For a source install with Python 3.12 or 3.13, run: uv sync --extra local-stt (or make app)"
    )
else:
    UNSUPPORTED = (
        "On-device speech needs Python 3.12 or 3.13; Freefall runs on "
        f"{sys.version_info[0]}.{sys.version_info[1]} here. Install Python 3.13, delete the .venv folder in the Freefall folder, then run: make app"
    )
    NO_RUNTIME = (
        "On-device speech is not part of this brain (the local-stt extra). Freefall.dmg includes it; "
        "for a source install with Python 3.12 or 3.13, run in the Freefall folder: make app"
    )


class LocalSpeechError(RuntimeError):
    """The local model cannot run. The message is for the user."""


@dataclass(frozen=True)
class LocalModel:
    folder: str
    repo: str
    revision: str
    files: dict[str, tuple[str, int, str]]  # saved name: (name in the repo, bytes, sha256)
    kind: str  # onnx-asr's model type
    variant: str  # the file name suffix onnx-asr looks for
    languages: tuple[str, ...] = ()  # must be told the language, one of these; () detects it


MODELS = {
    "parakeet:v3": LocalModel(
        "parakeet-tdt-0.6b-v3-int8",
        "istupakov/parakeet-tdt-0.6b-v3-onnx",
        "676e7dfc730a954fba4463b3c03611ab513fa273",
        {
            "config.json": ("config.json", 131, "7bca5613d27a6afbd685bc7fed04a216e75370c5e62db1d14dbd97bbdc8b29cd"),
            "vocab.txt": ("vocab.txt", 93939, "d58544679ea4bc6ac563d1f545eb7d474bd6cfa467f0a6e2c1dc1c7d37e3c35d"),
            "decoder_joint-model.int8.onnx": (
                "decoder_joint-model.int8.onnx",
                18202004,
                "eea7483ee3d1a30375daedc8ed83e3960c91b098812127a0d99d1c8977667a70",
            ),
            "encoder-model.int8.onnx": (
                "encoder-model.int8.onnx",
                652183999,
                "6139d2fa7e1b086097b277c7149725edbab89cc7c7ae64b23c741be4055aff09",
            ),
        },
        "nemo-conformer-tdt",
        "int8",
    ),
    # The int8 encoder invents text on CPUs without VNNI (Intel Macs), so this
    # pairs the full-precision encoder with the int8 decoder.
    "canary:180m-flash": LocalModel(
        "canary-180m-flash-mix",
        "istupakov/canary-180m-flash-onnx",
        "a5a8427ca53ed2a2f3e7ef61b7bb5fe9c77b50cb",
        {
            "config.json": ("config.json", 193, "9aaa81c1b2c812b338e9ad4fbe008ce5e8f0dea54adcf7730b5409af0e494734"),
            "vocab.txt": ("vocab.txt", 53555, "2dae6fc7815f9640645e0c765522b278ee0cef49b482d91f6913e334628d3e77"),
            "decoder-model.mix.onnx": (
                "decoder-model.int8.onnx",
                85230868,
                "ee46ef52e0c998483814808e6fac5e7bb004e1356aadd478b237fb15798fc5bd",
            ),
            "encoder-model.mix.onnx": (
                "encoder-model.onnx",
                497185209,
                "26bb3b5d51019dc52ab2896204e39544b1df38612c36a9f653db44380fa37bff",
            ),
        },
        "nemo-conformer-aed",
        "mix",
        ("en", "de", "es", "fr"),
    ),
    "whisper:small": LocalModel(
        "whisper-small-quantized",
        "onnx-community/whisper-small",
        "36050c46d777d46dc4b5f43f6d90574fc38f8732",
        {
            "config.json": ("config.json", 2227, "457854d452f17661e197d74aee12b8e74fb75ba30ebfaa7426d0d61ea1e08a18"),
            "vocab.json": ("vocab.json", 1036584, "50d6a919f0a0601d56a04eb583c780d18553aa388254ba3158eb6a00f13e2c1a"),
            "added_tokens.json": (
                "added_tokens.json",
                34604,
                "9715fd2243b6f06a5858b5e32950d2853f73dd5bc201aafcf76f5082a2d8acd1",
            ),
            "encoder_model_quantized.onnx": (
                "onnx/encoder_model_quantized.onnx",
                92326160,
                "a43a83f3c5361cd591cfa7c36f14b43cf7cb22f47a415cc14a8d557be800fa92",
            ),
            "decoder_model_merged_quantized.onnx": (
                "onnx/decoder_model_merged_quantized.onnx",
                156750845,
                "ec07c3cbb64172c39791e26ee870a65ac22b458c36722bfe2776b3dbf741e0c9",
            ),
        },
        "whisper",
        "quantized",
    ),
    "whisper:turbo": LocalModel(
        "whisper-large-v3-turbo-quantized",
        "onnx-community/whisper-large-v3-turbo",
        "360ebcde2559d60bb474678be3c1de9ef347d01a",
        {
            "config.json": ("config.json", 1332, "35cd83669f75bc2867f3b3a4461850392d5e308cd6ea951c3700539883c28df1"),
            "vocab.json": ("vocab.json", 1036558, "e2aa043ef015641d363d8288e7c241c85e36a5c761fb303598e0710233344387"),
            "added_tokens.json": (
                "added_tokens.json",
                34648,
                "3c51f66c4c21f9e126970078f11ae77a78c74aee8df606ee9daba86e467108e0",
            ),
            "encoder_model_quantized.onnx": (
                "onnx/encoder_model_quantized.onnx",
                644822195,
                "d2f853dc3254fdc0079f55dd4433ea716ac98ec5574d3b475f288f2a77cebba9",
            ),
            "decoder_model_merged_quantized.onnx": (
                "onnx/decoder_model_merged_quantized.onnx",
                439936716,
                "61481bd3be3a445d5a4b9070e8f8b2c6cc4fbbbbdc9f0e7ed048a132b8b84e0d",
            ),
        },
        "whisper",
        "quantized",
    ),
}
DEFAULT = "parakeet:v3"


def is_local(spec: str) -> bool:
    return spec in MODELS


def models_root() -> Path:
    root = os.environ.get("FREEFALL_MODELS_DIR")
    if root:
        return Path(root).expanduser()
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/Freefall/models"
    return Path.home() / ".freefall/models"


def model_dir(spec: str) -> Path:
    return models_root() / MODELS[spec].folder


def other_copies() -> list[Path]:
    """Model folders of another app that may hold the same files (Handy)."""
    return [Path.home() / "Library/Application Support/com.pais.handy/models"] if sys.platform == "darwin" else []


def python_supported() -> bool:
    """The versions the extra's pins have wheels for (pyproject.toml)."""
    return (3, 12) <= sys.version_info[:2] < (3, 14)


_runtime_lock = threading.Lock()


@cache
def _runtime_imports() -> bool:
    """Check once per brain, without loading a model or retrying broken native imports on every utterance (#2533)."""
    try:
        for module in ("numpy", "onnx_asr", "onnxruntime"):
            importlib.import_module(module)
    except Exception:
        # Native extensions / DLLs can fail to load even after a complete install.
        return False
    return True


def runtime_available() -> bool:
    """Whether the `local-stt` extra is installed and its native libraries load (#2533)."""
    if not python_supported():
        return False
    # pip and uv write INSTALLER last. Avoid importing a partial installation.
    try:
        if not all(
            importlib.metadata.distribution(d).read_text("INSTALLER") for d in ("onnx-asr", "onnxruntime", "numpy")
        ):
            return False
    except importlib.metadata.PackageNotFoundError:
        return False
    with _runtime_lock:
        return _runtime_imports()


def problem(spec: str) -> str | None:
    """Why this model cannot run now and what to do about it, or None."""
    fix = f"Download it in Settings > Voice, or run: freefall speech-model install {spec}"
    if not python_supported():
        return UNSUPPORTED
    if not runtime_available():
        return NO_RUNTIME
    if not installed(spec):
        return f"The speech model {spec} is not downloaded. {fix}"
    return None


def installed(spec: str) -> bool:
    """Sizes only: the hashes were checked when the files were written."""
    folder = model_dir(spec)
    return all(
        (folder / n).is_file() and (folder / n).stat().st_size == size for n, (_, size, _) in MODELS[spec].files.items()
    )


def install(
    spec: str,
    progress: Callable[[float], None] = lambda _: None,
    *,
    copies: Iterable[Path] | None = None,
    http: httpx.Client | None = None,
) -> Path:
    """Copy or download the model. A file appears under its name only after
    its hash matched, so a stopped download never looks installed."""
    model = MODELS[spec]
    folder = model_dir(spec)
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise LocalSpeechError(f"Cannot create the speech model folder: {exc.strerror or exc}") from exc
    total = sum(size for _, size, _ in model.files.values())
    done = 0
    client = http or httpx.Client(follow_redirects=True, timeout=httpx.Timeout(30.0))
    try:
        for name, (remote, size, sha) in model.files.items():
            target = folder / name

            # The helper runs within this iteration with these file values.
            def save(chunks: Iterable[bytes], target=target, size=size, sha=sha, done=done) -> bool:
                digest, got = hashlib.sha256(), 0
                fd, temp_path = tempfile.mkstemp(prefix=f"{target.name}.", suffix=".part", dir=folder)
                part = Path(temp_path)
                try:
                    with os.fdopen(fd, "wb") as f:
                        for chunk in chunks:
                            got += len(chunk)
                            if got > size:
                                return False
                            f.write(chunk)
                            digest.update(chunk)
                            progress(min(1.0, (done + got) / total))
                    if got != size or digest.hexdigest() != sha:
                        return False
                    _replace_file(part, target)
                    return True
                finally:
                    part.unlink(missing_ok=True)

            def read_copy(path: Path) -> Iterable[bytes]:
                # An unreadable optional copy should fall back to a verified download.
                # Any partial read fails the size/hash check in save().
                try:
                    with path.open("rb") as f:
                        while chunk := f.read(CHUNK):
                            yield chunk
                except OSError:
                    return

            def usable_copy(path: Path, expected_size: int) -> bool:
                try:
                    info = path.stat()
                    return stat.S_ISREG(info.st_mode) and info.st_size == expected_size
                except OSError:
                    return False

            sources = [target, *(d / model.folder / remote for d in (other_copies() if copies is None else copies))]
            try:
                ok = any(usable_copy(path, size) and save(read_copy(path)) for path in sources)
                if not ok:
                    with client.stream(
                        "GET", f"https://huggingface.co/{model.repo}/resolve/{model.revision}/{remote}"
                    ) as resp:
                        resp.raise_for_status()
                        ok = save(resp.iter_bytes(CHUNK))
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in (404, 410):
                    raise LocalSpeechError(
                        f"Download failed (HTTP {exc.response.status_code}): model files were not found upstream. "
                        "Update Freefall or choose another speech model."
                    ) from exc
                raise LocalSpeechError(
                    f"Download failed (HTTP {exc.response.status_code}). Check your connection and try again."
                ) from exc
            except httpx.HTTPError as exc:
                raise LocalSpeechError(
                    f"Download failed ({type(exc).__name__}). Check your connection and try again."
                ) from exc
            if not ok:
                raise LocalSpeechError(f"The downloaded file {name} is not the expected one. Try again.")
            done += size
    except OSError as exc:
        raise LocalSpeechError(f"Cannot save the speech model: {exc.strerror or exc}") from exc
    finally:
        if http is None:
            client.close()
    return folder


def _stage_verified_file(
    chunks: Iterable[bytes],
    folder: Path,
    name: str,
    size: int,
    sha: str,
    on_progress: Callable[[int], None],
) -> Path:
    """Write `chunks` to a temp .part file in `folder`, verifying exact size and SHA-256.

    Raises LocalSpeechError (and removes the temp file) if size or SHA-256 mismatches.
    Caller owns committing (`_replace_file`) or unlinking the returned `.part` path.
    """
    digest, got = hashlib.sha256(), 0
    fd, temp_path = tempfile.mkstemp(prefix=f"{name}.", suffix=".part", dir=folder)
    part = Path(temp_path)
    try:
        with os.fdopen(fd, "wb") as f:
            for chunk in chunks:
                got += len(chunk)
                if got > size:
                    raise LocalSpeechError(f"File {name} is larger than expected ({size} bytes).")
                f.write(chunk)
                digest.update(chunk)
                on_progress(got)
        if got != size:
            raise LocalSpeechError(f"File {name} has unexpected size ({got} bytes, expected {size}).")
        got_sha = digest.hexdigest()
        if got_sha != sha:
            raise LocalSpeechError(f"SHA-256 mismatch for {name} (got {got_sha[:12]}..., expected {sha[:12]}...).")
        return part
    except BaseException:
        part.unlink(missing_ok=True)
        raise


def _find_dir_source(src: Path, model_folder: str, name: str, remote: str) -> Path | None:
    remote_name = Path(remote).name
    candidates = [
        src / name,
        src / remote,
        src / remote_name,
        src / model_folder / name,
        src / model_folder / remote,
        src / model_folder / remote_name,
    ]
    seen: set[Path] = set()
    for p in candidates:
        if p in seen:
            continue
        seen.add(p)
        if p.is_file():
            return p
    return None


def _normalize_zip_name(raw: str) -> str | None:
    norm = raw.replace("\\", "/").lstrip("/")
    while norm.startswith("./"):
        norm = norm[2:]
    if not norm or norm.endswith("/"):
        return None
    parts = norm.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return None
    return "/".join(parts)


def _find_zip_member(
    members: dict[str, zipfile.ZipInfo],
    top_prefix: str | None,
    model_folder: str,
    name: str,
    remote: str,
) -> zipfile.ZipInfo | None:
    remote_name = Path(remote).name
    rel_candidates = [
        name,
        remote,
        remote_name,
        f"{model_folder}/{name}",
        f"{model_folder}/{remote}",
        f"{model_folder}/{remote_name}",
    ]
    if top_prefix:
        rel_candidates.extend(f"{top_prefix}/{c}" for c in list(rel_candidates))
    for key in rel_candidates:
        if key in members:
            return members[key]
    return None


def import_model(
    spec: str,
    source: Path | str,
    progress: Callable[[float], None] = lambda _: None,
) -> Path:
    """Import a speech model from a local folder or .zip archive with strict SHA-256 verification.

    Verifies every required file's size and SHA-256 into temporary `.part` files before
    atomically replacing any destination file, so a failed or partial import never corrupts
    the model directory.
    """
    if spec not in MODELS:
        raise LocalSpeechError(f"Unknown speech model: {spec}")
    model = MODELS[spec]
    src = Path(source).expanduser()
    if not src.exists():
        raise LocalSpeechError("The selected path does not exist.")
    folder = model_dir(spec)
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise LocalSpeechError(f"Cannot create the speech model folder: {exc.strerror or exc}") from exc

    total = sum(size for _, size, _ in model.files.values())
    done = 0
    staged: list[tuple[Path, Path]] = []
    try:
        if src.is_dir():
            resolved: dict[str, Path] = {}
            missing: list[str] = []
            for name, (remote, _, _) in model.files.items():
                found = _find_dir_source(src, model.folder, name, remote)
                if found is None:
                    missing.append(name)
                else:
                    resolved[name] = found
            if missing:
                raise LocalSpeechError(f"Missing required model file(s): {', '.join(missing)}")
            for name, (_, size, sha) in model.files.items():
                path = resolved[name]
                actual_size = path.stat().st_size
                if actual_size != size:
                    raise LocalSpeechError(f"File {name} has unexpected size ({actual_size} bytes, expected {size}).")

                def read_file(p: Path = path) -> Iterable[bytes]:
                    with p.open("rb") as f:
                        while chunk := f.read(CHUNK):
                            yield chunk

                part = _stage_verified_file(
                    read_file(),
                    folder,
                    name,
                    size,
                    sha,
                    lambda got, d=done: progress(min(1.0, (d + got) / total)),
                )
                staged.append((part, folder / name))
                done += size
        elif src.is_file() and zipfile.is_zipfile(src):
            try:
                zf_cm = zipfile.ZipFile(src, "r")
            except zipfile.BadZipFile as exc:
                raise LocalSpeechError("The selected archive is not a valid .zip file.") from exc
            with zf_cm as zf:
                members: dict[str, zipfile.ZipInfo] = {}
                top_dirs: set[str] = set()
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    # Ignore Unix symlinks inside archives so they can never impersonate weight files.
                    if ((info.external_attr >> 16) & 0o170000) == 0o120000:
                        continue
                    norm = _normalize_zip_name(info.filename)
                    if norm is None:
                        continue
                    members.setdefault(norm, info)
                    if "/" in norm:
                        top_dirs.add(norm.split("/", 1)[0])
                    else:
                        top_dirs.add("")
                top_prefix = next(iter(top_dirs)) if len(top_dirs) == 1 and "" not in top_dirs else None
                matched: dict[str, zipfile.ZipInfo] = {}
                missing = []
                for name, (remote, _, _) in model.files.items():
                    info = _find_zip_member(members, top_prefix, model.folder, name, remote)
                    if info is None:
                        missing.append(name)
                    else:
                        matched[name] = info
                if missing:
                    raise LocalSpeechError(f"Missing required model file(s): {', '.join(missing)}")
                for name, (_, size, sha) in model.files.items():
                    info = matched[name]
                    if info.file_size > size:
                        raise LocalSpeechError(f"File {name} is larger than expected ({size} bytes).")
                    if info.file_size != size:
                        raise LocalSpeechError(
                            f"File {name} has unexpected size ({info.file_size} bytes, expected {size})."
                        )

                    def read_zip(member: zipfile.ZipInfo = info) -> Iterable[bytes]:
                        try:
                            with zf.open(member, "r") as f:
                                while chunk := f.read(CHUNK):
                                    yield chunk
                        except (zipfile.BadZipFile, RuntimeError, zlib.error) as exc:
                            raise LocalSpeechError("The selected .zip archive is unreadable or encrypted.") from exc

                    part = _stage_verified_file(
                        read_zip(),
                        folder,
                        name,
                        size,
                        sha,
                        lambda got, d=done: progress(min(1.0, (d + got) / total)),
                    )
                    staged.append((part, folder / name))
                    done += size
        else:
            raise LocalSpeechError("Select a folder containing the model files or a .zip archive.")

        for part, target in staged:
            _replace_file(part, target)
    except OSError as exc:
        for part, _ in staged:
            part.unlink(missing_ok=True)
        raise LocalSpeechError(f"Cannot import the speech model: {exc.strerror or exc}") from exc
    except BaseException:
        for part, _ in staged:
            part.unlink(missing_ok=True)
        raise
    return folder


def remove(spec: str) -> None:
    folder = model_dir(spec)
    for attempt in range(5):
        try:
            shutil.rmtree(folder)
            return
        except FileNotFoundError:
            if not folder.exists():
                return
            raise LocalSpeechError("Cannot remove the speech model: file not found") from None
        except PermissionError as exc:
            if getattr(exc, "winerror", None) in (5, 32) and attempt < 4:
                time.sleep(0.05 * (attempt + 1))
                continue
            raise LocalSpeechError(f"Cannot remove the speech model: {exc.strerror or exc}") from exc
        except OSError as exc:
            raise LocalSpeechError(f"Cannot remove the speech model: {exc.strerror or exc}") from exc


def _replace_file(part: Path, target: Path) -> None:
    """Atomically move `part` into place, retrying briefly on Windows file-lock errors."""
    for attempt in range(5):
        try:
            part.replace(target)
            return
        except PermissionError as exc:
            if getattr(exc, "winerror", None) not in (5, 32) or attempt == 4:
                raise
            time.sleep(0.05 * (attempt + 1))


# Windows CRT locale names returned by `locale.getlocale()` (e.g. "Chinese (Simplified)_China").
_WIN_LOCALE_LANG = {
    "english": "en",
    "chinese": "zh",
    "german": "de",
    "french": "fr",
    "spanish": "es",
    "japanese": "ja",
    "korean": "ko",
    "portuguese": "pt",
    "russian": "ru",
    "italian": "it",
    "arabic": "ar",
    "hindi": "hi",
    "dutch": "nl",
    "polish": "pl",
    "swedish": "sv",
    "turkish": "tr",
}


def language(supported: tuple[str, ...]) -> str:
    """The user's first preferred language the model knows, else its first."""
    wanted = [os.environ.get("FREEFALL_SPEECH_LANGUAGE", "")]
    if sys.platform == "darwin":
        try:
            from Foundation import NSLocale

            wanted += list(NSLocale.preferredLanguages())
        except ImportError:
            pass
    wanted.append(os.environ.get("LANG", ""))
    try:
        loc = locale.getlocale()[0]
        if loc:
            wanted.append(loc)
    except ValueError:
        pass
    for tag in wanted:
        head = tag.replace("_", "-").split("-")[0].strip().lower()
        base = head.split("(", 1)[0].strip()
        code = _WIN_LOCALE_LANG.get(base, head)
        if code in supported:
            return code
    return supported[0]


class Model:
    def __init__(self, spec: str):
        import numpy as np
        import onnx_asr
        import onnxruntime as ort

        m = MODELS[spec]
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = min(THREADS, os.cpu_count() or 1)
        opts.log_severity_level = 3
        self.np, self.spec = np, spec
        self.options = {"language": language(m.languages)} if m.languages else {}
        self.asr = onnx_asr.load_model(
            m.kind, str(model_dir(spec)), quantization=m.variant, sess_options=opts, providers=["CPUExecutionProvider"]
        )

    def transcribe(self, pcm: bytes, rate: int, language_hint: str = "") -> str:
        np = self.np
        wave = np.frombuffer(pcm[: len(pcm) // 2 * 2], np.int16).astype(np.float32) / 32768
        if rate != RATE and len(wave):
            at = np.arange(int(len(wave) * RATE / rate)) * rate / RATE
            wave = np.interp(at, np.arange(len(wave)), wave).astype(np.float32)
        if len(wave) < RATE // 10:
            return ""
        # The loaded model is shared. Override its default only for this utterance.
        options = {"language": language_hint} if language_hint in MODELS[self.spec].languages else self.options
        return str(self.asr.recognize(wave, sample_rate=RATE, **options)).strip()


_model: Model | None = None
_lock = threading.Lock()  # one load, and one utterance at a time


def _run(spec: str, pcm: bytes | None, rate: int = RATE, language_hint: str = "") -> str:
    global _model
    with _lock:
        if _model is None or _model.spec != spec:
            if why := problem(spec):
                raise LocalSpeechError(why)
            _model = None  # free the other one first
            _model = Model(spec)
        return _model.transcribe(pcm, rate, language_hint) if pcm is not None else ""


def preload(spec: str, *, on_problem: Callable[[str], None] | None = None) -> None:
    """Load the model in the background, so startup and the first request do not wait (#2533)."""

    def load() -> None:
        if why := problem(spec):
            if on_problem is not None:
                on_problem(why)
            return
        _run(spec, None)

    threading.Thread(target=load, name="speech-model", daemon=True).start()


class LocalTranscription:
    def __init__(self, spec: str, language_hint: str = ""):
        self.name = spec
        self.language_hint = language_hint
        self.last_ms = 0.0

    async def warm(self) -> None:
        """Load the model now (seconds), so the first request does not wait."""
        await asyncio.to_thread(_run, self.name, None)

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        t0 = time.perf_counter()
        text = await asyncio.to_thread(_run, self.name, pcm, rate, self.language_hint)
        self.last_ms = (time.perf_counter() - t0) * 1000
        return text
