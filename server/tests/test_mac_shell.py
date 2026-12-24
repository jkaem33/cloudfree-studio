"""The macOS shell in Offline and Enterprise, read from its source: menus that lead out of the Mac and blocked actions.

The behavior itself needs a window and a person's click, so these tests only keep the parts in place.
"""

import re
from pathlib import Path

SOURCES = Path(__file__).resolve().parents[2] / "mac-app/Sources"
# WebKit's numbers (WKContextMenuItemTag) of entries that hand the selection to another service, logged on macOS 27:
# Search with …, Look Up, look up a picture, Translate, Writing Tools, link with highlight, Proofread, Rewrite, Summarize
LEAVING = {21, 22, 94, 95, 96, 102, 103, 104, 105}


def source(name: str) -> str:
    return (SOURCES / name).read_text(encoding="utf-8")


def test_the_context_menu_keeps_only_local_entries():
    text = source("StudioWebView.swift")
    block = re.search(r"webTags: Set<Int> = Set\(\[(.*?)\]\.joined\(\)\)", text, re.S)[1]
    block = re.sub(r"//.*", "", block)
    allowed = {n for a, b in re.findall(r"(\d+)\.\.\.(\d+)", block) for n in range(int(a), int(b) + 1)}
    allowed |= {int(n) for n in re.findall(r"\d+", re.sub(r"\d+\.\.\.\d+", "", block))}
    assert not allowed & LEAVING
    assert 0 not in allowed, "Share has no number of its own"
    assert {8, 13, 14, 15, 17, 18, 36, 37, 38, 39} <= allowed, "copy, cut, paste and spelling stay"
    assert "if AppConfig.restricted { LocalMenu.reduce(menu)" in text
    assert "allowsContextMenuPlugIns = false" in text
    assert "AppConfig.restricted ? nil : super.validRequestor" in text


def test_every_web_view_has_the_reduced_menu():
    for file in SOURCES.glob("*.swift"):
        assert not re.search(r"\bWKWebView\(frame", file.read_text(encoding="utf-8")), file.name


def test_services_exist_only_in_standard():
    menu = source("MainMenu.swift")
    assert menu.count("NSApp.servicesMenu") == 1
    assert re.search(r"if !AppConfig\.restricted \{[^}]*NSApp\.servicesMenu = ", menu)


def test_everything_enterprise_blocks_has_a_text():
    script = source("BlockedHint.swift")
    events = set(re.findall(r"'(\w+)'", re.search(r"for \(const name of \[(.*?)\]", script)[1]))
    assert events == {"copy", "cut", "drop", "dragover", "dragstart", "contextmenu"}
    texts = re.search(r"static func blocked\(.*?\n    }\n", source("L10n.swift"), re.S)[0]
    named = set(re.findall(r'"(\w+)"', "".join(re.findall(r"case (.*?):", texts))))
    assert named == events - {"dragover"} | {"print"}  # dragover comes many times before one drop
    assert "e.isTrusted" in script, "a page cannot raise the message by itself"
    assert "if !event.isARepeat" in source("AppDelegate.swift")
