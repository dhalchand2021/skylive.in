"""server.json must stay a valid MCP registry manifest.

The registry schema is pinned offline in
tests/fixtures/mcp-registry-server-2025-12-11.schema.json (Draft 7). Tests
never fetch the schema over the network.
"""

import json
import tomllib
from pathlib import Path

from jsonschema import Draft7Validator

import freefall

ROOT = Path(__file__).resolve().parent.parent
SERVER_JSON = ROOT / "server.json"
PYPROJECT = ROOT / "pyproject.toml"
README = ROOT / "README.md"
SCHEMA_PATH = ROOT / "tests" / "fixtures" / "mcp-registry-server-2025-12-11.schema.json"
SCHEMA_ID = "https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json"


def _project():
    return tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]


def _schema():
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def _manifest():
    return json.loads(SERVER_JSON.read_text(encoding="utf-8"))


def _validator():
    schema = _schema()
    Draft7Validator.check_schema(schema)
    return Draft7Validator(schema)


def _errors(data):
    return [f"{'/'.join(map(str, e.absolute_path))}: {e.message}" for e in _validator().iter_errors(data)]


def test_pinned_registry_schema_is_the_one_server_json_names():
    schema = _schema()
    assert schema["$id"] == SCHEMA_ID
    assert schema["$schema"] == "http://json-schema.org/draft-07/schema#"
    Draft7Validator.check_schema(schema)
    assert _manifest()["$schema"] == SCHEMA_ID


def test_server_json_validates_against_the_pinned_registry_schema():
    assert _errors(_manifest()) == []


def test_pinned_schema_rejects_a_manifest_missing_a_required_field():
    data = _manifest()
    del data["description"]
    assert _errors(data)


def test_readme_carries_the_pypi_mcp_name_marker():
    name = _manifest()["name"]
    readme = README.read_text(encoding="utf-8")
    marker = f"mcp-name: {name}"
    assert marker in readme
    # The registry requires a boundary after the name; a glued period fails the match.
    assert f"{marker}." not in readme


def test_server_json_is_a_registry_manifest():
    data = _manifest()
    assert data["name"] == "io.github.walidboulanouar/freefall"
    assert data["repository"]["url"] == "https://github.com/walidboulanouar/freefall"
    (pkg,) = data["packages"]
    assert pkg["registryType"] == "pypi"
    assert pkg["transport"]["type"] == "stdio"
    assert [a["value"] for a in pkg["packageArguments"]] == ["mcp"]


def test_server_json_versions_are_exact():
    data = _manifest()
    for value in [data["version"], *(p["version"] for p in data["packages"])]:
        assert value and value != "latest" and not value.startswith(("^", "~", ">", "<", "="))


def test_server_json_matches_the_built_package_name_and_version():
    project = _project()
    data = _manifest()
    (pkg,) = data["packages"]
    assert pkg["identifier"] == project["name"]
    assert data["version"] == project["version"] == freefall.__version__
    assert pkg["version"] == project["version"]
