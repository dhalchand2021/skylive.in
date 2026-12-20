"""doctor: a local-server client that cannot be built is reported, not raised.

SSL_CERT_FILE (or SSL_CERT_DIR, or a proxy URL) naming a path that does not
exist raises while the client is built, before any request is sent. doctor is
the command that explains a broken environment, so it reports this instead of
ending in a traceback.

These live in their own file because main added a test at the end of
test_doctor_local_servers.py, where they used to go: a merge could not tell the
two additions apart.
"""

import asyncio

import httpx

from freefall.cli import _local_servers
from freefall.config import Config


def test_local_servers_reports_a_client_that_cannot_be_built(monkeypatch):
    def boom(*args, **kwargs):
        raise FileNotFoundError(2, "No such file or directory")

    monkeypatch.setattr(httpx, "AsyncClient", boom)
    status = dict(asyncio.run(_local_servers(Config())))
    assert sorted(status) == ["lmstudio", "ollama", "vllm"]
    assert all(value == "cannot check (No such file or directory)" for value in status.values())


def test_local_servers_reports_a_build_failure_without_strerror(monkeypatch):
    # An exception that carries no strerror still reads as a sentence, never a
    # bare type in the middle of the doctor report.
    def boom(*args, **kwargs):
        raise OSError()

    monkeypatch.setattr(httpx, "AsyncClient", boom)
    status = dict(asyncio.run(_local_servers(Config())))
    assert all(value == "cannot check (OSError)" for value in status.values())
