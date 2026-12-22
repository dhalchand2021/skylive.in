"""Find and check loopback OpenAI-compatible planners using synthetic input."""

from __future__ import annotations

import argparse
import asyncio
import json
import secrets
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from io import BytesIO
from pathlib import Path

import httpx

from freefall.catalog import CatalogError, fetch
from freefall.config import DEFAULT_BASE_URLS, Config, _is_loopback
from freefall.providers import Frame, Message, ProviderError, get_provider
from freefall.providers._http import aclose_all

SERVERS = ("ollama", "lmstudio", "vllm", "openai-compatible")


def local_url(value: str) -> str:
    """Validate the origin using the same URL parser as the HTTP client."""
    try:
        url = httpx.URL(value.strip())
    except (httpx.InvalidURL, ValueError):
        raise ValueError("Invalid local server URL") from None
    if (
        url.scheme not in {"http", "https"}
        or not _is_loopback(url.host)
        or url.userinfo
        or "?" in value
        or "#" in value
        or (url.port is not None and not 1 <= url.port <= 65535)
    ):
        raise ValueError("Use a loopback HTTP(S) base URL without credentials, query or fragment")
    # Accept a copied endpoint as well as an API base. Preserve reverse-proxy prefixes.
    base = str(url).rstrip("/")
    for suffix in ("/chat/completions", "/models"):
        if base.endswith(suffix):
            base = base.removesuffix(suffix)
            break
    return base if httpx.URL(base).path.strip("/") else base + "/v1"


def discover(base_url: str) -> list[str]:
    """Read the live model list. A local model can be loaded or unloaded at any time."""
    url = local_url(base_url)
    try:
        data = fetch(f"{url}/models")
    except CatalogError as exc:
        raise ValueError(f"Cannot list models: {exc}") from None
    except httpx.HTTPError:
        raise ValueError(f"Cannot reach {url}. Check that the local server is running.") from None
    if not isinstance(data, dict) or not isinstance(data.get("data"), list):
        raise ValueError("Expected a /models response containing a data list")
    ids = []
    for row in data["data"]:
        model = row.get("id") if isinstance(row, dict) else None
        if isinstance(model, str) and model.strip() and model.isprintable():
            ids.append(model.strip())
    return list(dict.fromkeys(ids))


def planner(server: str, base_url: str, model: str) -> Config:
    if server not in SERVERS or not model.strip() or not model.isprintable():
        raise ValueError("Choose a local server and a printable model ID")
    base = local_url(base_url)
    cfg = Config(provider=f"{server}:{model.strip()}", decider="local", stt="whisper-local", key_envs={})
    cfg.base_urls[server] = base
    if cfg.base_url(server) != base:
        raise ValueError(f"FREEFALL_{server.upper().replace('-', '_')}_BASE_URL overrides the selected endpoint")
    return cfg


def number_card(digits: str) -> Frame:
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (384, 160), "white")
    draw = ImageDraw.Draw(image)
    draw.text((192, 80), digits, fill="black", font=ImageFont.load_default(size=96), anchor="mm")
    buf = BytesIO()
    image.save(buf, format="JPEG", quality=95)
    return Frame(buf.getvalue(), image.width, image.height, 0.0)


@dataclass(frozen=True)
class Result:
    status: str
    elapsed_ms: int


async def check(cfg: Config, *, vision: bool, timeout: float = 60) -> Result:
    """Exercise the normal streaming adapter. Never execute a returned command."""
    expected = str(1000 + secrets.randbelow(9000))
    if vision:
        images = [number_card(expected)]
        prompt = "Read the four digits in the image. Reply only with those digits."
    else:
        images = []
        prompt = f"Repeat these four digits exactly. Reply only with the digits: {expected}"
    provider = get_provider(cfg.provider, cfg)
    started = time.monotonic()
    try:
        async with asyncio.timeout(timeout):
            reply = ""
            async for part in provider.stream([Message("user", prompt)], images=images, max_tokens=64):
                reply += part
                if len(reply) > 512:
                    return Result("mismatch", round((time.monotonic() - started) * 1000))
        status = "passed" if reply.strip() == expected else "mismatch"
        if not reply.strip():
            status = "empty"
    except (TimeoutError, httpx.TimeoutException):
        status = "timeout"
    except httpx.ConnectError:
        status = "unreachable"
    except (ProviderError, httpx.HTTPError, ValueError, TypeError, AttributeError):
        status = "request failed"
    return Result(status, round((time.monotonic() - started) * 1000))


def profile(cfg: Config) -> str:
    """Generate a standalone TOML suitable for run --config and serve --config."""
    server, model = cfg.provider.split(":", 1)
    url = local_url(cfg.base_url(server))
    if server not in SERVERS or not model.isprintable():
        raise ValueError("Invalid local planner")
    return (
        f"provider = {json.dumps(cfg.provider, ensure_ascii=False)}\n"
        'decider = "local"\n'
        'stt = "whisper-local"\n'
        "dry_run = true\n"
        # Mirror planner(): otherwise the adapter falls back to OPENAI_COMPATIBLE_API_KEY.
        "key_envs = {}\n\n"
        "[base_urls]\n"
        f"{server} = {json.dumps(url, ensure_ascii=False)}\n"
    )


def _show(text: str) -> None:
    """Keep a redirected Windows listing readable when a model ID exceeds its code page."""
    try:
        print(text)
    except UnicodeEncodeError:
        encoding = sys.stdout.encoding
        print(text.encode(encoding, errors="backslashreplace").decode(encoding))


def select_model(models: list[str]) -> str | None:
    for index, model in enumerate(models, 1):
        _show(f"  {index}. {model}")
    if not models:
        print("No IDs were listed. Load a model first or enter its exact ID.")
    while True:
        try:
            choice = input("Model number or ID to check (blank to cancel): ").strip()
        except EOFError:
            return None
        if not choice:
            return None
        if not models or not choice.isdecimal():
            return choice
        if len(choice) <= 10 and 1 <= int(choice) <= len(models):
            return models[int(choice) - 1]
        print("Number out of range. Choose a listed number or enter a model ID.")


async def check_pair(cfg: Config, report: Callable[[str, Result], None] | None = None) -> dict[str, Result]:
    """Skip a second connection attempt if the first never reached the model."""
    results: dict[str, Result] = {}
    for kind in ("text", "vision"):
        if kind == "vision" and results["text"].status in {"unreachable", "timeout"}:
            result = Result("skipped", 0)
        else:
            result = await check(cfg, vision=kind == "vision")
        results[kind] = result
        if report:
            report(kind, result)
    return results


def _report(kind: str, result: Result) -> None:
    print(f"{kind}: {result.status} ({result.elapsed_ms} ms)", flush=True)


async def run(args: argparse.Namespace) -> int:
    server = args.server or ("openai-compatible" if args.url is not None else "ollama")
    base = local_url(args.url if args.url is not None else DEFAULT_BASE_URLS[server])
    output: dict[str, object] = {"server": server, "url": base}
    if not args.list and args.model is None and (args.json or not sys.stdin.isatty()):
        raise ValueError("Use --list to enumerate models or --model ID to check one")
    if args.list or args.model is None:
        try:
            ids = await asyncio.to_thread(discover, base)
        except ValueError as exc:
            if args.list:
                raise
            print(f"{exc} You can still enter a model ID.", file=sys.stderr)
            ids = []
        if args.list:
            if args.json:
                print(json.dumps({**output, "models": ids}))
            else:
                print(f"{base} ({len(ids)} models)")
                for model in ids:
                    _show(f"  {server}:{model}")
            return 0
        print(base)
        model = select_model(ids)
        if model is None:
            return 0
    else:
        model = args.model
    cfg = planner(server, base, model)
    try:
        while True:
            results = await check_pair(cfg, None if args.json else _report)
            passed = all(result.status == "passed" for result in results.values())
            if passed or args.model is not None:
                break
            try:
                retry = input("Check the server and model, then enter R to retry or press Enter to finish: ")
            except EOFError:
                break
            if retry.strip().lower() != "r":
                break
    finally:
        await aclose_all()
    output.update({kind: asdict(result) for kind, result in results.items()})
    if passed and args.save:
        content = profile(cfg)
        stream = args.save.open("x", encoding="utf-8")
        try:
            with stream:
                stream.write(content)
        except OSError:
            args.save.unlink(missing_ok=True)
            raise
    if args.json:
        print(json.dumps({**output, "provider": cfg.provider, "passed": passed}))
    elif passed:
        if args.save:
            _show(f'Saved. Start with freefall serve --config "{args.save}"')
        else:
            _show(profile(cfg).rstrip())
    elif results["text"].status in {"unreachable", "timeout"}:
        print(f"Check the server at {base} and wait for the model to load before retrying.")
    elif results["text"].status == "passed":
        print("Text passed. Check that the model reads images and replies with just the digits.")
    else:
        print("Check the model ID and streaming Chat Completions support, then retry.")
    return 0 if passed else 1


def main(args: argparse.Namespace) -> int:
    try:
        if args.list and args.save:
            raise ValueError("--save requires a model check")
        if args.save and args.save.exists():
            raise ValueError("The profile already exists. Choose a new file for --save.")
        return asyncio.run(run(args))
    except KeyboardInterrupt:
        if args.json:
            print(json.dumps({"passed": False, "error": "cancelled"}))
        else:
            print("Model check cancelled.", file=sys.stderr)
        return 130
    except (ValueError, OSError) as exc:
        if args.json:
            print(json.dumps({"passed": False, "error": str(exc)}))
        else:
            print(f"local-model: {exc}", file=sys.stderr)
        return 2


def add_parser(sub) -> None:
    parser = sub.add_parser("local-model", help="choose a local planner and test it with a generated image")
    parser.add_argument("--server", choices=SERVERS, help="preset (default: Ollama, or openai-compatible for --url)")
    parser.add_argument("--url", help="loopback API base, e.g. http://localhost:1234/v1")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--list", action="store_true", help="list model IDs without running inference")
    mode.add_argument("--model", help="test this model ID directly instead of prompting")
    parser.add_argument("--save", type=Path, metavar="FILE", help="create a new TOML profile if both checks pass")
    parser.add_argument("--json", action="store_true", help="machine-readable output with --list or --model")
    parser.set_defaults(func=main)
