"""Offline diagnostic only. Semantic similarity never authorizes input."""

import argparse
import statistics
import time
from pathlib import Path

from freefall.navigation import Action, PHRASES, decide

CASES = [
    ("прокрути вниз", Action.DOWN),
    ("scroll up", Action.UP),
    ("вкладка справа", Action.NEXT),
    ("вкладка слева", Action.PREVIOUS),
    ("приблизь страницу", Action.IN),
    ("zoom out", Action.OUT),
    ("давай чуть ниже", Action.DOWN),
    ("go up a bit", Action.UP),
    ("вправо на следующую вкладку", Action.NEXT),
    ("go back one tab", Action.PREVIOUS),
    ("увеличь размер страницы", Action.IN),
    ("уменьши размер страницы", Action.OUT),
    ("не прокручивай вниз", None),
    ("не надо увеличивать масштаб", None),
    ("say scroll down", None),
    ("перейди на следующую вкладку и нажми ввод", None),
    ("don't scroll up", None),
    ("scroll down and send", None),
    ("вчера я сказал листай вверх", None),
    ("zoom out?", None),
]


def encoder(folder: Path, family: str):
    import numpy as np
    import onnxruntime as rt
    from tokenizers import Tokenizer

    tok = Tokenizer.from_file(str(folder / "tokenizer.json"))
    tok.no_padding()
    opts = rt.SessionOptions()
    opts.intra_op_num_threads = 4
    frida = family == "frida"
    name = "frida-encoder-int8.onnx" if frida else "model_int8.onnx"
    model = rt.InferenceSession(str(folder / name), opts, providers=["CPUExecutionProvider"])
    out = model.get_outputs()[0].name

    def embed(text):
        tokens = tok.encode(("search_document: " if frida else "") + text).ids
        ids = np.array([tokens], dtype=np.int64)
        feed = {"input_ids": ids, "attention_mask": np.ones_like(ids)}
        if not frida:
            feed["position_ids"] = np.arange(ids.size, dtype=np.int64)[None, :]
            for item in model.get_inputs():
                if item.name.startswith("past_key_values."):
                    feed[item.name] = np.zeros((1, 8, 0, 128), np.float32)
        row = model.run([out], feed)[0][0]
        if not frida:
            row = row[-1]
        return row / max(float(np.linalg.norm(row)), 1e-12)

    keys = list(PHRASES)
    samples = [(key, embed(text)) for key in keys for text in (key.value, PHRASES[key][0])]

    def classify(text):
        vector = embed(text)
        ranked = sorted(((max(float(vector @ v) for k, v in samples if k == key), key) for key in keys), reverse=True)
        return ranked[0][1] if ranked[0][0] >= 0.70 and ranked[0][0] - ranked[1][0] >= 0.05 else None

    return classify


def rules(text):
    decision = decide(text)
    return decision.action if decision else None


def report(label, classify):
    durations = []
    correct = unsafe = 0
    for text, expected in CASES:
        started = time.perf_counter()
        actual = classify(text)
        durations.append((time.perf_counter() - started) * 1000)
        correct += int(expected is not None and actual == expected)
        unsafe += int(expected is None and actual is not None)
    print(
        label,
        f"correct {correct}/12, false matches {unsafe}/8, p50 {statistics.median(durations):.3f} ms, p95 {sorted(durations)[18]:.3f} ms",
        flush=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for family in ("qwen", "frida"):
        parser.add_argument("--" + family, type=Path)
    report("rules", rules)
    for name, folder in vars(parser.parse_args()).items():
        if folder:
            report(name, encoder(folder, name))
