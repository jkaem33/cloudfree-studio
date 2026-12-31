"""setup.sh up to the check of the tools: what it advises where something is missing."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).parents[2]
NEEDED = ("bash", "uname", "sed", "awk", "head", "tail", "cat", "printf", "dirname", "df", "mkdir", "grep", "cut", "tr")


@pytest.mark.skipif(sys.platform != "linux", reason="the advice for Linux")
@pytest.mark.parametrize("node", ["v18.19.1", None])
def test_linux_gets_no_commands_of_a_mac(tmp_path, node):
    tools = tmp_path / "bin"
    tools.mkdir()
    for name in NEEDED:
        (tools / name).symlink_to(shutil.which(name))
    for name, answer in (("uv", "uv 0.1.0"), ("node", node), ("npm", node)):
        if answer:
            (tools / name).write_text(f"#!/bin/sh\necho '{answer}'\n")
            (tools / name).chmod(0o755)
    home = tmp_path / "studio"
    run = subprocess.run(["bash", str(REPO / "setup.sh")], capture_output=True, text=True, stdin=subprocess.DEVNULL,
                         env={"PATH": str(tools), "HOME": str(tmp_path), "STUDIO_HOME": str(home), "LANG": os.environ.get("LANG", "C")})
    said = run.stdout + run.stderr
    assert run.returncode == 1 and "brew" not in said
    assert "uv self update" in said and "https://nodejs.org" in said
    assert f'STUDIO_HOME="{home}" ./setup.sh' in said
