"""The CLI takes whole flag names only (public #63 follow-up): before,
argparse read `--yes` as --yes-live and `--no-c` as --no-confirm, so a short
typed command could turn a new agent's checks off."""

import pytest

from freefall.cli import build_parser


@pytest.mark.parametrize(
    "argv",
    [
        ["run", "--text", "x", "--li"],
        ["run", "--text", "x", "--live", "--yes"],
        ["run", "--text", "x", "--no-c"],
        ["run", "--te", "x"],
        ["notes", "add", "Mail", "x", "--j"],
    ],
)
def test_a_flag_prefix_is_an_error(argv, capsys):
    with pytest.raises(SystemExit) as exc:
        build_parser().parse_args(argv)
    assert exc.value.code == 2
    assert "unrecognized arguments" in capsys.readouterr().err


def test_whole_flags_still_parse():
    args = build_parser().parse_args(["run", "--text", "x", "--live", "--yes-live", "--no-confirm"])
    assert args.live and args.yes_live and args.text == "x"


@pytest.mark.parametrize("port", ["99999", "-1", "65536", "70000", "abc"])
def test_an_out_of_range_port_is_an_argument_error_not_a_traceback(port, capsys):
    # `serve --port 99999` used to reach bind() and end in an OverflowError
    # traceback. argparse now refuses it the way it refuses every other bad
    # argument: exit 2 and a sentence.
    with pytest.raises(SystemExit) as exc:
        build_parser().parse_args(["serve", "--port", port])
    assert exc.value.code == 2
    assert "--port" in capsys.readouterr().err


@pytest.mark.parametrize(("port", "expected"), [("0", 0), ("8765", 8765), ("65535", 65535)])
def test_a_valid_port_is_accepted(port, expected):
    assert build_parser().parse_args(["serve", "--port", port]).port == expected
