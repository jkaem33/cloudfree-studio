# Guide for AI agents

This file is for AI coding agents (Claude Code, Codex, Cursor and others) that set up Cloudfree Studio for a person or work on its code. People are better served by [docs/INSTALL.md](docs/INSTALL.md).

## Setup (task: "Set up Cloudfree Studio")

The goal is a working Studio in one go: check, install the runtime, ask the person once, download, verify. Ask the person only where it says so below, and ask everything in one message (step 4).

1. **Check the hardware before downloading anything.** On a Mac:
   ```bash
   uname -sm                                            # Darwin arm64 = supported
   sw_vers -productVersion                              # 14 or later
   echo $(( $(sysctl -n hw.memsize) / 1073741824 ))     # GB of memory
   df -g ~                                              # free space
   ```
   On Linux: `uname -sm`, `free -g`, `df -h ~`, and `nvidia-smi` if it exists.
   - Intel Mac, macOS older than 14, or Windows without WSL2: stop and tell the person why (see [docs/INSTALL.md](docs/INSTALL.md#other-hardware)).
   - Linux or WSL2: possible, but only the chat works (llama.cpp with GGUF models; images, dictation and knowledge need a Mac). Say so before you continue.

2. **Tools.** Check `xcode-select -p` (Mac only), `uv --version` and `node --version` (≥ 20). If something is missing, give the person the commands (`xcode-select --install`, `brew install uv node`) and **let them install it**: installs with admin rights or system dialogs are their decision.

3. **Install the runtime and look at the catalog.** The first command installs the Python environment and the npm packages (a few hundred MB from PyPI and npm), builds the interface and downloads no model. The second is read-only:
   ```bash
   ./setup.sh --models none
   ./setup.sh --list
   ```
   `--list` prints the catalog for this computer with the size, the fit and a `*` for each recommended entry.

4. **Ask once, in one message:**
   - **Download:** the size of the recommended set from `--list` (on a Mac with 32 GB ~49 GB, 30–90 minutes), from huggingface.co, github.com and static.libnnc.org. Offer the alternatives: `--models minimal` (smallest chat model), `--no-extras` (without helper model, dictation, knowledge and upscaling), or no models now (the app's welcome screen then recommends models for their hardware).
   - **License:** if the recommended set contains Qwen Image 2.1 (a Mac with enough memory), tell them it is under the *Qwen Research License* (non-commercial use; text: https://huggingface.co/Qwen/Qwen-Image-2.1/blob/main/LICENSE) and ask whether they have read and accept it. Never accept it for them.
   - **Storage location:** only if they mentioned another place or `df` shows too little space under `~/Projekte/studio`. Then set `export STUDIO_HOME=…` before every command (including step 3) and tell them to add it to `~/.zprofile`.

5. **Download the models in one go.** It takes long, so run it in the background if your tool can:
   ```bash
   ./setup.sh --models recommended --accept-licenses   # only if the person accepted the license in step 4
   ./setup.sh --models recommended                     # otherwise: models that need consent are skipped
   ```
   Use their choice instead of `recommended` if they made one (`minimal` or ids from `--list`), add `--no-extras` if they asked for it, and skip this step if they want to choose in the app. Setup adds the engines the models need (for example the matching llama.cpp build), downloads everything from the catalog and verifies every file by sha256. If it ends with errors, run the same command again (downloads resume). If a checksum stays wrong, **do not** bypass the check: report it to the person.

6. **Verify:**
   ```bash
   ./setup.sh --verify
   cd server && uv run pytest -q && cd ..
   cd web && npx tsc -b --noEmit && npx vitest run && cd ..
   ```

7. **Start** and test briefly. First check whether something already answers on port 8790 (`curl -s http://localhost:8790/api/status`): if so, the person's Studio is running; leave it alone and skip the start.
   ```bash
   ./start.sh &
   curl -s http://localhost:8790/api/status | head -c 600
   ```
   Check: `models.needs_setup` is `false` (a chat model is installed), and on a Mac with the image model `engine.ready` is `true`. Then stop the server again (`kill -INT <pid>`) unless the person wants it running. Without models, `needs_setup` is `true` on purpose: tell the person that the app opens a welcome screen that recommends models for their hardware.

8. **Optional Mac app:** `./mac-app/build.sh --install` (needs `swiftc`). Ask first whether it should go to `/Applications`.

9. **Report** in a few lines: what was installed, where (`STUDIO_HOME`), how to start (`./start.sh` or the app), and that models can be added or removed later under Settings › Models.

## Rules for agents

- **Create or change nothing outside the repo and `STUDIO_HOME`.** Do not edit shell profiles without permission. Do not install system tools yourself.
- **Never delete data.** The data folders (`data/` and `media/` in new installs, `daten/` and `medien/` in older ones) belong to the person: chats, settings and images. Never rename or move an existing install's folders. Move things to the Trash instead of `rm`.
- **Never disable checksums,** and never take models or engines from anywhere but `server/src/studio_server/catalog.json`. New downloads need a catalog entry with a pinned URL, size and sha256.
- **Never accept a license for the person.** `--accept-licenses` and the license checkbox in the app are their decision.
- **Keep it offline:** Studio itself must not load anything from the network. The only exception is a download the person starts (setup or the model manager), and it goes only to the catalog's hosts. New runtime network access, telemetry, remote fonts or CDNs are off-limits. The server binds only to `127.0.0.1`/`::1`.
- **Port 8790** belongs to the person's running Studio. For tests, start your own instance with `STUDIO_HOME=<temp>` and `STUDIO_PORT=88xx`.
- **Do not load models** while the person is using Studio (memory). `GET /api/status` shows `llm.state` and the queue.

## Working on the code

- Server: `server/src/studio_server/` (FastAPI). Tests: `cd server && uv run pytest -q`, lint: `uv run ruff check`. Tests run with fakes and need no model.
- Interface: `web/src/` (React + TypeScript). `npx tsc -b --noEmit`, `npm run lint`, `npx vitest run`, build: `npm run build` (into `server/static`).
- Mac app: `mac-app/Sources/` (Swift 6, AppKit). Build: `./mac-app/build.sh`.
- `scripts/pre-commit.sh` runs before every commit (ruff, pytest, tsc, ESLint, Vitest); install it with `scripts/install-hooks.sh`.
- Behavior is described in [SPEC.md](SPEC.md), design and accessibility rules in [DESIGN.md](DESIGN.md). Update them when you change behavior.
- **Two languages.** The interface, server messages and the Mac app are English by default with German as an option. Every visible text goes through the dictionaries in both languages: web `web/src/i18n/en|de/` (`t()`, see `web/src/i18n/README.md`), server `i18n.register(...)` / `msg()` in `server/src/studio_server/i18n.py`, Mac app `mac-app/Sources/L10n.swift`. Logs, comments and docs are English.
- **Paths.** Never join data folder names yourself: use `config.Settings` (`data_path()`, `media_path()`, `models_dir`, `engine_root`), which knows the English and the legacy layout.
- **Models and engines** are defined only in `server/src/studio_server/catalog.json` (shared by `setup.sh` and the app). Chat backends implement `llm.LLMBackend` (`MlxBackend`, `LlamaCppBackend`); image engines register in `image_engines.py`.
- **Do not rename** internal identifiers: `studio_server`, `studio-server`, `STUDIO_*`, API routes (English aliases may be added, never removed), localStorage keys, JSON keys on disk.
- Accessibility is mandatory: text ≥ 4.5:1, controls and focus ≥ 3:1, everything usable by keyboard, nothing truncated in either language (see DESIGN.md, section "Accessibility").
- The llama.cpp tests against a real `llama-server` (`tests/test_llamacpp_real.py`) run only in CI; locally they are skipped and `tests/test_llamacpp.py` uses a fake server. Do not download llama.cpp or GGUF models to a development machine just to run them.
