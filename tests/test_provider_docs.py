"""The README provider table against the registry the CLI resolves.

The table is where a reader picks a model from. A provider the table leaves
out is one nobody finds: the Vercel AI Gateway shipped an adapter, a key env,
a base URL and a model catalogue, and had no row. A spec the table names that
`providers.VENDORS` does not know is a command that fails when it is copied.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from freefall.config import DEFAULT_KEY_ENVS
from freefall.providers import VENDORS

README = Path(__file__).resolve().parent.parent / "README.md"


def provider_cells() -> list[str]:
    """First column of every row of the "Use any model" table."""
    lines = README.read_text(encoding="utf-8").splitlines()
    start = next((n for n, line in enumerate(lines) if line.startswith("| Provider string |")), None)
    if start is None:
        pytest.fail("the README has no '| Provider string |' table")
    cells = []
    for line in lines[start + 2 :]:  # skip the header and the | --- | row
        if not line.startswith("|"):
            break
        cells.append(line.split("|")[1])
    return cells


def documented_specs() -> list[str]:
    return [span.strip() for cell in provider_cells() for span in re.findall(r"`([^`]+)`", cell)]


def test_the_table_is_there():
    assert len(documented_specs()) >= 8


@pytest.mark.parametrize("spec", documented_specs())
def test_every_documented_spec_names_a_known_vendor(spec):
    vendor = spec.split(":", 1)[0]
    assert vendor in VENDORS, f"README documents {spec!r} but providers.VENDORS has no {vendor!r}"


def test_every_provider_that_needs_a_key_has_a_row():
    """A cloud provider with its own key env is one a user can choose; the table
    must name it, or the only way to find it is to read the source."""
    documented = {spec.split(":", 1)[0] for spec in documented_specs()}
    missing = sorted(v for v in VENDORS if v in DEFAULT_KEY_ENVS and v not in documented)
    assert missing == [], f"supported providers with no README row: {missing}"
