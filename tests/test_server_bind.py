import pytest

from freefall.server import validate_bind_host


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "localhost.", "::1", "[::1]"])
def test_manual_brain_accepts_loopback_hosts(host):
    validate_bind_host(host)


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.0.2.10", "example.invalid", ""])
def test_manual_brain_rejects_non_loopback_hosts(host):
    with pytest.raises(ValueError, match="loopback"):
        validate_bind_host(host)
