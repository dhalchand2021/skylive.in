"""Cross-platform WebSocket test transport.

POSIX tests use real unix sockets under /tmp (short paths, as before).
Windows has no asyncio unix-server support, so there the tests bind an
ephemeral 127.0.0.1 TCP port instead, keeping the requested ws:// path.
"""

from __future__ import annotations

import sys
import threading
from contextlib import asynccontextmanager
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit, urlunsplit

from websockets.asyncio.client import connect, unix_connect
from websockets.asyncio.server import serve, unix_serve

_FIXTURE_ENDPOINTS: set[tuple[str, int]] = set()
_FIXTURE_LOCK = threading.Lock()


def _endpoint_key(host, port) -> tuple[str, int] | None:
    if isinstance(host, bytes):
        try:
            host = host.decode("ascii")
        except UnicodeDecodeError:
            return None
    if isinstance(port, str) and port.isdecimal():
        port = int(port)
    if not isinstance(host, str) or not isinstance(port, int) or isinstance(port, bool):
        return None
    return host, port


def is_fixture_endpoint(host, port) -> bool:
    """True only for a loopback listener currently owned by ws_endpoint()."""
    key = _endpoint_key(host, port)
    if key is None:
        return False
    with _FIXTURE_LOCK:
        return key in _FIXTURE_ENDPOINTS


def socket_dir() -> TemporaryDirectory:
    """A temporary directory for test sockets: /tmp on POSIX keeps paths short."""
    return TemporaryDirectory(dir=None if sys.platform == "win32" else "/tmp")


@asynccontextmanager
async def ws_endpoint(handler, path):
    """Serve `handler` and yield a connect(uri) factory."""
    if sys.platform != "win32":
        async with unix_serve(handler, str(path)):
            yield lambda uri: unix_connect(str(path), uri=uri)
        return

    async with serve(handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        endpoint = ("127.0.0.1", port)
        with _FIXTURE_LOCK:
            _FIXTURE_ENDPOINTS.add(endpoint)

        def connect_to(uri: str):
            parts = urlsplit(uri)
            return connect(
                urlunsplit((parts.scheme, f"127.0.0.1:{port}", parts.path, parts.query, parts.fragment)), proxy=None
            )

        try:
            yield connect_to
        finally:
            with _FIXTURE_LOCK:
                _FIXTURE_ENDPOINTS.discard(endpoint)


@asynccontextmanager
async def ws_connection(handler, path, uri="ws://localhost/v1/session"):
    """Serve `handler` and yield one connected client websocket."""
    async with ws_endpoint(handler, path) as connect_to:
        async with connect_to(uri) as ws:
            yield ws


# The owner token the app hands to the brain it starts (public #958): test
# clients that stand for the app present it, so they may set Drive consent,
# turn confirmations off and pick the Live provider.
APP_OWNER_TOKEN = "test-owner-token-" + "0" * 32


def owner_fields(token=APP_OWNER_TOKEN, nonce=None):
    """What the app puts in session.create to prove the owner token (never
    the token itself): a fresh nonce and its HMAC."""
    import secrets

    from freefall.server import OWNER_APP_ROLE, owner_proof

    nonce = nonce or secrets.token_hex(32)
    return {"owner_nonce": nonce, "owner_proof": owner_proof(token, OWNER_APP_ROLE, nonce)}
