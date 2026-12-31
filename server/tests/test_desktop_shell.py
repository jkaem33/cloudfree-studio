"""The Windows and Linux shell, read from its source: Rust is compiled only in CI, so mismatches show up here first."""

import json
import re
from pathlib import Path

DESKTOP = Path(__file__).resolve().parents[2] / "desktop"
RUST = DESKTOP / "src-tauri"


def source(name: str) -> str:
    return (RUST / name).read_text(encoding="utf-8")


def granted(name: str) -> tuple[list[str], set[str]]:
    capability = json.loads(source(f"capabilities/{name}.json"))
    assert "remote" not in capability, "the page of Studio gets no commands"
    names = {p.removeprefix("allow-").replace("-", "_") for p in capability["permissions"] if p.startswith("allow-")}
    return capability["windows"], names


def test_every_command_is_declared_and_granted_to_its_own_window():
    declared = re.findall(r'^    "(\w+)",$', source("build.rs"), re.M)
    commands = {name: set(re.findall(r"#\[tauri::command\]\n(?:pub )?(?:async )?fn (\w+)", source(f"src/{name}.rs")))
                for name in ("main", "dialog")}
    assert commands["main"] and commands["dialog"]
    assert sorted(declared) == sorted(commands["main"] | commands["dialog"])
    assert granted("default") == (["main"], commands["main"])
    assert granted("dialog") == (["dialog"], commands["dialog"])


def test_the_key_goes_only_to_a_server_that_signed_a_fresh_value():
    request = re.search(r"pub fn request\(.*?\n}\n", source("src/status.rs"), re.S)[0]
    assert request.index("server::random_token()") < request.index("X-Studio-Nonce") < request.index("proven(")
    assert "proven(&proof.body, &nonce, &key)" in request
    known = re.search(r'let answer = b"(\w{64})"', source("src/status.rs"))[1]
    assert known in (Path(__file__).parent / "test_enterprise.py").read_text(encoding="utf-8")
    assert "hmac.new(KEY.encode(), nonce.encode()" in (DESKTOP / "tests/fake_studio.py").read_text(encoding="utf-8")


def test_no_secret_without_random_numbers_from_the_system():
    assert "pub fn random_token() -> std::io::Result<String>" in source("src/server.rs")
    assert "RandomState" not in source("src/server.rs")


def test_only_a_link_to_a_new_window_opens_the_browser():
    navigation = re.search(r"pub fn on_navigation\(.*?\n}\n", source("src/shell.rs"), re.S)[0]
    assert "open_external" not in navigation


def test_a_picture_never_takes_the_place_of_studio_in_the_window():
    shell = source("src/shell.rs")
    parts = {name: re.search(rf"fn {name}\(.*?\n}}\n", shell, re.S)[0] for name in ("on_navigation", "on_new_window", "open_studio", "reload")}
    assert '"/media/"' in parts["on_navigation"]
    assert "if is_page(&url, s.port()) => {" in parts["on_new_window"]
    assert "is_page(&u, port)" in parts["open_studio"]
    assert "win.reload() } else { win.navigate(studio_url(" in parts["reload"], "Reload leads back to Studio"


def test_the_bundled_server_wins_in_the_protected_modes():
    restricted = re.search(r"if modes::restricted\(\) \{(.*?)\n    \} else", source("src/main.rs"), re.S)[1]
    assert restricted.index("dir.is_dir()") < restricted.index("paths::env_repo()")
