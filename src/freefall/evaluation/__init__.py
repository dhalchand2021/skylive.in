"""Deterministic evaluation harness for grounding, task success and cost.

Run it from the CLI (`freefall eval`, `freefall eval replay`). Nothing here
starts a tray session, changes data sharing or needs a model in the built-in
scripted mode; the optional adapters and the real Windows fixture are
imported only when asked for.
"""

from .adapters import (
    ADAPTERS,
    OSWorldAdapter,
    RecordedTraceAdapter,
    ScreenSpotAdapter,
    WindowsAgentArenaAdapter,
    Adapter,
    AdapterUnavailable,
    get_adapter,
)
from .compare import COMPARE_METRICS, compare_files, compare_traces, format_compare, load_saved_file
from .fixtures import FIXTURE_NAMES, FIXTURES, TASKS, FixtureTask, find_task, run_scripted, run_scripted_task, tasks_for
from .model import (
    METRIC_KEYS,
    SCHEMA,
    TRACE_VERSION,
    TraceRecorder,
    aggregate_scores,
    check_requirement,
    evidence_eligible,
    evidence_gate,
    finalize_trace,
    recoveries,
    score_trace,
)
from .replay import ReplayError, load_traces, replay_json, replay_traces, verify_scripted_trace
from .report import build_report
from .windows_real import RealWindowsUnavailable, real_windows_available, real_windows_traces, windows_binaries

__all__ = [
    "ADAPTERS",
    "Adapter",
    "AdapterUnavailable",
    "COMPARE_METRICS",
    "FIXTURE_NAMES",
    "FIXTURES",
    "FixtureTask",
    "METRIC_KEYS",
    "OSWorldAdapter",
    "RealWindowsUnavailable",
    "RecordedTraceAdapter",
    "ReplayError",
    "SCHEMA",
    "ScreenSpotAdapter",
    "TASKS",
    "TRACE_VERSION",
    "TraceRecorder",
    "WindowsAgentArenaAdapter",
    "aggregate_scores",
    "build_report",
    "check_requirement",
    "compare_files",
    "compare_traces",
    "evidence_eligible",
    "evidence_gate",
    "finalize_trace",
    "find_task",
    "format_compare",
    "get_adapter",
    "load_saved_file",
    "load_traces",
    "real_windows_available",
    "real_windows_traces",
    "recoveries",
    "replay_json",
    "replay_traces",
    "run_scripted",
    "run_scripted_task",
    "score_trace",
    "tasks_for",
    "verify_scripted_trace",
    "windows_binaries",
]
