"""Optional evaluation adapters: OSWorld, ScreenSpot and Windows Agent Arena.

The built-in harness needs none of them: it runs its own deterministic
fixtures on Windows and macOS. Each adapter is an optional implementation of
`Adapter` that can load recorded traces produced elsewhere and hand them to
the same scorer and replay path. Importing this module never imports an
external dataset package; an adapter reports itself unavailable with a clear
message when its optional dependency is missing.
"""

from __future__ import annotations

import importlib.util
import json
import os
from abc import ABC, abstractmethod
from pathlib import Path

from .replay import load_traces


class AdapterUnavailable(RuntimeError):
    """An optional adapter or its recorded input is not available here."""


class Adapter(ABC):
    """The optional interface external evaluation suites implement."""

    name = ""
    description = ""
    optional_dependency = ""

    def available(self) -> bool:
        return True

    @abstractmethod
    def load(self, path: str | Path | None = None) -> list[dict]:
        """Return full evaluation traces to score and replay."""


class RecordedTraceAdapter(Adapter):
    """Load a JSON/JSONL file of recorded traces in the harness's schema."""

    def load(self, path: str | Path | None = None) -> list[dict]:
        if path is None:
            raise AdapterUnavailable(
                f"{self.name} adapter: pass --adapter-path with a recorded trace JSON "
                f"(optional dependency: {self.optional_dependency or 'none'})"
            )
        p = Path(path).expanduser()
        if not p.is_file():
            raise AdapterUnavailable(f"{self.name} adapter: no such file {p}")
        try:
            text = p.read_text(encoding="utf-8")
            if p.suffix == ".jsonl":
                traces = []
                for line in text.splitlines():
                    line = line.strip()
                    if line:
                        traces.extend(load_traces(json.loads(line)))
                return traces
            return load_traces(json.loads(text))
        except (OSError, ValueError) as exc:
            raise AdapterUnavailable(f"{self.name} adapter: cannot read {p.name}: {exc}") from exc


class OSWorldAdapter(RecordedTraceAdapter):
    name = "osworld"
    description = "OSWorld task traces (optional; no package is needed for the built-in harness)"
    optional_dependency = "OSWorld desktop_env"

    def available(self) -> bool:
        return bool(os.environ.get("OSWORLD_HOME")) or importlib.util.find_spec("desktop_env") is not None


class ScreenSpotAdapter(RecordedTraceAdapter):
    name = "screenspot"
    description = "ScreenSpot grounding traces (optional; no package is needed for the built-in harness)"
    optional_dependency = "ScreenSpot dataset"

    def available(self) -> bool:
        return bool(os.environ.get("SCREENSPOT_PATH")) or importlib.util.find_spec("screenspot") is not None


class WindowsAgentArenaAdapter(RecordedTraceAdapter):
    name = "windows_agent_arena"
    description = "Windows Agent Arena traces (optional; no package is needed for the built-in harness)"
    optional_dependency = "Windows Agent Arena"

    def available(self) -> bool:
        return bool(os.environ.get("WAA_PATH")) or importlib.util.find_spec("windows_agent_arena") is not None


ADAPTERS: dict[str, Adapter] = {
    "osworld": OSWorldAdapter(),
    "screenspot": ScreenSpotAdapter(),
    "windows_agent_arena": WindowsAgentArenaAdapter(),
}
ADAPTER_ALIASES = {"windows-agent-arena": "windows_agent_arena", "windows_agent_arena": "windows_agent_arena"}


def get_adapter(name: str) -> Adapter:
    key = ADAPTER_ALIASES.get(name.strip().lower(), name.strip().lower())
    adapter = ADAPTERS.get(key)
    if adapter is None:
        raise AdapterUnavailable(f"unknown evaluation adapter {name!r} ({', '.join(ADAPTERS)})")
    return adapter
