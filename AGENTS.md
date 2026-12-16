# Guide for AI agents

This file is for AI coding agents (Claude Code, Codex, Cursor and others) that set up Cloudfree Studio for a person or work on its code. People are better served by [docs/INSTALL.md](docs/INSTALL.md).

## Setup (task: "Set up Cloudfree Studio")

Follow the steps in order. Ask the person only where it says so below.

1. **Check the hardware before downloading anything.**
   ```bash
   uname -m                         # must be arm64
   sw_vers -productVersion          # 14 or later
   echo $(( $(sysctl -n hw.memsize) / 1073741824 ))   # GB of RAM, 32 recommended
   df -g ~                          # ~60 GB free
   ```
   On Intel, macOS < 14 or < 60 GB free: stop and tell the person why.
   With < 32 GB RAM: warn them (the models will not fit) and ask whether to continue anyway.

2. **Tools.** Check `xcode-select -p`, `uv --version` and `node --version` (≥ 20).
   If something is missing, give the person the commands (`xcode-select --install`, `brew install uv node`) and **let them install it**: installs with admin rights or system dialogs are their decision.

3. **Storage location.** The default is `~/Projekte/studio`. Ask only if the person mentioned another place or there is not enough space there; then set `export STUDIO_HOME=…` before every command and tell them to add it to `~/.zprofile`.

4. **Announce the download.** Before the next step, tell the person: ~55 GB from github.com, huggingface.co and static.libnnc.org, 30–90 minutes depending on the connection. Get their OK.

5. **Run setup.** It takes long, so run it in the background if your tool can:
   ```bash
   ./setup.sh
   ```
   If it ends with errors, run it again (downloads resume). If a checksum stays wrong, **do not** bypass the check. Report it to the person.

6. **Verify:**
   ```bash
   ./setup.sh --verify
   cd server && uv run pytest -q && cd ..
   cd web && npx tsc --noEmit -p . && npx vitest run && cd ..
   ```

7. **Start** and test briefly:
   ```bash
   ./start.sh &            # or: ./mac-app/build.sh --install and open the app
   curl -s http://localhost:8790/api/status | head -c 400
   ```
   `engine.ready` must be `true`. Then stop the server again (`kill -INT <pid>`) unless the person wants it running.

8. **Optional Mac app:** `./mac-app/build.sh --install` (needs `swiftc`). Ask first whether it should go to `/Applications`.

## Rules for agents

- **Create or change nothing outside the repo and `STUDIO_HOME`.** Do not edit shell profiles without permission.
- **Never delete data.** `STUDIO_HOME/daten` (chats, settings) and `STUDIO_HOME/medien` (images) belong to the person. Move things to the Trash instead of `rm`.
- **Never disable checksums,** and never take models from sources other than the ones in `setup.sh`.
- **Keep it offline:** Cloudfree Studio itself must not load anything from the network. New runtime dependencies on the network, telemetry, remote fonts or CDNs are off-limits. The server binds only to `127.0.0.1`/`::1`.
- **Port 8790** belongs to the person's running Studio. For tests, start your own instance with `STUDIO_HOME=<temp>` and `STUDIO_PORT=88xx`.
- **Do not load models** while the person is using Studio (memory). `GET /api/status` shows `llm.state` and the queue.

## Working on the code

- Server: `server/src/studio_server/` (FastAPI). Tests: `cd server && uv run pytest -q`, lint: `uv run ruff check`.
- Interface: `web/src/` (React + TypeScript). `npx tsc --noEmit -p .`, `npm run lint`, `npx vitest run`, build: `npm run build` (into `server/static`).
- Mac app: `mac-app/Sources/` (Swift 6, AppKit). Build: `./mac-app/build.sh`.
- `scripts/pre-commit.sh` runs before every commit (ruff, pytest, tsc, ESLint, Vitest); install it with `scripts/install-hooks.sh`.
- Behavior is described in [SPEC.md](SPEC.md), design and accessibility rules in [DESIGN.md](DESIGN.md). Update them when you change behavior.
- The UI is German for now and becomes bilingual (English default, German optional). Do not rename internal identifiers (`studio_server`, `STUDIO_*`, paths, API routes, localStorage keys).
- Accessibility is mandatory: text ≥ 4.5:1, controls and focus ≥ 3:1, everything usable by keyboard, nothing truncated (see DESIGN.md, section "Accessibility").
