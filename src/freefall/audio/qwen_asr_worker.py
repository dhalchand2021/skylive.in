"""Persistent local worker process for Qwen3-ASR safetensors models.

Runs inside an environment with ``torch`` and ``qwen-asr`` installed (either the
current Python or an isolated ``FREEFALL_QWEN_ASR_PYTHON`` / ``qwen-asr-venv``).
Loads weights strictly from the SHA-256-verified local model directory
(``local_files_only=True``) so no network access happens at transcription time.

Protocol (UTF-8 JSON lines on stdin -> stdout; diagnostics go to stderr):
  -> {"cmd": "load", "model_dir": "/path/to/model"}
  <- {"ok": true}
  -> {"cmd": "transcribe", "wav_path": "/path/to/clip.wav", "language": "Chinese"}
  <- {"ok": true, "text": "..."}
  -> {"cmd": "quit"}
  <- {"ok": true}
"""

from __future__ import annotations

import io
import json
import os
import sys
from pathlib import Path


def _emit(out_stream, payload: dict[str, object]) -> None:
    try:
        out_stream.write(json.dumps(payload, ensure_ascii=False) + "\n")
        out_stream.flush()
    except BrokenPipeError:
        raise SystemExit(0) from None


def _extract_text(result: object) -> str:
    if isinstance(result, str):
        return result.strip()
    if isinstance(result, list):
        parts: list[str] = []
        for item in result:
            text = getattr(item, "text", None)
            if isinstance(text, str) and text.strip():
                parts.append(text.strip())
            elif isinstance(item, dict) and isinstance(item.get("text"), str) and item["text"].strip():
                parts.append(item["text"].strip())
            elif isinstance(item, str) and item.strip():
                parts.append(item.strip())
        return " ".join(parts).strip()
    text = getattr(result, "text", None)
    if isinstance(text, str):
        return text.strip()
    if isinstance(result, dict) and isinstance(result.get("text"), str):
        return result["text"].strip()
    return str(result).strip() if result else ""


def _from_pretrained_local(cls, path: Path, kwargs: dict[str, object]):
    try:
        return cls.from_pretrained(str(path), **kwargs)
    except TypeError:
        # Older qwen-asr releases may not forward local_files_only; local path +
        # HF_HUB_OFFLINE=1 still keeps loading completely offline.
        fallback_kwargs = {k: v for k, v in kwargs.items() if k != "local_files_only"}
        return cls.from_pretrained(str(path), **fallback_kwargs)


def _load_model(model_dir: str):
    path = Path(model_dir)
    if not path.is_dir():
        raise FileNotFoundError(f"Qwen3-ASR model folder not found: {model_dir}")
    # Keep transformers/HF strictly offline during local inference.
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    import torch
    from qwen_asr import Qwen3ASRModel

    base_kwargs: dict[str, object] = {
        "max_inference_batch_size": 1,
        "max_new_tokens": 512,
        "local_files_only": True,
    }
    if bool(torch.cuda.is_available()):
        dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
        try:
            return _from_pretrained_local(
                Qwen3ASRModel,
                path,
                {**base_kwargs, "dtype": dtype, "device_map": "cuda:0"},
            )
        except Exception as exc:
            # Fall back to CPU automatically on CUDA OOM / unsupported GPU kernels.
            print(
                f"qwen_asr_worker: CUDA load failed ({type(exc).__name__}: {exc}), falling back to CPU",
                file=sys.stderr,
                flush=True,
            )
            try:
                torch.cuda.empty_cache()
            except Exception:
                pass
    return _from_pretrained_local(
        Qwen3ASRModel,
        path,
        {**base_kwargs, "dtype": torch.float32, "device_map": "cpu"},
    )


def main() -> int:
    if isinstance(sys.stdin, io.TextIOWrapper):
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    sys.stdout.flush()
    # Reserve real stdout exclusively for JSON protocol frames; route any library
    # print output from torch/transformers to stderr so it never corrupts JSON.
    proto_fd = os.dup(sys.stdout.fileno())
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    proto_out = os.fdopen(proto_fd, "w", encoding="utf-8", buffering=1)
    model = None
    loaded_dir = ""

    try:
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except ValueError as exc:
                _emit(proto_out, {"ok": False, "error": f"invalid request JSON: {exc}"})
                continue
            if not isinstance(req, dict):
                _emit(proto_out, {"ok": False, "error": "request must be a JSON object"})
                continue
            cmd = req.get("cmd")
            if cmd == "quit":
                _emit(proto_out, {"ok": True})
                return 0
            if cmd == "load":
                target = str(req.get("model_dir") or "").strip()
                if not target:
                    _emit(proto_out, {"ok": False, "error": "missing model_dir"})
                    continue
                try:
                    if model is None or loaded_dir != target:
                        model = _load_model(target)
                        loaded_dir = target
                    _emit(proto_out, {"ok": True})
                except Exception as exc:
                    _emit(proto_out, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
                continue
            if cmd == "transcribe":
                if model is None:
                    _emit(proto_out, {"ok": False, "error": "model is not loaded"})
                    continue
                wav_path = str(req.get("wav_path") or "").strip()
                language = str(req.get("language") or "").strip() or None
                if not wav_path or not Path(wav_path).is_file():
                    _emit(proto_out, {"ok": False, "error": "audio clip not found"})
                    continue
                try:
                    result = model.transcribe(audio=wav_path, language=language)
                    _emit(proto_out, {"ok": True, "text": _extract_text(result)})
                except Exception as exc:
                    _emit(proto_out, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
                continue
            _emit(proto_out, {"ok": False, "error": f"unknown command: {cmd!r}"})
        return 0
    finally:
        try:
            proto_out.close()
        except OSError:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
