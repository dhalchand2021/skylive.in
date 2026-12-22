"""Brazilian Portuguese (pt-BR) instant commands: exact phrases matched before
any model call, with browser-only shortcut gating and safety-gate parity. No
TCP, no model, no key, no real input."""

import asyncio

import pytest

from brain_host import as_brain_host

from freefall import instant
from freefall.commands import parse_line
from freefall.safety.gate import SafetyGate


@pytest.mark.parametrize(
    "text, kind, extra",
    [
        ("rolar para baixo", "scroll", dict(dy=360)),
        ("Rola para cima", "scroll", dict(dy=-360)),
        ("rolar pra baixo 5", "scroll", dict(dy=600)),
        ("rolar para cima por 3 vezes", "scroll", dict(dy=-360)),
        ("rolar para baixo 2 linhas", "scroll", dict(dy=240)),
        ("rolar para baixo um pouco", "scroll", dict(dy=120)),
        ("rolar para cima muito", "scroll", dict(dy=-960)),
        ("por favor, rolar para baixo.", "scroll", dict(dy=360)),
        ("rolar para baixo, por favor!", "scroll", dict(dy=360)),
        ("pode rolar para cima, por favor", "scroll", dict(dy=-360)),
        ("rolar uma página inteira para baixo", "scroll", dict(pages=1.0, dy=0)),
        ("rolar para baixo duas páginas inteiras", "scroll", dict(pages=2.0)),
        ("rolar 2 páginas para baixo", "scroll", dict(pages=2.0)),
        ("rolar meia página para cima", "scroll", dict(pages=-0.5)),
        ("página para baixo", "scroll", dict(pages=1.0)),
        ("tela para cima", "scroll", dict(pages=-1.0)),
        ("rolar para baixo meia página", "scroll", dict(pages=0.5)),
        ("outra página", "scroll", dict(pages=1.0)),
        ("mais uma página inteira", "scroll", dict(pages=1.0)),
        ("próxima aba", "press", dict(keys=("control", "tab"))),
        ("proxima aba", "press", dict(keys=("control", "tab"))),
        ("ir pra próxima aba", "press", dict(keys=("control", "tab"))),
        ("mudar para a próxima aba", "press", dict(keys=("control", "tab"))),
        ("ir para a aba anterior", "press", dict(keys=("control", "shift", "tab"))),
        ("trocar pra aba anterior", "press", dict(keys=("control", "shift", "tab"))),
        ("aumentar o zoom", "press", dict(keys=("cmd", "="))),
        ("diminuir o zoom", "press", dict(keys=("cmd", "-"))),
        ("reduzir zoom", "press", dict(keys=("cmd", "-"))),
        ("tirar o zoom", "press", dict(keys=("cmd", "-"))),
        ("clicar", "click", dict(count=1, button="left")),
        ("clique", "click", dict(count=1, button="left")),
        ("clicar aqui", "click", dict(count=1, button="left")),
        ("clique duplo", "click", dict(count=2)),
        ("duplo clique", "click", dict(count=2)),
        ("clique duplo aqui", "click", dict(count=2)),
        ("clique direito", "click", dict(button="right")),
        ("clicar com o botão direito", "click", dict(button="right")),
        ("clique com o botao direito", "click", dict(button="right")),
        ("digitar olá", "type", dict(text="olá")),
        ('digitar "olá, tudo bem?"', "type", dict(text="olá, tudo bem?")),
        ("digite mundo", "type", dict(text="mundo")),
        ("abrir Chrome", "open", dict(text="Chrome")),
        ("pode abrir o Safari", "open", dict(text="Safari")),
        ("abrir a pasta Downloads", "open", dict(text="Downloads")),
        ("abrir pasta de Projetos", "open", dict(text="Projetos")),
        ("abrir example.com", "open", dict(text="https://example.com")),
    ],
)
def test_pt_br_grammar_matches(text, kind, extra):
    m = instant.match(text, platform="macos")
    assert m is not None and m.kind == kind, text
    for k, v in extra.items():
        assert getattr(m, k) == v, (text, k)


@pytest.mark.parametrize(
    "phrase, expected_pages",
    [
        ("rolar uma página para baixo", 1.0),
        ("rolar um página para baixo", 1.0),
        ("rolar duas páginas para baixo", 2.0),
        ("rolar dois páginas para baixo", 2.0),
        ("rolar três páginas para baixo", 3.0),
        ("rolar tres páginas para baixo", 3.0),
        ("rolar quatro páginas para baixo", 4.0),
        ("rolar cinco páginas para baixo", 5.0),
        ("rolar para baixo uma página", 1.0),
        ("rolar para baixo duas páginas inteiras", 2.0),
        ("rolar para cima três telas", -3.0),
        ("rolar 1 página para baixo", 1.0),
        ("rolar 2 páginas para baixo", 2.0),
        ("rolar 3 páginas para baixo", 3.0),
        ("rolar 4 páginas para baixo", 4.0),
        ("rolar 5 páginas para baixo", 5.0),
        ("rolar para baixo 1 página", 1.0),
        ("rolar para cima 4 páginas", -4.0),
    ],
)
def test_pt_br_page_number_words_and_digits(phrase, expected_pages):
    m = instant.match(phrase, platform="windows")
    assert m is not None and m.kind == "scroll" and m.pages == expected_pages, phrase


MAC_SHORTCUTS = {
    "find": ("cmd", "f"),
    "back": ("cmd", "["),
    "forward": ("cmd", "]"),
    "reload": ("cmd", "r"),
    "new_tab": ("cmd", "t"),
    "undo": ("cmd", "z"),
}
OTHER_SHORTCUTS = {
    "find": ("control", "f"),
    "back": ("alt", "left"),
    "forward": ("alt", "right"),
    "reload": ("control", "r"),
    "new_tab": ("control", "t"),
    "undo": ("control", "z"),
}


@pytest.mark.parametrize(
    "text, name",
    [
        ("buscar na página", "find"),
        ("procurar nesta pagina", "find"),
        ("pesquisar na página", "find"),
        ("localizar nesta página", "find"),
        ("abrir a barra de pesquisa", "find"),
        ("abre barra de busca", "find"),
        ("voltar", "back"),
        ("voltar uma página", "back"),
        ("voltar atrás", "back"),
        ("volta pra trás", "back"),
        ("ir para trás", "back"),
        ("ir pra tras", "back"),
        ("avançar", "forward"),
        ("avancar", "forward"),
        ("ir para frente", "forward"),
        ("ir pra a frente", "forward"),
        ("ir adiante", "forward"),
        ("recarregar a página", "reload"),
        ("recarrega", "reload"),
        ("atualizar a página", "reload"),
        ("atualiza esta pagina", "reload"),
        ("atualizar", "reload"),
        ("nova aba", "new_tab"),
        ("abrir uma nova aba", "new_tab"),
        ("abre nova aba", "new_tab"),
        ("desfazer", "undo"),
        ("desfazer isso", "undo"),
    ],
)
def test_pt_br_shortcuts_map_per_platform(text, name):
    mac = instant.match(text, platform="macos", app="Safari")
    win = instant.match(text, platform="windows", app="chrome.exe")
    linux = instant.match(text, platform="linux", app="Firefox")
    assert mac is not None and mac.kind == "press" and mac.keys == MAC_SHORTCUTS[name]
    assert win is not None and win.kind == "press" and win.keys == OTHER_SHORTCUTS[name]
    assert linux is not None and linux.kind == "press" and linux.keys == OTHER_SHORTCUTS[name]


@pytest.mark.parametrize("app", ["Xcode", "Mail", "Visual Studio Code", None])
def test_pt_br_browser_shortcuts_stay_browser_only_while_undo_is_global(app):
    for phrase in (
        "buscar na página",
        "pesquisar na página",
        "voltar",
        "avançar",
        "atualizar a página",
        "nova aba",
        "abrir a barra de pesquisa",
        "abrir uma nova aba",
    ):
        assert instant.match(phrase, platform="windows", app=app) is None, (app, phrase)
    assert instant.match("desfazer", platform="windows", app=app).keys == ("control", "z")


def test_pt_br_repeat_within_window():
    last = (100.0, 0, 360)
    again = instant.match("de novo", last_scroll=last, now=110.0)
    once_more = instant.match("mais uma vez", last_scroll=last, now=110.0)
    keep = instant.match("continuar rolando", last_scroll=last, now=110.0)
    more = instant.match("mais um pouco", last_scroll=last, now=105.0)
    little_more = instant.match("um pouco mais", last_scroll=last, now=105.0)
    another = instant.match("outra página", last_scroll=(100.0, 0, -680), now=105.0)
    assert again is not None and again.kind == "repeat" and again.scale == 1.0
    assert once_more is not None and once_more.kind == "repeat" and once_more.scale == 1.0
    assert keep is not None and keep.kind == "repeat" and keep.scale == 1.0
    assert more is not None and more.kind == "repeat" and more.scale == 0.5
    assert little_more is not None and little_more.kind == "repeat" and little_more.scale == 0.5
    assert (
        another is not None
        and another.kind == "repeat"
        and instant.plan(another, 1280, 800) == ["scroll 640 400 0 -680"]
    )
    assert instant.match("de novo", last_scroll=last, now=120.0) is None
    assert instant.match("de novo") is None
    assert instant.match("mais um pouco") is None
    assert instant.match("continuar") is None


@pytest.mark.parametrize(
    "text",
    [
        "buscar Jev na página",
        "voltar para a caixa de entrada",
        "avançar este email para Ana",
        "atualizar o aplicativo",
        "nova aba com gmail",
        "abrir configurações e ativar modo escuro",
        "abrir o arquivo no Preview",
        "abrir a pasta",
        "abrir o aplicativo",
        "abrir aquele arquivo",
        "digitar uma resposta para Ana",
        "digitar esse texto",
        "clicar no botão enviar",
        "resetar o zoom",
        "zoom",
        "rolar",
        "rolar para",
        "rolar para baixo e clicar comprar",
        "rolar para baixo 0",
        "rolar para baixo 31",
        "rolar para baixo 500",
        "rolar 0 páginas para baixo",
        "rolar 11 páginas para baixo",
        "rolar 40 páginas para baixo",
        "rolar dez páginas para baixo",
        "páginas para baixo",
        '"desfazer"',
        "não",
        "sim",
        "para",
        "mais",
        "por favor",
        "pode",
        "abrir",
        "digitar",
    ],
)
def test_pt_br_ambiguous_or_longer_requests_go_to_the_model(text):
    assert instant.match(text, platform="macos", app="Safari") is None


@pytest.mark.parametrize("platform", ["macos", "windows"])
def test_pt_br_planned_lines_pass_the_safety_gate(monkeypatch, platform):
    as_brain_host(monkeypatch, platform)
    gate = SafetyGate(platform=platform)
    for text in ("rolar para baixo", "próxima aba", "aumentar o zoom", "buscar na página", "voltar", "desfazer"):
        lines = instant.plan(instant.match(text, platform=platform, app="Google Chrome"), 640, 400)
        assert len(lines) == 1
        cmd = parse_line(lines[0], width=640, height=400)
        assert asyncio.run(gate.check(cmd)).action == "allow", lines
