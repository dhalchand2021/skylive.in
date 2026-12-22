"""`notes` takes its options on either side of the subcommand.

The parser had `--json` and `--config` only on `notes` itself, so the natural
order failed: `freefall notes add Mail "..." --json` exited 2 with
"unrecognized arguments: --json", while `freefall update check --json` works
with the flag after the subcommand. Settings > Privacy runs
`notes --json <sub>`, so both orders have to reach the same place.
"""

import json

import pytest

from freefall.cli import build_parser, main


@pytest.mark.parametrize("sub", [["list"], ["add", "Mail", "x"], ["remove", "Mail"], ["clear"]])
def test_json_after_the_subcommand_reaches_the_command(sub, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path / "data"))
    code = main(["notes", *sub, "--json"])
    out = capsys.readouterr().out
    assert code in (0, 1)  # removing from an empty store is a plain failure, not a usage error
    answer = json.loads(out)  # one object, nothing else on stdout
    assert set(answer) == {"ok", "error", "app", "apps", "enabled"}


def test_json_before_the_subcommand_still_works(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path / "data"))
    assert main(["notes", "--json", "add", "Mail", "sign off with Sam"]) == 0
    answer = json.loads(capsys.readouterr().out)
    assert answer["ok"] is True
    assert answer["apps"] == {"Mail": ["sign off with Sam"]}


def test_a_leaf_flag_does_not_erase_the_one_given_before_it():
    args = build_parser().parse_args(["notes", "--json", "list"])
    assert args.json is True


def test_no_json_anywhere_is_false():
    assert build_parser().parse_args(["notes", "list"]).json is False


def test_config_after_the_subcommand_is_read(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path / "data"))
    path = tmp_path / "freefall.toml"
    path.write_text("app_notes = false\n", encoding="utf-8")
    assert main(["notes", "list", "--json", "--config", str(path)]) == 0
    # app_notes = false reaches the command: the notes are stored but not sent.
    assert json.loads(capsys.readouterr().out)["enabled"] is False
