"""The Windows UIA planner must describe the actions its client can execute."""
from freefall.brain.prompt import system_prompt


def test_windows_background_uses_nonactivating_element_instructions():
    prompt = system_prompt(platform="windows", background=True, elements=True)
    assert "Mode: Windows background" in prompt
    assert 'type #N "text"' in prompt
    assert "append" in prompt
    assert "press #N" in prompt
    assert "on a text field it focuses it" not in prompt
    assert "focus field #N" not in prompt
    assert "focus #N " not in prompt
    assert 'type "text" ' not in prompt
    assert "press KEY[+KEY]" not in prompt
    assert "ctrl+a" in prompt and "replace" in prompt


def test_background_without_elements_still_describes_windows_input_limits():
    prompt = system_prompt(platform="windows", background=True)
    assert "Mode: Windows background" in prompt
    assert "foreground" in prompt
    assert 'type "text" ' not in prompt
    assert "press KEY[+KEY]" not in prompt
    assert 'open "Name"' in prompt
    assert "currently bound target" in prompt
    assert "Do not repeat" in prompt


def test_drive_and_other_platforms_keep_their_existing_element_semantics():
    for options in ({"platform": "windows"}, {"platform": "macos", "background": True}):
        prompt = system_prompt(elements=True, **options)
        assert "on a text field it focuses it" in prompt
        assert "focus #N " in prompt
        assert "Mode: Windows background" not in prompt


def test_guide_does_not_gain_background_actions():
    prompt = system_prompt(platform="windows", background=True, guide=True, elements=True)
    assert "Mode: Windows background" not in prompt
    assert 'type #N "text"' not in prompt
