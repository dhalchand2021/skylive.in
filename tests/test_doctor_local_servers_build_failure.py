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


def _second_build_fails(monkeypatch, exc):
    """Build the first client, fail the second, and record the first one, so a
    test can see whether the half-built pair was cleaned up."""
    made = []

    class First:
        closed = False

        async def aclose(self):
            self.closed = True

    def build(*args, **kwargs):
        if not made:
            client = First()
            made.append(client)
            return client
        raise exc

    monkeypatch.setattr(httpx, "AsyncClient", build)
    return made


def test_a_first_client_that_cannot_be_built_is_reported(monkeypatch):
    def boom(*args, **kwargs):
        raise FileNotFoundError(2, "No such file or directory")

    monkeypatch.setattr(httpx, "AsyncClient", boom)
    status = dict(asyncio.run(_local_servers(Config())))
    assert sorted(status) == ["lmstudio", "ollama", "vllm"]
    assert all(value == "cannot check (No such file or directory)" for value in status.values())


def test_a_second_client_that_cannot_be_built_closes_the_first(monkeypatch):
    made = _second_build_fails(monkeypatch, FileNotFoundError(2, "No such file or directory"))
    status = dict(asyncio.run(_local_servers(Config())))
    assert sorted(status) == ["lmstudio", "ollama", "vllm"]
    assert all(value == "cannot check (No such file or directory)" for value in status.values())
    assert made and made[0].closed, "the client built before the failure is closed"


def test_a_second_build_failure_without_strerror_still_reads_as_a_sentence(monkeypatch):
    # An exception that carries no strerror still reads as a sentence, never a
    # bare type in the middle of the doctor report.
    made = _second_build_fails(monkeypatch, OSError())
    status = dict(asyncio.run(_local_servers(Config())))
    assert all(value == "cannot check (OSError)" for value in status.values())
    assert made and made[0].closed, "the client built before the failure is closed"
