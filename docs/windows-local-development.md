# Windows local development

## Environment

Use Windows PowerShell 5.1 and the project's Python 3.13 virtual environment.
The verified local model was `qwen2.5vl:7b` through Ollama on port 11434.
Windows support is described as a preview in the project README.

## Check the local setup

From PowerShell, run

```powershell
Set-Location (Join-Path $HOME "src\freefall")
.\.venv313\Scripts\python.exe --version
.\.venv313\Scripts\python.exe -m pip check
ollama list
```

A model name must match the name shown by `ollama list` exactly.

## Functional checks

```powershell
.\.venv313\Scripts\python.exe -m pytest tests/test_cli_task_input.py tests/test_canary_language.py tests/test_commands.py -q -p no:cacheprovider
.\.venv313\Scripts\python.exe -m pytest tests/test_wake_word.py tests/test_live.py tests/test_voice_local.py tests/test_speech_fallback.py tests/test_voice_partial_cancel.py tests/test_voice_e2e.py -q -p no:cacheprovider
```

## Voice and wake word

Voice commands require the configured wake word (default: `Freefall`, configurable via `wake_word` in `config.toml` or `FREEFALL_WAKE_WORD`), except standalone stop words (`stop`, `cancel`, etc.), which still interrupt an active task.

For fully local voice transcription, install the `local-stt` extra and a local speech model (`parakeet:v3`, `canary:180m-flash`, `whisper:small`, or `whisper:turbo`) or run a loopback `whisper-local` server on `127.0.0.1`. Live mode (`GeminiLiveBackend`) buffers incremental `inputTranscription` chunks and requires a completed wake-word transcript before dispatching tool calls.

The optional vision smoke test generates its own image and calls the local
Ollama model. It requires the model to be installed and Ollama to be running.

```powershell
$env:FREEFALL_TEST_LOCAL_VISION = '1'
.\.venv313\Scripts\python.exe -m pytest tests/test_local_ollama_vision.py -q -p no:cacheprovider
Remove-Item Env:\FREEFALL_TEST_LOCAL_VISION
```

## Dry-run

```powershell
.\.venv313\Scripts\python.exe -m freefall run --provider "ollama:qwen2.5vl:7b" --text "Describe the current screen"
```

Dry-run captures the screen and sends it to the selected model. This example
uses the local Ollama endpoint. Avoid displaying sensitive information.
Proposed actions are logged without being applied. A say-only response can
end with status `asked`.

## Known limits

A successful synthetic vision test does not establish accuracy on every screen.
If Ollama's local runner crashes with a CUDA initialization error (`HTTP 500`),
restart Ollama or set `OLLAMA_NUM_GPU=0` before starting `ollama serve` for CPU
fallback.
Windows installation and packaging verification remain unresolved in the
historical test reports. The complete suite has not been verified after the
recent focused changes.
