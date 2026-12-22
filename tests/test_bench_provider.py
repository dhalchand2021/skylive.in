"""The provider benchmark can run independently of desktop capture."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from PIL import Image

from freefall import bench_live, cli
from freefall.capture import backends, displays
from freefall.providers import _http


@pytest.mark.parametrize(
    ("options", "statuses", "exit_code", "close_error"),
    [
        ([], (200, 200, 200), 0, None),
        (["--provider-n", "1"], (200,), 0, None),
        (["--provider-n", "2"], (200, 200), 0, None),
        (["--provider-n", "2"], (503, 503), 1, None),
        (["--provider-n", "2"], (503, 200), 1, None),
        (["--provider-n", "2"], (503, 200), 1, httpx.CloseError),
        (["--provider-n", "2"], (200, 200), 0, OSError),
    ],
)
def test_provider_bench_never_opens_capture(monkeypatch, tmp_path, capsys, options, statuses, exit_code, close_error):
    def no_display(*args):
        pytest.fail("provider benchmark tried to open a display")

    def reply(request):
        status = statuses[len(requests)]
        requests.append(json.loads(request.content))
        if status == 503:
            return httpx.Response(503, text="provider unavailable")
        return httpx.Response(200, text='data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n')

    requests = []
    clients = []
    async_client = httpx.AsyncClient

    def make_client(**options):
        transport = httpx.MockTransport(reply)
        if close_error and not clients:
            monkeypatch.setattr(transport, "aclose", AsyncMock(side_effect=close_error("peer disconnected")))
        client = async_client(transport=transport, **options)
        clients.append((client, asyncio.get_running_loop()))
        return client

    monkeypatch.setattr(displays, "pick_display", no_display)
    monkeypatch.setattr(_http.httpx, "AsyncClient", make_client)
    monkeypatch.setattr(_http, "_clients", {})
    monkeypatch.delenv("FREEFALL_OPENAI_COMPATIBLE_BASE_URL", raising=False)
    config = tmp_path / "config.toml"
    config.write_text('[base_urls]\nopenai-compatible = "http://127.0.0.1:9988/v1"\n', encoding="utf-8")

    code = cli.main(
        [
            "bench",
            "provider",
            "--provider",
            "openai-compatible:fixture",
            *options,
            "--config",
            str(config),
        ]
    )

    assert code == exit_code
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == len(requests) == len(statuses)
    for line, status in zip(lines, statuses, strict=True):
        assert ("first token" if status == 200 else "HTTP 503") in line
    assert all(
        request["messages"] == [{"role": "user", "content": "Reply with the single word: ok"}] for request in requests
    )
    assert len(clients) == len({loop for _, loop in clients}) == len(statuses)
    assert all(client.is_closed and loop.is_closed() for client, loop in clients)
    assert not _http._clients


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ([], "requires --provider"),
        (["--provider="], "requires --provider"),
        (["--provider", " \t "], "requires --provider"),
        (["--provider", "fake:test", "--provider-n", "0"], "--provider-n must be positive"),
    ],
)
def test_provider_bench_rejects_incomplete_requests(monkeypatch, args, message, capsys):
    monkeypatch.setattr(cli, "_config_from_args", lambda args: pytest.fail("unexpected provider setup"))
    assert cli.main(["bench", "provider", *args]) == 2
    assert message in capsys.readouterr().err


@pytest.mark.parametrize("flag", ["-n", "--runs"])
@pytest.mark.parametrize("options", [["1"], ["0"], ["10", "--provider-n", "2"]])
def test_provider_bench_rejects_other_sample_counts_before_probing(monkeypatch, capsys, flag, options):
    monkeypatch.setattr(cli, "_config_from_args", lambda args: pytest.fail("unexpected provider setup"))
    assert cli.main(["bench", "provider", "--provider", "fake:test", flag, *options]) == 2
    assert "--provider-n" in capsys.readouterr().err


@pytest.mark.parametrize(("options", "expected"), [([], 10), (["-n", "2"], 2)])
def test_capture_keeps_its_sample_count(monkeypatch, options, expected):
    grab = Mock(return_value=Image.new("RGB", (8, 8)))
    monkeypatch.setattr(cli, "_config_from_args", lambda args: cli.Config())
    monkeypatch.setattr(displays, "pick_display", lambda _: object())
    monkeypatch.setattr(backends, "make_backend", lambda *_: SimpleNamespace(name="fake", grab=grab))
    assert cli.main(["bench", *options]) == 0
    assert grab.call_count == expected


@pytest.mark.parametrize(("options", "expected"), [([], 10), (["--runs", "2"], 2)])
def test_live_keeps_its_run_count(monkeypatch, options, expected):
    run = AsyncMock(return_value=0)
    monkeypatch.setattr(cli, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(cli, "_config_from_args", lambda args: cli.Config())
    monkeypatch.setattr(bench_live, "bench_live", run)
    assert cli.main(["bench", "live", *options]) == 0
    assert run.await_args.args[0].runs == expected


@pytest.mark.parametrize("flag", ["--json", "--out-dir"])
def test_provider_bench_rejects_live_result_paths(monkeypatch, tmp_path, capsys, flag):
    probes = []

    async def probe(spec, _cfg):
        probes.append(spec)
        return True, "ok"

    monkeypatch.setattr(cli, "_bench_provider_probe", probe)
    config = tmp_path / "config.toml"
    config.write_text("", encoding="utf-8")
    output = tmp_path / "requested-output"
    code = cli.main(["bench", "provider", "--provider", "fake:test", "--config", str(config), flag, str(output)])
    captured = capsys.readouterr()
    assert code == 2
    assert "require bench live" in captured.err and flag in captured.err
    assert captured.out == ""
    assert probes == []
    assert not output.exists()


def test_provider_bench_ctrl_c_keeps_completed_samples(monkeypatch, tmp_path, capsys):
    probes = []

    async def probe(spec, _cfg):
        probes.append(spec)
        if len(probes) == 2:
            raise KeyboardInterrupt
        return True, "first sample"

    monkeypatch.setattr(cli, "_bench_provider_probe", probe)
    config = tmp_path / "config.toml"
    config.write_text("", encoding="utf-8")
    code = cli.main(["bench", "provider", "--provider", "fake:test", "--provider-n", "3", "--config", str(config)])
    assert code == 130
    captured = capsys.readouterr()
    assert captured.out.splitlines() == ["fake:test: first sample"]
    assert captured.err == ""
    assert probes == ["fake:test", "fake:test"]
