# Local speech runtime

Freefall's on-device transcription runtime is provided by the `local-stt` optional dependency group. The project pins this group for Python 3.12 and 3.13. Other Python versions do not install these dependencies through the extra.

For a source checkout, use a Python 3.12 or 3.13 virtual environment and install the project with `python -m pip install -e ".[local-stt]"` when installation is authorized. The separate `voice` extra provides live microphone support, which is unnecessary for voice-file transcription. Both can be requested with `python -m pip install -e ".[local-stt,voice]"`.

Runtime packages and model files are separate. Local models must already be available for offline transcription. Model installation downloads files and requires explicit authorization. No packages or models were installed during Phase 6A.
