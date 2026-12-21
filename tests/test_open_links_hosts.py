"""A dictated host that is internationalized or on this computer opens.

`open` turns a bare name into a link only when its top-level domain is real.
Two kinds of host fell through that rule: a name written the way it is spelled
("münchen.de", whose root-zone form is punycode), and a server on this computer
("localhost:3000"), which a dev server serves over http rather than https.
Both now open, and everything that was an app or folder name before stays one.
"""

import pytest

from freefall.open_links import instant_link, link_error

OPENED = [
    # An internationalized name, opened in the form the root zone holds.
    ("münchen.de", "https://xn--mnchen-3ya.de"),
    ("Bücher.de", "https://xn--bcher-kva.de"),
    ("münchen.de/path", "https://xn--mnchen-3ya.de/path"),
    ("münchen.de:8080/x", "https://xn--mnchen-3ya.de:8080/x"),
    ("münchen.de/path?q=1", "https://xn--mnchen-3ya.de/path?q=1"),
    # A server on this computer, over http.
    ("localhost", "http://localhost"),
    ("localhost:3000", "http://localhost:3000"),
    ("localhost:3000/app", "http://localhost:3000/app"),
    ("127.0.0.1", "http://127.0.0.1"),
    ("127.0.0.1:8080", "http://127.0.0.1:8080"),
    ("[::1]:8000", "http://[::1]:8000"),
    # Unchanged: an ordinary host keeps its port and path.
    ("example.com:8080/x", "https://example.com:8080/x"),
    ("xn--mnchen-3ya.de", "https://xn--mnchen-3ya.de"),
]


@pytest.mark.parametrize("name,link", OPENED)
def test_a_host_that_opens(name, link):
    assert instant_link(name) == link
    # The gate that every `open` command goes through accepts it.
    assert link_error(link) is None


STILL_A_NAME = [
    # No real top-level domain: an app or a folder, as before.
    "Notes",
    "Safari.app",
    "budget.csv",
    "com.apple.Safari",
    "münchen",
    "münchen.local",
    # A host name that merely starts like the loopback one.
    "localhostish.com",
    # Not a loopback address, so the ordinary https rule applies.
    "127.0.0.1.example.com",
    # A port that is not a number is not a host:port.
    "localhost:abc",
]


@pytest.mark.parametrize("name", STILL_A_NAME)
def test_still_a_name(name):
    link = instant_link(name)
    assert link is None or not link.startswith(("http://127", "http://localhost", "http://[::1]"))
