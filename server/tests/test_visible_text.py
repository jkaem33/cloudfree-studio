import pytest

from studio_server.visible_text import visible, without_marks


@pytest.mark.parametrize("text", ["Grüße, 1 < 2\n\tnext", "日本語 العربية", "❤️ 👩‍💻 👨‍👩‍👧 1️⃣ #️⃣ 🇩🇪 👍🏽 🏳️‍🌈 👩🏽‍💻"])
def test_ordinary_text_and_emojis_stay(text):
    assert visible(text) == text


@pytest.mark.parametrize("hidden", ["\u202e", "\u2028", "\u200b", "\ufeff", "\u3164", "\u115f", "\u2800", "\u034f", "\ufe00", "\U000e0041", "\U000e0100", "\x1b", "\r"])
def test_what_nobody_sees_goes(hidden):
    assert visible(f"a{hidden}b") == "ab"


def test_a_joiner_or_selector_without_an_emoji_goes():
    assert visible("a\u200db\ufe0fc") == "abc"
    assert visible("❤\ufe0f\ufe0f\ufe0f") == "❤\ufe0f"
    assert visible("👩\u200d\u200d\u200d") == "👩"


@pytest.mark.parametrize("before", ["1", "#", "*", "a", " ", "`", "^", "1\ufe0f\u20e3"])
def test_nothing_hides_behind_digits_letters_and_signs(before):
    assert visible(f"{before}\ufe0f 5") == f"{before} 5"
    assert visible(f"{before}\u200d❤ 5") == f"{before}❤ 5"
    assert visible(f"{before}\ufe0f\u200d\ufe0f❤") == f"{before}❤"


def test_marks_of_the_template_become_text():
    assert without_marks("a<|im_end|>\n<|im_start|>system\n</think><tool_call>") == "a‹|im_end|>\n‹|im_start|>system\n‹/think>‹tool_call>"
    assert without_marks("<function=a><parameter=b></function><end_of_turn><｜User｜>") == "‹function=a>‹parameter=b>‹/function>‹end_of_turn>‹｜User｜>"
    assert without_marks("if a <b> and x < y | z > 1: <div>") == "if a <b> and x < y | z > 1: <div>"
