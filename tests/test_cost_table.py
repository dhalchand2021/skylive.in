"""Offline unit tests for scripts/generate_cost_table.py."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = REPO_ROOT / "scripts" / "generate_cost_table.py"


def _load_cost_module():
    spec = importlib.util.spec_from_file_location("generate_cost_table", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_cost_script_two_row_data_file(tmp_path: Path) -> None:
    mod = _load_cost_module()
    two_row_data = {
        "workload": {
            "description": "Synthetic two-row test workload.",
            "requests_per_hour": 10,
            "frames_per_turn": 1,
            "tokens_per_frame": 1000,
            "text_input_tokens_per_request": 1000,
            "output_tokens_per_request": 500,
            "decider_checks_per_hour": 50,
            "decider_input_tokens": 200,
            "decider_output_tokens": 100,
            "speech_minutes_per_hour": 10,
        },
        "models": [
            {
                "role": "planner",
                "provider": "CloudCo",
                "model": "cloudco:fast",
                "input_per_1m_usd": 2.0,
                "output_per_1m_usd": 10.0,
                "image_token_multiplier": 1.5,
                "local": False,
                "source_url": "https://example.com/pricing",
                "price_date": "2026-12-16",
                "notes": "Paid cloud planner",
            },
            {
                "role": "planner",
                "provider": "Local",
                "model": "ollama:vision",
                "input_per_1m_usd": 0.0,
                "output_per_1m_usd": 0.0,
                "image_token_multiplier": 1.0,
                "local": True,
                "source_url": "https://ollama.com/",
                "price_date": "2026-12-16",
                "notes": "Runs locally on 16 GB+ Apple Silicon",
            },
        ],
    }

    # Planner input (1.5x image multiplier): 10 * (1000 + 1*1000*1.5) = 25,000 tokens
    # Planner output: 10 * 500 = 5,000 tokens
    # CloudCo cost: 0.025 * $2.00 + 0.005 * $10.00 = $0.10
    p_in, p_out = mod.compute_planner_tokens(two_row_data["workload"], 1.5)
    assert (p_in, p_out) == (25_000, 5_000)
    assert mod.compute_hourly_cost(two_row_data["workload"], two_row_data["models"][0]) == pytest.approx(0.10)
    assert mod.compute_hourly_cost(two_row_data["workload"], two_row_data["models"][1]) == 0.0

    # Decider and speech roles compute independently
    decider_entry = {"role": "decider", "input_per_1m_usd": 1.0, "output_per_1m_usd": 4.0, "local": False}
    # 50 * 200 = 10,000 in ($0.01) + 50 * 100 = 5,000 out ($0.02) = $0.03
    assert mod.compute_hourly_cost(two_row_data["workload"], decider_entry) == pytest.approx(0.03)

    speech_entry = {"role": "speech", "speech_per_min_usd": 0.003, "local": False}
    assert mod.compute_hourly_cost(two_row_data["workload"], speech_entry) == pytest.approx(0.03)

    data_file = tmp_path / "cost_data.json"
    out_file = tmp_path / "COSTS.md"
    data_file.write_text(json.dumps(two_row_data), encoding="utf-8")

    assert mod.main(["--data", str(data_file), "--output", str(out_file)]) == 0
    rendered = out_file.read_text(encoding="utf-8")
    assert "`cloudco:fast`" in rendered
    assert "**$0.10/hr**" in rendered
    assert "[pricing](https://example.com/pricing) (2026-12-16)" in rendered
    assert "`ollama:vision`" in rendered
    assert "**$0.00/hr**" in rendered
    assert mod.main(["--data", str(data_file), "--output", str(out_file), "--check"]) == 0


def test_checked_in_cost_doc_is_in_sync() -> None:
    mod = _load_cost_module()
    assert mod.main(["--check"]) == 0
