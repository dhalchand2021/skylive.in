"""Validate the MCP Registry manifest without network access."""

import json
from pathlib import Path

from jsonschema import Draft7Validator

ROOT = Path(__file__).resolve().parents[1]
SERVER_JSON = ROOT / "server.json"
SCHEMA = ROOT / "tests" / "fixtures" / "mcp-server.schema.json"


def test_server_json_validates_against_pinned_registry_schema():
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    server = json.loads(SERVER_JSON.read_text(encoding="utf-8"))

    Draft7Validator.check_schema(schema)
    assert server["$schema"] == schema["$id"]
    errors = [e.message for e in Draft7Validator(schema).iter_errors(server)]
    assert not errors, errors


def test_server_json_uses_custom_installation_entry():
    server = json.loads(SERVER_JSON.read_text(encoding="utf-8"))

    assert server["name"] == "io.github.walidboulanouar/freefall"
    assert server["websiteUrl"].startswith("https://")
    assert "packages" not in server
    assert "remotes" not in server
