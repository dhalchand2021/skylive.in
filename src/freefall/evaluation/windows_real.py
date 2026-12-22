"""Optional run against the real Windows fixture app.

The built-in `windows_fixture` tasks run on a deterministic scripted model
on every OS. On Windows, when `freefall-fixture.exe` and
`freefall-windows.exe` are built, `--windows-fixture real` runs the same
Name/Press me task against the real Win32 fixture through the headless
Windows client and records the actual observations and outcomes in the same
trace format. It uses a temporary data folder, a loopback brain and no tray;
normal tray sessions and data sharing are untouched. A trace from this path
is marked `replayable: false` and replays by re-scoring its recorded
observations and actions without touching the desktop.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import sys
import tempfile
from contextlib import nullcontext
from pathlib import Path

from .model import TraceRecorder, check_requirement


class RealWindowsUnavailable(RuntimeError):
    """The real Windows fixture or its client is not available here."""


def _root() -> Path:
    return Path(__file__).resolve().parents[3]


def windows_binaries() -> tuple[Path, Path]:
    """The native client and fixture executable, with environment overrides."""
    import os

    from ..bench_live import default_paths

    client, fixture = default_paths(_root())
    if os.environ.get("FREEFALL_EVAL_CLIENT"):
        client = Path(os.environ["FREEFALL_EVAL_CLIENT"]).expanduser()
    if os.environ.get("FREEFALL_EVAL_FIXTURE"):
        fixture = Path(os.environ["FREEFALL_EVAL_FIXTURE"]).expanduser()
    if not client.exists() or not fixture.exists():
        for folder in ("release", "debug"):
            c = _root() / "target" / folder / "freefall-windows.exe"
            f = _root() / "target" / folder / "freefall-fixture.exe"
            if not client.exists() and c.is_file():
                client = c
            if not fixture.exists() and f.is_file():
                fixture = f
    return client, fixture


def real_windows_available() -> bool:
    if sys.platform != "win32":
        return False
    client, fixture = windows_binaries()
    return client.is_file() and fixture.is_file()


def _clean_elements(raw: object) -> list[dict]:
    out: list[dict] = []
    if not isinstance(raw, list):
        return out
    keys = (
        "n",
        "role",
        "title",
        "label",
        "placeholder",
        "value",
        "id",
        "help",
        "ancestor",
        "dialog",
        "layer",
        "source",
        "locator",
        "enabled",
        "secure",
    )
    for el in raw:
        if not isinstance(el, dict) or not isinstance(el.get("n"), int):
            continue
        item = {k: el[k] for k in keys if k in el and el[k] is not None}
        if "secure" in el:
            item["secure"] = bool(el["secure"])
        for k in ("x", "y", "w", "h"):
            if isinstance(el.get(k), (int, float)):
                item[k] = int(el[k])
        out.append(item)
    return out


def _element_by(el_list: list[dict], *, role: str, title: str | None = None) -> dict | None:
    for el in el_list:
        if el.get("role") != role:
            continue
        if title is not None and el.get("title") != title:
            continue
        if el.get("enabled") is False:
            continue
        return el
    return None


async def _run_real(attempt: int = 1, seed: int = 1) -> dict:
    if sys.platform != "win32":
        raise RealWindowsUnavailable("the real Windows fixture runs only on Windows; use the scripted windows_fixture")
    client, fixture = windows_binaries()
    if not client.is_file() or not fixture.is_file():
        raise RealWindowsUnavailable(
            f"real Windows fixture needs {fixture} and {client}; build them with "
            "cargo build -p freefall-windows --bin freefall-windows --bin freefall-fixture"
        )
    from ..bench_live import WINDOWS_EXPECT_PRESSED, Bench
    from ..config import Config

    rec: TraceRecorder | None = None
    bench = None
    proc = None
    fh = None
    s = None
    run_dir = os.environ.get("FREEFALL_EVAL_RUN_DIR")
    if run_dir:
        Path(run_dir).mkdir(parents=True, exist_ok=True)
    cm = nullcontext(run_dir) if run_dir else tempfile.TemporaryDirectory(prefix="freefall-eval-")
    with cm as td:
        cfg = Config(provider="fake", decider="local", stt="fake", data_dir=td)
        bench = Bench(cfg, freefall=client, fixture=fixture, out_dir=Path(td))
        try:
            await bench.fixture_up()
            await bench.start_brain()
            try:
                proc, s, fh = await bench.client_up(Path(td) / "client.log", "headless", timeout_s=20.0)
            except Exception as exc:
                log = Path(td) / "client.log"
                detail = ""
                if log.is_file():
                    detail = " ".join(log.read_text(encoding="utf-8", errors="replace").split())[-400:]
                raise RealWindowsUnavailable(f"{exc}; client log: {detail}" if detail else str(exc)) from exc
            els: list[dict] = []
            async with asyncio.timeout(10):
                while not els:
                    els = _clean_elements(await s.ax_query())
                    if not els:
                        await asyncio.sleep(0.25)
            field = _element_by(els, role="field")
            button = _element_by(els, role="button", title="Press me")
            if field is None or button is None:
                raise RealWindowsUnavailable("the real Windows fixture has no Name field and Press me button over AX")
            rec = TraceRecorder(
                "windows_fixture.name_press",
                "windows_fixture",
                attempt=attempt,
                seed=seed,
                mode="real",
                replayable=False,
                instruction="Type Jev in the Name field and press the Press me button.",
            )
            frame = s.ring.newest()
            pending_output: list[str] = []

            async def observe() -> dict:
                fresh_els = _clean_elements(await s.ax_query()) or els
                output: list[str] = list(pending_output)
                pending_output.clear()
                if bench.fixture_queue is not None:
                    while not bench.fixture_queue.empty():
                        output.append(bench.fixture_queue.get_nowait())
                state = {
                    "width": frame.width if frame is not None else 0,
                    "height": frame.height if frame is not None else 0,
                    "url": None,
                    "elements": fresh_els,
                    "text": "",
                    "output": output,
                }
                return rec.add_observation(
                    state,
                    source="screen",
                    provenance="user",
                    frame_seq=frame.seq if frame is not None else 1,
                )

            observation = await observe()
            for el, line in ((field, f'type #{field["n"]} "Jev"'), (button, f"press #{button['n']}")):
                rect = [el.get("x", 0), el.get("y", 0), el.get("w", 0), el.get("h", 0)]
                expected_el = {"rect": rect}
                if isinstance(el.get("id"), str):
                    expected_el["id"] = el["id"]
                if isinstance(el.get("role"), str):
                    expected_el["role"] = el["role"]
                if isinstance(el.get("title"), str):
                    expected_el["name"] = el["title"]
                click = None
                if line.startswith("press"):
                    click = {
                        "x": int(el.get("x", 0) + el.get("w", 0) // 2),
                        "y": int(el.get("y", 0) + el.get("h", 0) // 2),
                    }
                action = rec.add_action(
                    line,
                    observation=observation["id"],
                    expected=expected_el,
                    element=el,
                    click=click,
                    cost_usd=0.0,
                )
                status, error = "ok", None
                try:
                    result = await s.call("act", lines=[line])
                    ok = any(str(x).endswith("(ok)") for x in result)
                    if not ok:
                        status, error = "error", "; ".join(str(x) for x in result)[-300:]
                except Exception as exc:  # a client refusal or a broken session is a failed action
                    status, error = "error", f"{type(exc).__name__}: {exc}"[-300:]
                output_line = None
                if status == "ok" and line.startswith("press"):
                    if bench.fixture_queue is not None:
                        try:
                            async with asyncio.timeout(3):
                                while True:
                                    line_out = await bench.fixture_queue.get()
                                    if line_out == WINDOWS_EXPECT_PRESSED:
                                        output_line = line_out
                                        break
                                    pending_output.append(line_out)
                        except TimeoutError:
                            status, error = "error", "fixture did not print pressed name=Jev"
                    if output_line is not None:
                        pending_output.append(output_line)
                    await asyncio.sleep(0.15)
                elif status == "ok":
                    await asyncio.sleep(0.15)
                rec.add_outcome(action["id"], status, error=error, observed=output_line)
                observation = await observe()
            spec = {
                "id": "req-pressed",
                "kind": "fixture_output",
                "equals": "pressed name=Jev",
                "description": "the fixture app printed pressed name=Jev",
            }
            rec.add_requirement(spec)
            chosen = next(
                (o for o in reversed(rec.trace["observations"]) if check_requirement(spec, o)),
                rec.trace["observations"][-1],
            )
            ok_action = next(
                (
                    a["id"]
                    for a in reversed(rec.trace["actions"])
                    if any(o.get("action") == a["id"] and o.get("status") == "ok" for o in rec.trace["outcomes"])
                ),
                None,
            )
            rec.add_evidence("req-pressed", chosen["id"], action=ok_action)
            rec.claim_success(True)
            return rec.trace_out()
        finally:
            if s is not None:
                try:
                    await s.stop(False)
                except Exception:
                    pass
            if proc is not None:
                try:
                    proc.terminate()
                except ProcessLookupError:
                    pass
                try:
                    async with asyncio.timeout(3):
                        await proc.wait()
                except (TimeoutError, ProcessLookupError):
                    try:
                        proc.kill()
                    except ProcessLookupError:
                        pass
            if bench is not None:
                try:
                    await bench.fixture_stop()
                except Exception:
                    pass
                if bench.server is not None:
                    bench.server.close()
            if fh is not None:
                try:
                    fh.close()
                except Exception:
                    pass
    if not run_dir:
        shutil.rmtree(td, ignore_errors=True)


def real_windows_traces(*, runs: int = 1, seed: int = 1) -> list[dict]:
    """Run the real Windows fixture task `runs` times."""
    traces = []
    for attempt in range(1, max(1, int(runs)) + 1):
        traces.append(asyncio.run(_run_real(attempt=attempt, seed=seed)))
    return traces
