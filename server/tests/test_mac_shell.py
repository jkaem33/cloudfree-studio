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


def body(name: str, start: str) -> str:
    """The function that begins with `start`, up to its closing brace."""
    text = source(name)
    begin = text.index(start)
    indent = begin - (text.rfind("\n", 0, begin) + 1)
    return text[begin:text.index("\n" + " " * indent + "}\n", begin)]


def test_enterprise_stops_copying_without_the_page_script():
    """No script runs in the sealed frame that shows HTML from an answer, so macOS has to refuse as well."""
    sealed = body("StudioWebView.swift", "final class SealedWebView: StudioWebView {")
    assert "menu.removeAllItems()" in sealed and "menu.cancelTrackingWithoutAnimation()" in sealed
    assert "func copy(_ sender: Any?) {}" in sealed and "func cut(_ sender: Any?) {}" in sealed
    assert re.search(r"draggingSession:sourceOperationMaskForDraggingContext:\)\n.*NSDragOperation \{ \[\] \}", sealed)
    assert "AppConfig.enterprise ? SealedWebView(" in source("StudioWebView.swift")
    for file in SOURCES.glob("*.swift"):
        if file.name != "StudioWebView.swift":
            assert "StudioWebView(frame" not in file.read_text(encoding="utf-8"), f"{file.name}: use StudioWebView.make"


def test_every_server_start_has_its_own_key():
    config, server = source("AppConfig.swift"), source("ServerController.swift")
    assert "static let secret" not in config
    launch = body("ServerController.swift", "private func launch()")
    assert launch.index("AppConfig.renewSecret()") < launch.index("AppConfig.secret +")
    assert 'env["STUDIO_ENTERPRISE_KEY"] = "stdin"' in launch, "not in the environment, which other programs can read"
    assert "AppConfig.dropSecret()" in body("ServerController.swift", "private func processExited(")
    assert "!AppConfig.restricted || process?.isRunning == true, await StudioStatus.fetch" in server


def test_the_key_goes_only_to_a_server_that_signed_a_fresh_value():
    send = body("AppConfig.swift", "static func send(")
    assert send.index("let nonce = hex(randomBytes())") < send.index("guard (response as?") < send.index("X-Studio-Session")
    assert "proven(body, nonce: nonce, key: key)" in send
    proven = body("AppConfig.swift", "static func proven(")
    assert "!key.isEmpty" in proven and "HMAC<SHA256>.isValidAuthenticationCode" in proven


def test_the_page_ends_with_its_server():
    app = source("AppDelegate.swift")
    for event in ("onRestartRequested", "onEnded"):
        assert "forgetPage()" in re.search(rf"server\.{event} = \{{(.*?)\n        \}}", app, re.S)[1], event
    forget = body("WebWindowController.swift", "func forgetPage()")
    assert "webView = nil" in forget and "httpCookieStore.delete(cookie)" in forget
    assert "cookie.value != AppConfig.secret { forgetPage() }" in body("WebWindowController.swift", "func showStudio(")


def test_macos_keeps_no_picture_of_a_window():
    for file in SOURCES.glob("*.swift"):
        text = file.read_text(encoding="utf-8")
        for made in re.finditer(r"let (\w+) = NS(?:Window|Panel)\(", text):
            assert f"{made[1]}.isRestorable = false" in text[made.end():made.end() + 1000], f"{file.name}: {made[1]}"
    assert 'setFrameAutosaveName("CloudfreeHauptfenster")' in source("WebWindowController.swift")


def test_only_the_page_itself_talks_to_the_app():
    for name in ("BlockedHint.swift", "NotificationBridge.swift", "WebWindowController.swift"):
        text = source(name)
        handlers = text.split("didReceive message: WKScriptMessage")[1:]
        assert handlers, name
        for handler in handlers:
            assert "message.frameInfo.isMainFrame" in handler[:500], name
    outside = body("WebWindowController.swift", "private func openOutside(")
    assert "!AppConfig.restricted" in outside and ".linkActivated" in outside and "isMainFrame != false" in outside
    assert source("WebWindowController.swift").count("NSWorkspace.shared.open(url)") == 1


def test_a_picture_never_takes_the_place_of_studio_in_the_window():
    web = "WebWindowController.swift"
    assert "config.isPage" in body(web, "func showStudio(")
    assert "web.reload() } else { open(web) }" in body(web, "func reload()"), "Reload leads back to Studio"
    assert "if config.isPage(url) { webView.load(action.request) }" in source(web)
    policy = source(web).split("decidePolicyFor action: WKNavigationAction")[1]
    assert policy.index("shouldPerformDownload") < policy.index('hasPrefix("/media/")') < policy.index("config.isStudio(url) {\n            decisionHandler(.allow)")


def test_switches_for_tests_do_nothing_in_the_protected_modes():
    assert "restricted ? nil" in body("AppConfig.swift", "static func testSwitch(")
    for file in SOURCES.glob("*.swift"):
        assert not re.search(r'environment\["CLOUDFREE_(SNAPSHOT|MENU_DUMP|TEST_\w+)"\]|env\["CLOUDFREE_(SNAPSHOT|MENU_DUMP|TEST)',
                             file.read_text(encoding="utf-8")), file.name
