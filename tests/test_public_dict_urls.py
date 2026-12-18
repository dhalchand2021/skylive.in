"""`public_dict` is the config as it goes into a run log, so it holds no secret.

Its docstring says "Config for logs. Contains env var names only, never
values", and tests/test_providers.py:201 already holds that for key env vars.
A URL field is the gap: it carries its credential inline, and point/dexter.py
refuses exactly that shape, but only after cli.py has logged the dict.
"""

from __future__ import annotations

import json

import pytest

from freefall.config import Config
from freefall.point.dexter import check_url

SECRET = "hunter2"
WITH_CREDENTIAL = f"wss://alice:{SECRET}@pointer.example.com/ws"


@pytest.mark.parametrize("field", ["pointer", "dexter_url"])
def test_a_url_credential_is_not_in_the_logged_config(field: str) -> None:
    cfg = Config()
    setattr(cfg, field, WITH_CREDENTIAL if field == "dexter_url" else f"dexter:{WITH_CREDENTIAL}")
    dumped = json.dumps(cfg.public_dict())
    assert SECRET not in dumped, f"{field} put the password in the log"
    # The host stays: it is what makes the line worth logging.
    assert "pointer.example.com" in dumped


def test_the_same_url_is_refused_later(monkeypatch) -> None:
    # The control, and the reason this matters: the project already treats
    # this shape as a secret, one step too late.
    monkeypatch.delenv("FREEFALL_DEXTER_KEY", raising=False)
    with pytest.raises(Exception, match="must not carry a user or password"):
        check_url(WITH_CREDENTIAL)


@pytest.mark.parametrize(
    "value",
    [
        "wss://pointer.example.com/ws",
        "dexter:wss://host:8080/ws",
        "http://127.0.0.1:8178/v1",
        "openai:gpt-6-luna",
        "",
    ],
)
def test_an_ordinary_value_is_logged_unchanged(value: str) -> None:
    # A port is not a password: nothing here may be touched.
    cfg = Config()
    cfg.pointer = value
    assert cfg.public_dict()["pointer"] == value


def test_every_other_field_is_untouched() -> None:
    # The control: the dict is otherwise exactly what it was.
    plain, scrubbed = Config(), Config()
    scrubbed.pointer = f"dexter:{WITH_CREDENTIAL}"
    a, b = plain.public_dict(), scrubbed.public_dict()
    assert {k: v for k, v in a.items() if k != "pointer"} == {k: v for k, v in b.items() if k != "pointer"}


def test_a_credential_in_any_url_shaped_field_is_scrubbed() -> None:
    # Not a list of field names: any string value that looks like a URL is
    # covered, so a field added later is covered too.
    cfg = Config()
    cfg.stt = f"openai-compatible:{WITH_CREDENTIAL}"
    assert SECRET not in json.dumps(cfg.public_dict())
