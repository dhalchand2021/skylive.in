"""Portable, credential-free connection descriptions for Chat Completions."""

from __future__ import annotations

import json
from dataclasses import dataclass
from getpass import getpass
from pathlib import Path
from urllib.parse import urlsplit

from freefall.config import check_base_url
from freefall.providers import Message, ProviderError

VENDOR = "openai-compatible"
PROBE = "Reply with the word OK."


def _unique_fields(pairs):
    data = {}
    for key, value in pairs:
        if key in data:
            raise ValueError("Duplicate JSON field.")
        data[key] = value
    return data


@dataclass(frozen=True)
class ApiSpec:
    base_url: str
    model: str
    name: str = ""

    @classmethod
    def parse(cls, data: dict) -> ApiSpec:
        if not isinstance(data, dict) or set(data) - {"type", "base_url", "model", "name"}:
            raise ValueError("Use only type, base_url, model and name. Enter the API key separately.")
        if data.get("type", VENDOR) != VENDOR:
            raise ValueError("Expected type openai-compatible.")
        url, model, name = (data.get(k, "") for k in ("base_url", "model", "name"))
        if not all(isinstance(v, str) and v.isprintable() for v in (url, model, name)):
            raise ValueError("Connection fields must be printable strings.")
        model, name = model.strip(), name.strip()
        if not model or len(model) > 256 or len(name) > 80 or any(c.isspace() for c in model):
            raise ValueError("Enter a model ID (up to 256 characters) and an optional name (up to 80).")
        url = url.strip().rstrip("/").removesuffix("/chat/completions").rstrip("/")
        if not url or len(url) > 2048 or any(c in url for c in "\\?#") or any(c.isspace() for c in url):
            raise ValueError("Use a base URL without query parameters or fragments.")
        try:
            check_base_url(VENDOR, url)
            parts = urlsplit(url)
            if parts.port == 0 or parts.netloc.endswith(":") or "%" in parts.netloc:
                raise ValueError
            if parts.scheme != "https" and parts.hostname not in {"localhost", "127.0.0.1", "::1"}:
                raise ValueError
        except ValueError:
            raise ValueError("Use HTTPS (HTTP only on localhost) without credentials in the URL.") from None
        return cls(url, model, name)

    @classmethod
    def load(cls, path: Path) -> ApiSpec:
        try:
            with path.open("rb") as f:
                raw = f.read(16385)
            if len(raw) > 16384:
                raise ValueError
            data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique_fields)
        except (OSError, ValueError, RecursionError):
            raise ValueError("Cannot read API profile. Use a UTF-8 JSON object up to 16 KiB.") from None
        return cls.parse(data)

    @property
    def endpoint(self) -> str:
        return self.base_url + "/chat/completions"

    async def connect(self):
        """Prompt for a new key after displaying the destination, then test with synthetic text."""
        import asyncio

        from freefall.brain.stream_guard import StreamGuard

        print(f"Model: {self.model}\nDestination: {self.endpoint}")
        key = getpass("API key for this endpoint (sends a test question, Enter cancels): ").strip()
        if not key:
            raise ValueError("Connection cancelled.")
        provider = self.provider(key)
        guard = StreamGuard()
        try:
            async with asyncio.timeout(25):
                async for chunk in provider.stream([Message("user", PROBE)], max_tokens=64):
                    guard.feed(chunk)
            if guard.diverged or guard.missing or not guard.text.strip() or provider.timing.finished is not True:
                raise ValueError("Incomplete text stream")
        except Exception:
            raise ProviderError("API test failed. Check the endpoint, key, model and streaming support.") from None
        return provider

    def provider(self, key: str):
        from freefall.providers.openai_compatible import OpenAICompatibleProvider

        if not key or not key.isascii() or not key.isprintable() or any(c.isspace() for c in key):
            raise ValueError("Enter a nonempty API key without spaces.")
        return OpenAICompatibleProvider(self.model, key, self.base_url, vendor=VENDOR)
