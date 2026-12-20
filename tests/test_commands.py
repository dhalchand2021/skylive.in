from freefall.commands import Command, LineParser, Rejected, parse_all, parse_line


def cmd(line, **kw):
    p = parse_line(line, **kw)
    assert isinstance(p, Command), p
    return p


def test_numeric_bounds():
    for prefix in ("wait ", "click 0 0 x", "task activate ", "scroll 0 0 0 "):
        assert isinstance(parse_line(prefix + "9" * 5000), Rejected)
    assert cmd("move 2.5 3.5").args == {"x": 2, "y": 4}


def test_cut_off_quoted_text_is_rejected():
    for line in ('type "rm -rf ~/Doc', 'say "half', "type 'x", 'type "', 'done "all good', 'task add "x'):
        p = parse_line(line)
        assert isinstance(p, Rejected) and "unterminated" in p.reason, line
    assert cmd(r'type "say \"hi\""').args == {"text": 'say "hi"'}
    assert cmd("say 'it's fine'").args == {"text": "it's fine"}
    assert cmd("say don't stop").args == {"text": "don't stop"}


def test_basic_verbs():
    assert cmd("move 10 20").args == {"x": 10, "y": 20}
    assert cmd("click 5 6").args == {"x": 5, "y": 6, "button": "left", "count": 1}
    assert cmd("click 5 6 right x2").args == {"x": 5, "y": 6, "button": "right", "count": 2}
    assert cmd("double 1 2").verb == "double"
    assert cmd("drag 1 2 3 4").args == {"x1": 1, "y1": 2, "x2": 3, "y2": 4}
    assert cmd("scroll 100 200 0 300").args == {"x": 100, "y": 200, "dx": 0, "dy": 300}
    assert cmd('type "hello world"').args == {"text": "hello world"}
    assert cmd("press cmd+shift+t").args == {"keys": ["cmd", "shift", "t"]}
    assert cmd("press Enter").args == {"keys": ["return"]}
    assert cmd("hold shift").args == {"key": "shift", "modifier": True}
    assert cmd("release shift").args["key"] == "shift"
    assert cmd("wait 250").args == {"ms": 250}
    assert cmd("inspect 1 2 30 40").args == {"x": 1, "y": 2, "w": 30, "h": 40}
    assert cmd('say "on it"').args == {"text": "on it"}
    assert cmd('done "searched"').args == {"text": "searched"}
    assert cmd('note "remember"').args == {"text": "remember"}
    assert cmd('task add "buy milk"').args == {"op": "add", "text": "buy milk"}
    assert cmd("task activate 3").args == {"op": "activate", "id": 3}
    assert cmd("task done 3").args == {"op": "done", "id": 3}


def test_lenient_forms():
    assert cmd("- click 10, 20").args["x"] == 10
    assert cmd("1. click(10, 20)").args["y"] == 20
    assert cmd("`press cmd+l`").args["keys"] == ["cmd", "l"]
    assert cmd("click 10.6 20.2").args == {"x": 11, "y": 20, "button": "left", "count": 1}
    assert cmd("type “smart quotes”").args["text"] == "smart quotes"
    assert cmd('type "line\\nbreak \\"q\\""').args["text"] == 'line\nbreak "q"'
    assert cmd("press cmd + l").args["keys"] == ["cmd", "l"]
    assert cmd("hotkey cmd+t").verb == "press"
    assert cmd("doubleclick 3 4").verb == "double"


def test_prose_is_ignored():
    assert parse_line("I will open the browser now.") is None
    assert parse_line("Move the mouse to the search box") is None
    assert parse_line("Type the query into the box") is None
    assert parse_line("") is None
    assert parse_line("# comment") is None


def test_rejections():
    assert isinstance(parse_line("click 10"), Rejected)
    assert isinstance(parse_line("press cmd+notakey"), Rejected)
    assert isinstance(parse_line("wait 999999"), Rejected)
    assert isinstance(parse_line("click 2000 10", width=1280, height=800), Rejected)
    assert isinstance(parse_line("click 1 2 sideways"), Rejected)
    assert isinstance(parse_line("task activate abc"), Rejected)
    assert isinstance(parse_line('type ""'), Rejected)


def test_incremental_parser_emits_only_complete_lines():
    p = LineParser(width=1280, height=800)
    assert p.feed("click 1") == []
    assert p.feed("0 20\npre") and p.buffer == "pre"
    out = p.feed('ss return\ntype "a')
    assert [c.verb for c in out] == ["press"]
    out = p.feed('b"\n')
    assert out[0].args["text"] == "ab"
    assert p.flush() == []


def test_code_fences_and_flush():
    text = '```\nclick 1 2\npress return\n```\ndone "ok"'
    out = parse_all(text)
    assert [c.verb for c in out] == ["click", "press", "done"]
    assert [c.index for c in out] == [0, 1, 2]


def test_a_command_glued_after_a_quoted_target_is_rejected():
    """`open "Google Chrome"wait 1000` used to parse as one open with the
    quotes and the wait inside the app name (#865). One command per line."""
    for line in (
        'open "Google Chrome"wait 1000',
        'open "Google Chrome" click 1 2',
        'open "a" "b"',
        'say "hello"; done "ok"',
    ):
        p = parse_line(line)
        assert isinstance(p, Rejected) and "one command per line" in p.reason, line
    # A statement terminator, an apostrophe or an injected quote is not glue:
    # those lines keep parsing exactly as before (#865's parity fixture).
    assert isinstance(parse_line('done "ok";'), Command)
    assert cmd("say 'it's fine'").args == {"text": "it's fine"}
    assert cmd('point "a"').args == {"text": "a"}


def test_a_second_command_on_the_same_line_is_rejected_not_dropped():
    """move/double/drag/scroll/wait used to swallow whatever followed their
    own arguments; the model never learns its click never ran (#1052)."""
    for line in (
        "scroll 10 20 0 -5 click 30 40",
        "move 10 20 type hello",
        "drag 1 2 3 4 click 5 6",
        "double 10 20 press return",
        "wait 500 click 10 20",
    ):
        p = parse_line(line, width=200, height=200)
        assert isinstance(p, Rejected) and "one command per line" in p.reason, line
    # The brain's own bracket/parenthesis annotations are not commands.
    annotated = parse_line("move 10 72  [release where pressed]", width=200, height=200)
    assert isinstance(annotated, Command) and annotated.args == {"x": 10, "y": 72}
    annotated = parse_line('drag 10 16 70 74 (button "Delete selected")', width=200, height=200)
    assert isinstance(annotated, Command) and annotated.args == {"x1": 10, "y1": 16, "x2": 70, "y2": 74}
