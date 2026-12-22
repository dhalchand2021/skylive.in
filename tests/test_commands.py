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

def test_incremental_parser_supports_multiline_say():
    p = LineParser()
    assert p.feed('say "The three visible things are:\n') == []
    out = p.feed('1. PowerShell\n2. ChatGPT\n3. Browser"\n')
    assert len(out) == 1
    assert out[0].verb == "say"
    assert out[0].args["text"] == "The three visible things are:\n1. PowerShell\n2. ChatGPT\n3. Browser"

def test_multiline_say_supports_escaped_quotes():
    p = LineParser()
    out = p.feed('say "He said \\"hello\\" \nand left"\n')

    assert len(out) == 1
    assert out[0].args["text"] == 'He said "hello" \nand left'


def test_multiple_multiline_say_commands():
    p = LineParser()
    out = p.feed('say "First\nmessage"\nsay "Second\nmessage"\n')

    assert len(out) == 2
    assert out[0].args["text"] == "First\nmessage"
    assert out[1].args["text"] == "Second\nmessage"
    assert [command.index for command in out] == [0, 1]


def test_multiline_say_supports_character_by_character_input():
    p = LineParser()
    out = []

    for char in 'say "Hello\nWorld"\n':
        out.extend(p.feed(char))

    assert len(out) == 1
    assert out[0].args["text"] == "Hello\nWorld"


def test_incomplete_multiline_say_is_rejected_on_flush():
    p = LineParser()
    assert p.feed('say "unfinished\nmessage') == []

    out = p.flush()

    assert len(out) == 1
    assert isinstance(out[0], Rejected)
    assert out[0].reason == "unterminated quoted string"


def test_normal_command_after_multiline_say():
    p = LineParser()
    out = p.feed('say "Hello\nWorld"\nclick 10 20\n')

    assert len(out) == 2
    assert out[0].verb == "say"
    assert out[0].args["text"] == "Hello\nWorld"
    assert out[1].verb == "click"
    assert out[1].args["x"] == 10
    assert out[1].args["y"] == 20


def test_streamed_multiline_say_accepts_parser_prefixes_and_smart_quotes():
    for opening, closing in [('1. say: “', '”'), ('- say "', '"'), ('`say “', '”`')]:
        p = LineParser()
        assert p.feed(opening + "First\n") == []
        out = p.feed("Second" + closing + "\nclick 10 20\n")
        assert [item.verb for item in out] == ["say", "click"]
        assert out[0].args["text"] == "First\nSecond"


def test_streamed_multiline_say_preserves_escaped_quotes_with_prefix():
    p = LineParser()
    assert p.feed('2. say "He said \\"hello\\"\n') == []
    out = p.feed('again"\n')
    assert out[0].args["text"] == 'He said "hello"\nagain'

