"""Provider failures that echo a credential never show it.

Every key here is synthetic. Bodies mimic gateways that echo the request back:
JSON messages, plain-text bodies, query strings and auth headers.
"""

import asyncio
import json

import httpx
import pytest

from freefall.config import Config
from freefall.providers import _http, get_provider
from freefall.providers.base import Message, ProviderError
from freefall.redact import MARK, redact
from freefall.types import Frame

OR_KEY = "sk-or-v1-" + "0a" * 16  # synthetic keys, built at runtime
ODD_KEY = "zz9plural-z-alpha-synthetic-777"  # no known shape: only caught as a configured value
GOOGLE_KEY = "AIza" + "S" * 35


@pytest.fixture
def keys(monkeypatch):
    for name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "CLAUDE_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", OR_KEY)
    monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", ODD_KEY)


@pytest.fixture
def mock(monkeypatch):
    def install(handler):
        c = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        monkeypatch.setattr(_http, "client", lambda base_url="": c)

    return install


def fail_with(provider):
    async def go():
        return [c async for c in provider.stream([Message("user", "hi")], images=(Frame(b"j", 4, 2, 0.0),))]

    with pytest.raises(ProviderError) as e:
        asyncio.run(go())
    return str(e.value)


def test_json_message_echoing_the_key_is_scrubbed(keys, mock):
    body = {"error": {"message": f"Invalid API key: {OR_KEY}", "code": 401}, "user_id": "u_123"}
    mock(lambda r: httpx.Response(401, json=body))
    msg = fail_with(get_provider("openrouter:x/y", Config()))
    assert OR_KEY not in msg and "sk-or" not in msg and "u_123" not in msg
    assert "HTTP 401" in msg and "Invalid API key" in msg and MARK in msg


def test_plain_text_body_echoing_headers_and_query_is_scrubbed(keys, mock):
    body = (
        f"502 Bad Gateway\nGET /v1/chat?key={GOOGLE_KEY}&alt=sse\n"
        f"Authorization: Bearer {OR_KEY}\nx-api-key: {ODD_KEY}\n"
    )
    mock(lambda r: httpx.Response(502, content=body.encode(), headers={"content-type": "text/plain"}))
    msg = fail_with(get_provider("openrouter:x/y", Config()))
    for secret in (OR_KEY, ODD_KEY, GOOGLE_KEY):
        assert secret not in msg
    assert "HTTP 502" in msg and "502 Bad Gateway" in msg and "alt=sse" in msg
    assert "Bearer [redacted]" in msg and "key=[redacted]" in msg


def test_configured_value_without_a_known_shape_is_scrubbed(keys, mock):
    mock(lambda r: httpx.Response(400, json={"error": {"message": f"bad token {ODD_KEY}", "type": "auth_error"}}))
    msg = fail_with(get_provider("openrouter:x/y", Config()))
    assert ODD_KEY not in msg and "bad token" in msg


def test_key_at_the_cut_off_is_not_left_half_visible(keys):
    body = json.dumps({"error": {"message": "x" * 380 + OR_KEY}}).encode()
    text = _http._safe_error_text(body)
    assert len(text) <= 400 and "sk-or" not in text and OR_KEY[:12] not in text


def test_stream_error_event_is_scrubbed(keys, mock):
    events = f"data: {json.dumps({'error': {'message': 'upstream said ' + OR_KEY}})}\n\n"
    mock(lambda r: httpx.Response(200, content=events.encode(), headers={"content-type": "text/event-stream"}))
    msg = fail_with(get_provider("openrouter:x/y", Config()))
    assert OR_KEY not in msg and "upstream said" in msg


def test_error_codes_survive(keys):
    assert (
        _http._safe_error_text(json.dumps({"error": {"message": "quota", "code": "rate_limited"}}).encode())
        == "quota (rate_limited)"
    )
    assert (
        _http._safe_error_text(b'[{"error": {"message": "model not found", "status": "NOT_FOUND"}}]')
        == "model not found (NOT_FOUND)"
    )


def test_redact_shapes_and_custom_key_env(monkeypatch):
    monkeypatch.setenv("MY_CLAUDE", "plain-value-without-shape-42")
    cfg = Config()
    cfg.set_key_env("anthropic", "MY_CLAUDE")  # --key-env anthropic=MY_CLAUDE
    body = {"api_key": "ab" * 6, "note": "plain-value-without-shape-42 " + "sk-ant-api03-" + "a" * 8}
    out = redact(json.dumps(body))
    assert "ab" * 6 not in out and "plain-value-without-shape-42" not in out and "sk-ant" not in out
    assert '"note"' in out
    # ordinary words and short values stay
    assert redact("model not found (404), retry later") == "model not found (404), retry later"
    assert redact("Bearer") == "Bearer"


def test_provider_error_scrubs_its_own_message(keys):
    assert OR_KEY not in str(ProviderError(f"boom {OR_KEY}"))


@pytest.mark.parametrize("scheme", ["ApiKey", "Token", "OAuth", "Digest"])
def test_authorization_other_schemes_scrub_the_token_not_the_scheme(scheme):
    # Compat gateways echo headers back with schemes other than Bearer/Basic.
    # The scrubber must not eat the scheme word and leave the token plain.
    token = "abcdef" + "1234567890" + "secret"  # synthetic, built at runtime
    out = redact(f"upstream said Authorization: {scheme} {token} (401)")
    assert token not in out
    assert f"{scheme} {MARK}" in out


def test_jwt_is_scrubbed():
    # Synthetic three-segment shape, assembled at runtime (like the keys above)
    # so no literal token-shaped string sits in the source for secret scanners.
    jwt = ".".join(
        [
            "eyJ" + "hbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9",
            "eyJ" + "zdWIiOiJ0ZXN0LXN1YmplY3QifQ",
            "dGVzdHNpZ25hdHVyZWR1bW15",
        ]
    )
    out = redact(f"token rejected: {jwt} retry later")
    assert jwt not in out
    assert "token rejected:" in out and "retry later" in out


def test_longest_extra_secret_wins_over_its_prefix():
    long = "secret" + "1234567890"  # synthetic, built at runtime
    out = redact(f"a {long} b", extra=[long[:9], long])
    assert long not in out
    assert "4567890" not in out
    assert out == f"a {MARK} b"


@pytest.mark.parametrize("scheme", ["CustomScheme", "Foo", "x"])
def test_unknown_authorization_scheme_never_leaves_its_token(scheme):
    # A scheme the scrubber does not know cannot be told apart from the token,
    # so nothing of the value may survive (a long scheme used to be eaten
    # itself, leaving the token plain).
    token = "abcdef" + "1234567890" + "secret"  # synthetic, built at runtime
    out = redact(f"upstream said Authorization: {scheme} {token} (401)")
    assert token not in out
    assert MARK in out


FAKE_PASS = "-".join(["synthetic", "proxy", "pass"])  # built at runtime, not a literal credential


@pytest.mark.parametrize(
    "text, kept",
    [
        (f"InvalidProxy: socks5h://user:ab/{FAKE_PASS}@127.0.0.1:9", "socks5h://[redacted]@127.0.0.1:9"),
        (
            f"cannot connect to http://u:p@ss/{FAKE_PASS}@proxy.example:3128 now",
            "http://[redacted]@proxy.example:3128 now",
        ),
        ("https://api.example/v1/models is fine", "https://api.example/v1/models is fine"),
    ],
)
def test_url_credentials_are_scrubbed_whatever_the_password_holds(text, kept):
    out = redact(text)
    assert kept in out and FAKE_PASS not in out


def test_proxy_passwords_in_use_are_scrubbed_anywhere(monkeypatch):
    # A password from the proxy setting is hidden even outside a URL, raw or
    # percent-decoded; nothing needs to pass it in as extra.
    # Built at runtime from parts, so no literal looks like a credential.
    head, tail = "synthetic", "proxy-pass"
    raw, encoded = f"{head}/{tail}", f"{head}%2F{tail}"
    monkeypatch.setenv("SOCKS_PROXY", "socks5://user:" + encoded + "@127.0.0.1:9")
    out = redact(f"auth failed: {raw} and {encoded}")
    assert tail not in out and out.count(MARK) == 2


@pytest.mark.parametrize("unit", ["http://a/", "://", "a@", "http://u:p@h/"])
def test_redact_stays_fast_on_long_text_without_spaces(unit):
    # A provider can return a huge error body; the URL scrub must stay linear.
    import time

    text = unit * (200_000 // len(unit))
    start = time.perf_counter()
    out = redact(text)
    assert time.perf_counter() - start < 0.2
    assert len(out) <= len(text)


def test_redact_scans_only_the_first_64_kb():
    from freefall.redact import MAX_SCAN

    out = redact("x" * MAX_SCAN + "tail")
    assert len(out) == MAX_SCAN and "tail" not in out


def test_ollama_api_key_is_scrubbed_from_provider_errors(mock, monkeypatch):
    # public #1276, #1283: a gateway that echoes the Ollama key back.
    odd_ollama = "-".join(["zz9ollama", "synthetic", "777"])
    monkeypatch.setenv("OLLAMA_API_KEY", odd_ollama)
    mock(lambda r: httpx.Response(401, json={"error": {"message": f"bad key {odd_ollama}"}}))
    err = fail_with(get_provider("ollama:llava", Config()))
    assert odd_ollama not in err and MARK in err


def test_bearer_and_basic_with_colons_are_fully_scrubbed():
    # Gateway tokens formatted as id:secret or Basic user:pass must not leak
    # the suffix (or the whole token when the prefix before ':' is short).
    short_prefix = "v1" + ":" + "super" + "secret999"
    out = redact(f"Authorization: Bearer {short_prefix} (401)")
    assert short_prefix not in out and "secret999" not in out
    assert f"Bearer {MARK} (401)" in out

    long_prefix = "key12345" + ":" + "tail" + "secret999"
    out = redact(f"Authorization: Bearer {long_prefix}")
    assert "tail" not in out and "secret999" not in out
    assert out == f"Authorization: Bearer {MARK}"

    basic_pair = "alice" + ":" + "pass" + "word999"
    out = redact(f"Authorization: Basic {basic_pair}")
    assert "pass" not in out and "word999" not in out
    assert out == f"Authorization: Basic {MARK}"


def test_single_quoted_python_dict_headers_are_scrubbed():
    # Python repr() of dicts/httpx headers uses single quotes.
    sec = "abc" + "def" + "1234567890"
    api_hdr = redact(f"{{'x-api-key': '{sec}', 'host': 'api.example.com'}}")
    assert sec not in api_hdr
    assert f"'x-api-key': '{MARK}'" in api_hdr and "'host': 'api.example.com'" in api_hdr

    tok_hdr = redact(f"{{'Authorization': 'Token {sec}', 'host': 'api.example.com'}}")
    assert sec not in tok_hdr
    assert f"'Authorization': 'Token {MARK}'" in tok_hdr and "'host': 'api.example.com'" in tok_hdr

    json_tok = redact(json.dumps({"Authorization": f"Token {sec}", "host": "api.example.com"}))
    assert sec not in json_tok
    assert f'"Authorization": "Token {MARK}"' in json_tok

    custom_hdr = redact(f"{{'Authorization': 'CustomScheme {sec}', 'host': 'api.example.com'}}")
    assert sec not in custom_hdr
    assert MARK in custom_hdr and "'host': 'api.example.com'" in custom_hdr


def test_url_fragment_secrets_are_scrubbed_and_hash_ends_query_secret():
    sec = "frag" + "token" + "987654"
    frag_key = redact(f"https://example.com/cb#key={sec}&state=ok")
    assert sec not in frag_key
    assert f"#key={MARK}&state=ok" in frag_key

    frag_out = redact(f"https://example.com/cb#access_token={sec}&state=ok")
    assert sec not in frag_out
    assert f"#access_token={MARK}&state=ok" in frag_out

    query_out = redact(f"https://example.com/v1?key={sec}#section")
    assert sec not in query_out
    assert f"?key={MARK}#section" in query_out


def test_parenthesis_inside_tokens_is_not_truncated():
    tail = "SEC" + "RET" + "987654"
    assert redact(f"x-api-key: ab){tail}") == f"x-api-key: {MARK}"
    assert redact(f"Bearer abc){tail}") == f"Bearer {MARK}"
    assert redact(f"Basic ab){tail}") == f"Basic {MARK}"
    assert redact(f"Authorization: Bearer abc){tail}") == f"Authorization: Bearer {MARK}"
    assert redact(f"Authorization: Token ab){tail}") == f"Authorization: Token {MARK}"


def test_ordinary_text_after_bearer_and_basic_is_not_over_redacted():
    for benign in (
        "Basic usage: run",
        "Bearer 12:30:45",
        "Basic 09:15:00",
        "Bearer 12:30:45Z",
        "Bearer error: 401",
        "Bearer token: missing",
        "Basic https://example.com/docs",
        "Auth: Basic\nConnection refused",
    ):
        assert redact(benign) == benign

    sec = "sec" + "ret" + "999111"
    assert redact(f"Bearer 12:30:45:{sec}") == f"Bearer {MARK}"
    assert redact(f"Bearer {sec}: token expired") == f"Bearer {MARK}: token expired"


def test_leading_space_inside_quoted_headers_is_scrubbed():
    sec = "abc" + "def" + "1234567890"
    json_tok = redact(json.dumps({"Authorization": f" Token {sec}", "host": "api.example.com"}))
    assert sec not in json_tok
    assert f'"Authorization": " Token {MARK}"' in json_tok and '"host": "api.example.com"' in json_tok

    py_tok = redact(f"{{'Authorization': ' Token {sec}', 'host': 'api.example.com'}}")
    assert sec not in py_tok
    assert f"'Authorization': ' Token {MARK}'" in py_tok

    custom = redact(json.dumps({"Authorization": f" CustomScheme {sec}", "host": "api.example.com"}))
    assert sec not in custom
    assert MARK in custom and '"host": "api.example.com"' in custom

    api_key = redact(json.dumps({"x-api-key": f" {sec}", "host": "api.example.com"}))
    assert sec not in api_key
    assert f'"x-api-key": " {MARK}"' in api_key

    truncated = redact(f'{{"x-api-key": "{sec}')
    assert sec not in truncated and MARK in truncated


def test_header_tuple_lists_are_scrubbed():
    sec = "tup" + "sec" + "1234567890"
    pairs = repr(
        [
            ("x-api-key", sec),
            ("Authorization", f"Token {sec}"),
            ("host", "api.example.com"),
        ]
    )
    out = redact(pairs)
    assert sec not in out
    assert f"('x-api-key', '{MARK}')" in out
    assert f"('Authorization', 'Token {MARK}')" in out
    assert "('host', 'api.example.com')" in out

    spaced_and_custom = repr(
        [
            ("Authorization", f" Token {sec}"),
            ("Authorization", f"CustomScheme {sec}"),
            ("x-api-key", f"ab){sec}"),
            ("Authorization", f"Bearer ab,{sec}"),
        ]
    )
    out2 = redact(spaced_and_custom)
    assert sec not in out2
    assert f"('Authorization', ' Token {MARK}')" in out2
    assert f"('Authorization', 'Bearer {MARK}')" in out2

    raw_bytes = repr(
        [
            (b"x-api-key", sec.encode()),
            (b"authorization", f"Token {sec}".encode()),
            (b"host", b"api.example.com"),
        ]
    )
    out3 = redact(raw_bytes)
    assert sec not in out3
    assert f"(b'x-api-key', b'{MARK}')" in out3
    assert f"(b'authorization', b'Token {MARK}')" in out3
    assert "(b'host', b'api.example.com')" in out3

    double_quoted = f'[("x-api-key", "{sec}"), ("Authorization", "Token {sec}")]'
    out4 = redact(double_quoted)
    assert sec not in out4
    assert f'("x-api-key", "{MARK}")' in out4 and f'("Authorization", "Token {MARK}")' in out4

    assert redact("['x-api-key', 'content-type', 'authorization']") == "['x-api-key', 'content-type', 'authorization']"
    assert redact("('x-api-key', 'content-type', 'authorization')") == "('x-api-key', 'content-type', 'authorization')"


def test_non_url_secret_and_token_assignments_with_hash_are_scrubbed():
    tail = "SEC" + "RET" + "456789"
    assert redact(f"secret=ab#{tail}") == f"secret={MARK}"
    assert redact(f"config: secret=ab#{tail} mode=fast") == f"config: secret={MARK} mode=fast"
    assert redact(f"token=ab#{tail}") == f"token={MARK}"
    assert redact(f"api_key=ab#{tail}") == f"api_key={MARK}"

    assert redact(f"https://example.com/v1?secret={tail}#section") == f"https://example.com/v1?secret={MARK}#section"
    assert redact(f"https://example.com/v1?api_key={tail}#section") == f"https://example.com/v1?api_key={MARK}#section"

    assert redact("error: invalid token: expired") == "error: invalid token: expired"
    assert redact("not a secret: please retry") == "not a secret: please retry"
    assert redact('OSEvent("key_down", key="Backspace")') == 'OSEvent("key_down", key="Backspace")'
