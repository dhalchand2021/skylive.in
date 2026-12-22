"""Speech-to-text on this computer. The downloadable models use onnx-asr
and ONNX Runtime on the CPU. On Apple silicon, `parakeet:coreml` opts into
a native helper and a separately provisioned, read-only model cache.

Downloadable specs: `parakeet:v3`, `canary:180m-flash`, `whisper:small`, `whisper:turbo`.
Each is fetched once with `freefall speech-model install <spec>`, pinned to
one revision and checked against the hashes below. After that nothing leaves
the machine to transcribe.

ONNX needs the `local-stt` extra (onnx-asr, onnxruntime, numpy). Freefall.dmg's
brain ships with it (hashed in scripts/brain-lock.txt) and install.sh adds it
on Python 3.12 or 3.13. Nothing installs Python packages at runtime: only
the model files are downloaded, each checked against its SHA-256.
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib.metadata
import os
import platform
import shutil
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

import httpx

from . import coreml_worker

RATE = 16_000
THREADS = 4  # more is slower for Parakeet on the machines measured
CHUNK = 1 << 20


UNSUPPORTED = (
    "On-device speech needs Python 3.12 or 3.13; Freefall runs on "
    f"{sys.version_info[0]}.{sys.version_info[1]} here. Install Python 3.13, delete the .venv folder in the Freefall folder, then run: make app"
)


NO_RUNTIME = (
    "On-device speech is not part of this brain (the local-stt extra). Freefall.dmg includes it; "
    "for a source install with Python 3.12 or 3.13, run in the Freefall folder: make app"
)


class LocalSpeechError(RuntimeError):
    """The local model cannot run. The message is for the user.

    `detail`: the whole reason, for brain.log, when the message is the short
    line push to talk shows (the app's overlay fits 40 characters)."""

    def __init__(self, message: str, detail: str | None = None):
        super().__init__(message)
        self.detail = detail or message


@dataclass(frozen=True)
class LocalModel:
    folder: str
    repo: str
    revision: str
    files: dict[str, tuple[str, int, str]]  # saved name: (name in the repo, bytes, sha256)
    kind: str  # onnx-asr's model type
    variant: str  # the file name suffix onnx-asr looks for
    languages: tuple[str, ...] = ()  # must be told the language, one of these; () detects it
    # Older revisions that also serve some of these exact files, tried in order
    # when `revision` answers 404 or other bytes: upstream repos rewrite their
    # history, and the hashes, not the revision, decide what is installed.
    older: tuple[str, ...] = ()


MODELS = {
    # 0.3.0 pinned 36f28a2, which upstream removed on 17 Dec 2026. 676e7df
    # serves the same four files byte for byte.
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
        older=(
            "52f237ef8ceb35228717b31a9f689eec2b5d704b",  # config.json and vocab.txt
            "30888a17aa193ffcca9f8c9348bc03cee370bcc5",  # vocab.txt and both weights
        ),
    ),
    # The int8 encoder invents text on CPUs without VNNI (Intel Macs), so this
    # pairs the full-precision encoder with the int8 decoder. 0.3.0 pinned
    # a9b578f, which upstream removed; no revision left serves its weights, so
    # these are a5a8427's re-exported weights (checked by transcribing).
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
COREML = "parakeet:coreml"
_COREML_HASHES = Path(__file__).with_name("parakeet_coreml.sha256")
ONNX_REQUIREMENTS = "The ONNX fallback needs Python 3.12 or 3.13 and the local-stt extra."


def is_local(spec: str) -> bool:
    return spec == COREML or spec in MODELS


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


def runtime_available() -> bool:
    """Whether the `local-stt` extra is installed. pip and uv write INSTALLER
    after a package's files, so an interrupted install does not count."""
    try:
        return all(
            importlib.metadata.distribution(d).read_text("INSTALLER") for d in ("onnx-asr", "onnxruntime", "numpy")
        )
    except importlib.metadata.PackageNotFoundError:
        return False


def _coreml_setup(*, verify: bool) -> tuple[Path, Path]:
    major = platform.mac_ver()[0].partition(".")[0]
    if sys.platform != "darwin" or platform.machine() != "arm64" or not major.isdecimal() or int(major) < 14:
        raise LocalSpeechError("Parakeet Core ML needs macOS 14 or later on Apple silicon.")

    # Keep the venv's bin directory even when its Python is a symlink. Never
    # search PATH or the working directory for a program that receives audio.
    directory = Path(sys.executable).parent
    if directory.parts[-5:] == ("Contents", "Resources", "brain", "python", "bin"):
        directory = directory.parents[3] / "MacOS"
    helper = directory / "freefall-parakeet"
    if not helper.is_absolute() or not helper.is_file() or not os.access(helper, os.X_OK):
        raise LocalSpeechError("Missing freefall-parakeet helper. For a source install run make parakeet-coreml.")

    try:
        location = os.environ.get("FREEFALL_PARAKEET_COREML_DIR")
        folder = Path(location or "~/Library/Application Support/FluidAudio/Models/parakeet-tdt-0.6b-v3").expanduser()
        lines = _COREML_HASHES.read_text(encoding="utf-8").splitlines()
        files = {name: digest for digest, name in (line.split() for line in lines)}
        if len(files) != 20:  # four compiled models and the vocabulary
            raise ValueError
        for name, digest in files.items():
            path = folder / name
            if not path.is_file():
                raise ValueError
            if verify:
                with path.open("rb") as f:
                    if hashlib.file_digest(f, "sha256").hexdigest() != digest:
                        raise ValueError
    except (OSError, ValueError, RuntimeError) as exc:
        raise LocalSpeechError("Check the pinned Parakeet model files in FREEFALL_PARAKEET_COREML_DIR.") from exc
    return helper, folder


def coreml_problem(*, verify: bool = False) -> str | None:
    """Check native support alone. Hash the files at load time and on request."""
    try:
        _coreml_setup(verify=verify)
    except LocalSpeechError as exc:
        return str(exc)
    return None


def _fallback_problem() -> str | None:
    # A working native installation can use a Python without ONNX wheels.
    # Don't advise deleting its virtual environment to enable fallback.
    issue = problem(DEFAULT)
    return ONNX_REQUIREMENTS if issue in (UNSUPPORTED, NO_RUNTIME) else issue


def problem(spec: str) -> str | None:
    """Why this model cannot run now and what to do about it, or None."""
    if spec == COREML:
        if (issue := coreml_problem()) and (fallback := _fallback_problem()):
            return f"{issue} Local fallback unavailable. {fallback}"
        return None
    fix = f"Download it in Settings > Voice, or run: freefall speech-model install {spec}"
    if not python_supported():
        return UNSUPPORTED
    if not runtime_available():
        return NO_RUNTIME
    if not installed(spec):
        return f"The speech model {spec} is not downloaded. {fix}"
    return None


def downloaded(exclude: str = "") -> str | None:
    """A speech model on this computer that can run now, other than `exclude`:
    push to talk's fallback when the configured speech-to-text cannot work."""
    # The native recognizer already tried the local ONNX version before
    # passing an error back to the session. Give other installed models a turn.
    if exclude == COREML:
        exclude = DEFAULT
    for spec in MODELS:
        if spec != exclude and problem(spec) is None:
            return spec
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
                    if digest.hexdigest() != sha:
                        return False
                    part.replace(target)
                    return True
                finally:
                    part.unlink(missing_ok=True)

            def read(path: Path) -> Iterable[bytes]:
                with path.open("rb") as f:
                    while chunk := f.read(CHUNK):
                        yield chunk

            sources = [target, *(d / model.folder / remote for d in (other_copies() if copies is None else copies))]
            gone = 0
            revisions = (model.revision, *model.older)
            try:
                ok = any(p.is_file() and p.stat().st_size == size and save(read(p)) for p in sources)
                for revision in () if ok else revisions:
                    with client.stream(
                        "GET", f"https://huggingface.co/{model.repo}/resolve/{revision}/{remote}"
                    ) as resp:
                        if resp.status_code == 404:
                            gone += 1
                            continue
                        resp.raise_for_status()
                        if ok := save(resp.iter_bytes(CHUNK)):
                            break
            except httpx.HTTPError as exc:
                raise LocalSpeechError(
                    f"Download failed ({type(exc).__name__}). Check your connection and try again."
                ) from exc
            if not ok and gone == len(revisions):
                raise LocalSpeechError(
                    f"The file {name} of {spec} is no longer where this version of Freefall downloads it from "
                    "(the model's publisher moved it). Update Freefall, or pick another speech model."
                )
            if not ok:
                raise LocalSpeechError(f"The downloaded file {name} is not the expected one. Try again.")
            done += size
    except OSError as exc:
        raise LocalSpeechError(f"Cannot save the speech model: {exc.strerror or exc}") from exc
    finally:
        if http is None:
            client.close()
    return folder


def remove(spec: str) -> None:
    folder = model_dir(spec)
    try:
        shutil.rmtree(folder)
    except OSError as exc:
        if isinstance(exc, FileNotFoundError) and not folder.exists():
            return
        raise LocalSpeechError(f"Cannot remove the speech model: {exc.strerror or exc}") from exc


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
    for tag in wanted:
        code = tag.replace("_", "-").split("-")[0].lower()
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


class _CoreMLModel:
    """Keep one primed worker. After a failure, stay on local ONNX until a model switch."""

    spec = COREML

    def __init__(self) -> None:
        self.worker: coreml_worker.Worker | None = None
        self.onnx: Model | None = None
        self.reason = "Core ML needs 0.1 to 15 seconds of mono PCM16 at 24 kHz."
        self.reported = ""
        try:
            self.worker = coreml_worker.Worker(*_coreml_setup(verify=True))
        except LocalSpeechError as exc:
            self.reason = str(exc)
        except coreml_worker.WorkerError:
            self.reason = "Could not start the Core ML helper."

    def close(self) -> None:
        if self.worker is not None:
            self.worker.close()
            self.worker = None

    def run(self, pcm: bytes | None, rate: int, language_hint: str) -> str:
        if self.worker is not None:
            if pcm is None:  # already priming
                return ""
            if coreml_worker.supports(pcm, rate):
                try:
                    return self.worker.transcribe(pcm).strip()
                except coreml_worker.WorkerError:
                    self.close()
                    self.reason = "The Core ML helper failed."

        # Retry the whole recording, never a truncated clip. An unsupported
        # format leaves the worker available for the next short command.
        return self.run_onnx(DEFAULT, pcm, rate, language_hint)

    def run_onnx(self, spec: str, pcm: bytes | None, rate: int, language_hint: str) -> str:
        if self.onnx is None or self.onnx.spec != spec:
            why = _fallback_problem() if spec == DEFAULT else problem(spec)
            if why:
                raise LocalSpeechError(f"{self.reason} Local fallback unavailable. {why}")
            self.onnx = None  # keep at most one downloaded model alongside the helper
        try:
            if self.onnx is None:
                self.onnx = Model(spec)
            text = self.onnx.transcribe(pcm, rate, language_hint) if pcm is not None else ""
        except Exception as exc:
            raise LocalSpeechError(f"{self.reason} Check the local {spec} model and try again.") from exc
        if spec == DEFAULT and self.reason != self.reported:  # Session logs other fallbacks
            print(f"{COREML}: {self.reason} Using {spec} on this computer.", file=sys.stderr, flush=True)
            self.reported = self.reason
        return text


_model: Model | _CoreMLModel | None = None
_lock = threading.Lock()  # one load, and one utterance at a time


def _run(spec: str, pcm: bytes | None, rate: int = RATE, language_hint: str = "", *, fallback_for: str = "") -> str:
    global _model
    with _lock:
        # An automatic fallback must preserve both a failed helper's disabled
        # state and a healthy helper that couldn't handle this recording.
        if fallback_for == COREML and isinstance(_model, _CoreMLModel):
            return _model.run_onnx(spec, pcm, rate, language_hint)
        if _model is None or _model.spec != spec:
            if why := problem(spec):
                raise LocalSpeechError(why)
            if isinstance(_model, _CoreMLModel):
                _model.close()
            _model = None  # free the other one first
            _model = _CoreMLModel() if spec == COREML else Model(spec)
        if isinstance(_model, _CoreMLModel):
            return _model.run(pcm, rate, language_hint)
        return _model.transcribe(pcm, rate, language_hint) if pcm is not None else ""


def preload(spec: str) -> None:
    """Load the model in the background, so the first request does not wait."""

    def load() -> None:
        try:
            _run(spec, None)
        except LocalSpeechError as exc:
            print(f"{spec}: {exc.detail}", file=sys.stderr, flush=True)

    if problem(spec) is None:
        threading.Thread(target=load, name="speech-model", daemon=True).start()


class LocalTranscription:
    def __init__(self, spec: str, language_hint: str = ""):
        self.name = spec
        self.language_hint = language_hint
        self.last_ms = 0.0

    async def warm(self) -> None:
        """Load the model now (seconds), so the first request does not wait."""
        await asyncio.to_thread(_run, self.name, None)

    async def transcribe(self, pcm: bytes, rate: int, *, fallback_for: str = "") -> str:
        t0 = time.perf_counter()
        text = await asyncio.to_thread(_run, self.name, pcm, rate, self.language_hint, fallback_for=fallback_for)
        self.last_ms = (time.perf_counter() - t0) * 1000
        return text
