# Windows voice preview

This integration branch combines Freefall PRs #277, #1181 and #1315.
Use Python 3.12 and install the optional features in this checkout:

```powershell
python -m pip install -e ".[desktop,gigaam,gigaam-stream,gigaam-gguf,local-stt]"
python -m freefall.desktop
```

Set the paths described in the README or select an individual GigaAM profile
and choose **Управление** to select its directory. For the streaming ONNX
export use one fixed context per directory. The tested 160 ms configuration
uses the official v4_rnnt model with
`model.to_onnx(dir_path="fixed160", streaming=True, future_context_ms=160, dynamic_context=False)`.
Only load trusted model files. The GGUF loader checks the published digests.
Parakeet and Whisper use the existing installer. Removing a model through
this UI is limited to the built-in model's named files.

## Operation

* Hold Ctrl+Shift+Space to dictate, release to finalize. Esc cancels recording.
  Limit 30 seconds. **Копировать** copies the transcript. No automatic paste.
* **Прогреть** loads the chosen model on silence, without opening the microphone.
  Auto picks Dev for known developer executables and streaming v4 otherwise.
  Warming Auto prepares the streaming profile. Switching models incurs a cold start.
* **Одна команда** enables a separate one-shot mode. Press the shortcut once.
  It listens for up to 10 seconds, ending on the first recognized utterance
  or a stable scroll. An early scroll discards the rest of the sentence.
  Each vote requires a different encoder position. Two polls of one packet
  do not count twice. This mode requires the streaming profile.
* Navigation is off on launch. Enabling it allows one scroll, tab change or
  zoom command per request. A changed window or focused element cancels
  dispatch. The Python CLI uses its normal screen capture, safety and input
  paths. The current implementation starts a child process for each action.
  The reported recognition timings exclude child startup, UI dispatch and rendering.
  Keep navigation off when dictating text. Unrecognized phrases stay text.
* The tray menu can reopen or exit the client. Startup is opt-in. The server
  button checks only the Ollama and LM Studio loopback model lists. It does
  not connect a planner or forward audio, text or screenshots to those servers.

## Offline diagnostics

Run `python benchmarks/navigation_local.py` for the six bounded actions.
The optional `--qwen DIR` and `--frida DIR` paths use local ONNX Runtime,
NumPy and tokenizers 0.22.2. The tested snapshots were
[Qwen3 0.6B INT8](https://huggingface.co/onnx-community/Qwen3-Embedding-0.6B-ONNX/tree/c25a394dd583836952667c12f008335071b3f43d)
(model_int8.onnx and tokenizer.json in one directory) and
[FRIDA INT8](https://huggingface.co/OShapovalov/frida-onnx-int8/tree/8c1ba6091bb395acff08e0921cd88fe9ad8a472b)
(graph, data and tokenizer). This tiny diagnostic includes known phrases and
paraphrases. Fixed thresholds are illustrative. No similarity result authorizes input.
