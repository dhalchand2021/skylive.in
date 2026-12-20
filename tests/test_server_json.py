"""server.json must stay a valid MCP registry manifest (offline structural check)."""

import json
import tomllib
from pathlib import Path

import freefall

ROOT = Path(__file__).resolve().parent.parent
SERVER_JSON = ROOT / "server.json"
PYPROJECT = ROOT / "pyproject.toml"


def _project():
    return tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]


def test_server_json_is_a_registry_manifest():
    data = json.loads(SERVER_JSON.read_text())
    assert data["$schema"].startswith("https://static.modelcontextprotocol.io/schemas/")
    assert data["name"] == "io.github.walidboulanouar/freefall"
    assert data["repository"]["url"] == "https://github.com/walidboulanouar/freefall"
    (pkg,) = data["packages"]
    assert pkg["registryType"] == "pypi"
    assert pkg["transport"]["type"] == "stdio"
    assert [a["value"] for a in pkg["packageArguments"]] == ["mcp"]


def test_server_json_versions_are_exact():
    data = json.loads(SERVER_JSON.read_text())
    for value in [data["version"], *(p["version"] for p in data["packages"])]:
        assert value and value != "latest" and not value.startswith(("^", "~", ">", "<", "="))


def test_server_json_matches_the_built_package_name_and_version():
    project = _project()
    data = json.loads(SERVER_JSON.read_text())
    (pkg,) = data["packages"]
    assert pkg["identifier"] == project["name"]
    assert data["version"] == project["version"] == freefall.__version__
    assert pkg["version"] == project["version"]
