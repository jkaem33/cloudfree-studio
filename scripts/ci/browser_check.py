"""Start the real server with made-up chats and pictures and open its pages in real browsers.

Used by the job "browsers" of .github/workflows/ci.yml, after `npm run build`:

    cd server && uv run python ../scripts/ci/browser_check.py --home <empty folder> --pictures <folder> [--browsers webkit]

No model, no network besides loopback. The checks are in web/tools/browser/check.mjs.
"""

import argparse
import json
import os
import random
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[2]
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
CHATS, IMAGES = 450, 900
# Half a pasted sentence as the name of a chat, with a word no line breaks by itself: on a phone nothing may get wider with it
LONG = "A name that goes on and on because somebody pasted half a letter into the field, with a " + "very" * 40 + "longword"


def seed(home: Path) -> None:
    rng = random.Random(7)
    chats, images, previews = home / "data/chats", home / "media/images", home / "media/previews"
    for folder in (chats, images, previews):
        folder.mkdir(parents=True)
    now = datetime.now(timezone.utc).astimezone()
    for i in range(CHATS):
        at, cid = (now - timedelta(hours=7 * i)).isoformat(), f"{rng.getrandbits(128):032x}"
        messages = [{"id": f"{rng.getrandbits(64):016x}", "role": role, "content": text, "created_at": at} for role, text in
                    (("user", "Can you explain this table?"), ("assistant", "**Yes.**\n\n| A | B |\n|---|---|\n| 1 | 2 |\n\n`x = 1`"))]
        (chats / f"{cid}.json").write_text(json.dumps({
            "id": cid, "title": f"Example chat with a rather long name, number {i}" if i else LONG, "auto_title": False,
            "created_at": at, "updated_at": at, "messages": messages}), encoding="utf-8")
    sizes = [(1024, 1024), (1280, 768), (768, 1280)]
    for k, (w, h) in enumerate(sizes):
        picture = Image.new("RGB", (w, h), (40 + 70 * k, 120, 160))
        ImageDraw.Draw(picture).ellipse((w // 4, h // 4, 3 * w // 4, 3 * h // 4), fill=(230, 180, 60 + 60 * k))
        picture.save(home / f"{k}.png")
    for i in range(IMAGES):
        at, k = now - timedelta(minutes=97 * i), rng.randrange(3)
        iid = at.strftime("%Y%m%d-%H%M%S-") + f"{rng.getrandbits(24):06x}"
        os.link(home / f"{k}.png", images / f"{iid}.png")
        (images / f"{iid}.json").write_text(json.dumps({
            "id": iid, "file": f"{iid}.png", "prompt": f"A colored ball, number {i}", "preset": "entwurf",
            "width": sizes[k][0], "height": sizes[k][1], "steps": 8, "seed": i, "created_at": at.isoformat(),
            "duration_s": 85, "favorit": i % 9 == 0, "sterne": i % 6}), encoding="utf-8")

    # A failed job of today: on a phone it takes a row of its own
    at = now.isoformat()
    (home / "data/jobs.json").write_text(json.dumps({"next_sheet": 5001, "jobs": [{
        "id": "f" * 16, "sheet": "B-5000", "prompt": "A colored ball that did not work out", "negative_prompt": "",
        "preset": "entwurf", "width": 1280, "height": 768, "seed": 1, "state": "fehler", "phase": None, "created_at": at,
        "started_at": at, "finished_at": at, "expected_seconds": 60.0, "progress": 0.4, "step": 3, "step_estimate": 3,
        "steps": 8, "image_id": None, "error": "The image engine stopped early.", "note": None, "parent_id": None,
        "engine": "drawthings", "hold": None, "hold_kind": None, "order": 1}]}), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", type=Path, required=True)
    parser.add_argument("--pictures", type=Path, required=True)
    parser.add_argument("--port", type=int, default=8879)
    parser.add_argument("--browsers", default="chromium,firefox,webkit")
    args = parser.parse_args()
    home = args.home.resolve()
    if home.exists() and any(home.iterdir()):
        parser.error("--home must be an empty folder")
    args.pictures.mkdir(parents=True, exist_ok=True)
    seed(home)
    base = f"http://localhost:{args.port}/"
    log = args.pictures / "server.log"
    # The list of engine files lies in the user's folder, outside STUDIO_HOME: never write to the one of the person.
    # (Linux asks the system for that folder and ignores HOME.) The browsers of Playwright keep the real one.
    user = home / "user"
    user.mkdir()
    own = {"HOME": str(user), "USERPROFILE": str(user), "LOCALAPPDATA": str(user / "AppData/Local")}
    with log.open("wb") as out:
        server = subprocess.Popen([sys.executable, "-m", "studio_server"], stdout=out, stderr=out,
                                  env={**os.environ, **own, "STUDIO_HOME": str(home), "STUDIO_PORT": str(args.port)})
        try:
            for _ in range(120):
                if server.poll() is not None:
                    break
                try:
                    OPENER.open(base + "api/status", timeout=2).close()
                    break
                except OSError:
                    time.sleep(0.5)
            else:
                server.terminate()
                server.wait(20)
            if server.poll() is not None:
                print(log.read_text(errors="replace")[-3000:])
                return 1
            return subprocess.run(["node", str(ROOT / "web/tools/browser/check.mjs"), base, str(args.pictures.resolve()),
                                   args.browsers]).returncode
        finally:
            server.terminate()
            server.wait(20)


if __name__ == "__main__":
    raise SystemExit(main())
