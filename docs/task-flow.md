# Freefall task flow

## Main path

1. `src/freefall/__main__.py` calls the CLI entry point in `cli.py`.
2. The CLI processes the task and configuration. Text and optional speech
   inputs are handled through the CLI and `audio/`.
3. `providers/__init__.py` selects an adapter from a vendor and model name.
   Ollama uses `providers/openai_compatible.py`.
4. `brain/loop.py` runs the task. It builds context with `brain/prompt.py`,
   receives streamed model output and processes command lines.
5. `capture/` supplies screen frames. `act/` contains the execution
   backends. The dry-run backend records proposed input without applying it.
6. The brain can request another turn using updated context and returns a
   result with a status and summary. A say-only response can return `asked`.

## What was verified locally

The Ollama adapter described a synthetic image correctly with
`qwen2.5vl:7b`. An end-to-end dry-run using the same image also returned the
correct description. Model responses can vary between runs.

## Windows scope

The README describes Windows as a preview. Screen capture and dry-run were
observed on this machine. These checks do not establish compatibility with
every application or validate the installer. See
[Windows local development](windows-local-development.md) for setup and tests.
