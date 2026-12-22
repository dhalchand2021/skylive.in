"""Fallback planner providers for retryable pre-token failures (#137)."""

from __future__ import annotations

from typing import Callable

import httpx

from ..config import Config, split_spec
from ..redact import error_text
from .base import Provider, ProviderError


def is_retryable_error(exc: BaseException) -> bool:
    """True only for failures safe to retry before any chunk reached the brain.

    Adapters tag HTTP 429/5xx and equivalent stream errors on ProviderError;
    timeouts and connection failures from httpx/asyncio before the first chunk
    are retryable too. Client, auth, protocol and mid-stream errors are not.
    """
    if isinstance(exc, ProviderError):
        return bool(exc.retryable)
    return isinstance(exc, (httpx.TimeoutException, httpx.TransportError, TimeoutError, ConnectionError))


def resolve_fallbacks(
    cfg: Config,
    primary_spec: str,
    *,
    mode: str = "dry-run",
    note: Callable[[str, str], object] | None = None,
) -> list[Provider]:
    """Build the configured fallback providers in order.

    A fallback without a key, a repeated/invalid spec, or a scripted model in
    an acting mode is skipped with a plain note instead of failing the task.
    Frames may only go to providers the user configured for this Mac (never a
    working-directory freefall.toml; see CWD_CONFIG_UNTRUSTED).
    """
    from ..cli import _key_vendor
    from . import get_provider

    out: list[Provider] = []
    seen = {primary_spec.strip()}
    primary = primary_spec.strip()

    def skip(spec: str, reason: str) -> None:
        if note is not None:
            note(spec, reason)

    if split_spec(primary_spec)[0] == "fake":
        # The scripted Demo model must stay local: never hand its frames to a
        # configured backup provider.
        for raw in getattr(cfg, "fallback", []) or []:
            if isinstance(raw, str) and raw.strip():
                skip(raw.strip(), "the scripted main model stays local")
        return []

    for raw in getattr(cfg, "fallback", []) or []:
        if not isinstance(raw, str):
            continue
        spec = raw.strip()
        if not spec:
            continue
        if spec in seen:
            skip(spec, "same as the main model" if spec == primary else "listed twice")
            continue
        seen.add(spec)
        vendor, _ = split_spec(spec)
        if vendor == "fake" and mode not in ("dry-run", "guide"):
            skip(spec, "scripted models only run in Dry-run or Guide")
            continue
        key_vendor = _key_vendor(spec)
        if key_vendor is not None and cfg.api_key(key_vendor) is None:
            envs = cfg.key_envs.get(key_vendor) or [key_vendor.upper().replace("-", "_") + "_API_KEY"]
            skip(spec, f"no key ({envs[0]} is not set)")
            continue
        try:
            out.append(get_provider(spec, cfg))
        except Exception as exc:
            skip(spec, error_text(exc, limit=200))
    return out
