"""`freefall routines`: manage written routines (tasks/written.py) and run one."""

from __future__ import annotations

import sys
from pathlib import Path

from .tasks.written import MAX_FILE_BYTES, Written, WrittenError, WrittenStore, parse_values, read_file

KIND = {"review": "review only", "act": "can act"}


def add_parser(sub, run_options) -> None:
    """run_options(parser) adds the options `freefall run` takes."""
    p = sub.add_parser("routines", help="plain-English routines: save a request once, run it by name")
    rs = p.add_subparsers(dest="routines_cmd", required=True)

    def command(name, help):
        sp = rs.add_parser(name, help=help)
        if name != "run":
            sp.add_argument("--config", help="TOML config path")
        sp.set_defaults(func=cmd_routines)
        return sp

    command("list", "show every routine")
    command("show", "print one routine's file").add_argument("name")
    command("remove", "delete a routine").add_argument("name")
    add = command("add", 'save a routine: freefall routines add "Check my draft" --text "List missing dates"')
    add.add_argument("name")
    source = add.add_mutually_exclusive_group(required=True)
    source.add_argument("--text", help="the instructions; {client} is a blank to fill when it runs")
    source.add_argument("--file", help="read the instructions from a text file")
    add.add_argument("--app", default="", help="the one app it is for")
    add.add_argument("--act", action="store_true", help="let it click and type (default: review only)")
    add.add_argument("--replace", action="store_true", help="replace a routine with this name")
    imp = command("import", "read a routine file someone shared; shows it and asks first")
    imp.add_argument("file")
    imp.add_argument("--yes", action="store_true", help="do not ask")
    imp.add_argument("--replace", action="store_true", help="replace a routine with this name")
    exp = command("export", "write a routine to a new file")
    exp.add_argument("name")
    exp.add_argument("file")
    run = command("run", "run a routine (dry run unless --live)")
    run.add_argument("name")
    run.add_argument("--set", action="append", default=[], metavar="BLANK=VALUE", help="fill one blank")
    run_options(run)
    run.set_defaults(text=None, voice=False, voice_file=None)


def cmd_routines(args) -> int:
    from .config import load_config

    try:
        store = WrittenStore.in_data_dir(load_config(args.config, {}).data_dir)
        return _COMMANDS[args.routines_cmd](args, store)
    except (WrittenError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


def _find(store: WrittenStore, name: str) -> Written:
    w = store.get(name)
    if w is None:
        raise WrittenError(f"no routine named {name}")
    return w


def _list(args, store) -> int:
    routines, warnings = store.all()
    for w in routines:
        blanks = f", needs {', '.join(w.blanks)}" if w.blanks else ""
        print(f"{w.name}: {KIND[w.mode]}{f', {w.app} only' if w.app else ''}{blanks}")
    if not routines:
        print('no routines yet: freefall routines add "Check my draft" --text "List missing dates"')
    for warning in warnings:
        print(f"skipped {warning}", file=sys.stderr)
    return 0


def _show(args, store) -> int:
    print(_find(store, args.name).dump(), end="")
    return 0


def _remove(args, store) -> int:
    w = _find(store, args.name)
    store.remove(args.name)
    print(f"removed {w.name}")
    return 0


def _add(args, store) -> int:
    text = args.text
    if args.file:
        with open(args.file, "rb") as fh:
            raw = fh.read(MAX_FILE_BYTES + 1)
        try:
            text = raw.decode("utf-8-sig").replace("\r\n", "\n")
        except UnicodeDecodeError:
            raise WrittenError(f"{args.file} is not a text file") from None
    w = Written(args.name.strip(), text.strip(), app=args.app.strip(), mode="act" if args.act else "review")
    store.add(w, replace=args.replace)
    print(f"saved {w.name} ({KIND[w.mode]})")
    return 0


def _import(args, store) -> int:
    w = read_file(Path(args.file))
    print(f"{w.dump()}\nThis routine {'can act: click and type' if w.mode == 'act' else 'is review only'}.")
    if not args.yes:
        from .safety.terminal import ask_line

        try:
            answer = ask_line("Type 'yes' to save it: ")
        except EOFError:
            answer = ""
        if answer.strip().lower() != "yes":
            print("not saved")
            return 2
    store.add(w, replace=args.replace)
    print(f"saved {w.name}")
    return 0


def _export(args, store) -> int:
    text = _find(store, args.name).dump()
    with open(args.file, "x", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    print(f"wrote {args.file}")
    return 0


def _run(args, store) -> int:
    from .cli import cmd_run

    w = _find(store, args.name)
    args.text = w.fill(parse_values(args.set))
    args.guide = w.mode == "review"
    if args.guide and args.live:
        raise WrittenError(f"{w.name} is review only and never acts: run it without --live")
    return cmd_run(args)


_COMMANDS = {
    "list": _list,
    "show": _show,
    "remove": _remove,
    "add": _add,
    "import": _import,
    "export": _export,
    "run": _run,
}
