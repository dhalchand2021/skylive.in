import pytest

from freefall.brain.prompt import K2_STYLE, system_prompt
from freefall.config import Config
from freefall.providers.fake import FakeProvider
from freefall.server.session import Session


@pytest.mark.parametrize("guide", [True, False])
@pytest.mark.parametrize("draw", [True, False])
def test_reply_style_is_optional_and_keeps_mode_rules(guide, draw):
    options = dict(guide=guide, draw=draw, platform="macos", app_client=True, language="en")
    plain = system_prompt(**options)
    styled = system_prompt(**options, k2_personality=True)
    assert K2_STYLE not in plain
    assert styled.count(K2_STYLE) == 1
    assert "35 to 65 words" in styled
    assert "keep it brief" not in styled
    assert "one or two short, plain sentences" not in styled
    assert "never operate" in styled if guide else "Never send, delete" in styled


def test_only_planner_uses_client_personality():
    session = Session(Config(provider="ollama:fixture", decider="fake"))
    session.mode = "guide"
    model = FakeProvider([])
    assert not session.brain(planning=True, model=model).cfg.k2_personality
    session.capabilities.add("replies.k2")
    assert session.brain(planning=True, model=model).cfg.k2_personality
    assert not session.brain(planning=False, model=model).cfg.k2_personality
