# Guide for AI agents

This file is for AI coding agents (Claude Code, Codex, Cursor and others) that set up Cloudfree Studio for a person or work on its code. People are better served by [docs/INSTALL.md](docs/INSTALL.md), which also describes the ready-made apps. This guide is the installation from source; it has no security modes (Offline, Enterprise), which exist only in the packaged apps ([docs/MODES.md](docs/MODES.md)).

## Setup (task: "Set up Cloudfree Studio")

The goal is a working Studio in one go, on macOS, Windows or Linux: check, install the runtime, ask the person once, download, verify. Ask the person only where it says so below, and ask everything in one message (step 4). The steps are the same on every system; only the commands differ. On Windows use PowerShell (5.1 or 7) and the `.ps1` scripts; never change the execution policy permanently, start every script with `powershell -ExecutionPolicy Bypass -File …` instead.

1. **Check the hardware before downloading anything.**

   Mac:
   ```bash
   uname -sm                                            # Darwin arm64 = supported; x86_64 = Intel, slow
   sw_vers -productVersion                              # 15 or later (14: see below)
   echo $(( $(sysctl -n hw.memsize) / 1073741824 ))     # GB of memory
   df -g ~                                              # free space
   ```
   Windows (PowerShell):
   ```powershell
   $env:PROCESSOR_ARCHITECTURE                                                      # AMD64 = x64, ARM64 = arm64
   (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion').CurrentBuildNumber   # 19045 or later (22000+ = Windows 11)
   [math]::Floor((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB)  # GB of memory
   Get-CimInstance Win32_VideoController | Select-Object Name, DriverVersion        # graphics cards
   nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv            # NVIDIA only
   Get-PSDrive C                                                                    # free space
   ```
   Linux:
   ```bash
   uname -sm; free -g; df -h ~
   nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv   # NVIDIA only
   ldd --version | head -n 1                    # glibc 2.38 or newer for images (Ubuntu 24.04, Debian 13, Fedora 40)
   ldconfig -p | grep -q libvulkan.so.1 && echo "Vulkan loader present"
   ```
   - **Stop** and tell the person why (see [docs/HARDWARE.md](docs/HARDWARE.md)): macOS older than 14, Windows older than 10 or 32-bit, any other system.
   - **Say before you continue:** on macOS 14, setup starts, but one package (OpenCV) has no ready-made file and would have to be compiled, which is untested; on arm64 PCs (Windows or Linux) and on a Mac with an Intel processor everything runs on the processor, one image takes minutes and a clip hours, and images need Windows 11, macOS 26 or glibc 2.38; on Linux with an older glibc, images will not run; without a graphics card, images are possible but take minutes each. The PC path is not yet tested on real PC hardware.

2. **Tools.** Mac: `xcode-select -p`, `uv --version`, `node --version` (≥ 20). Windows: `uv --version`, `node --version` (≥ 20), `winget --version`. Linux: `uv --version`, `node --version` (≥ 20). If something is missing, give the person the commands and **let them install it**: installs with admin rights or system dialogs are their decision.
   - Mac: `xcode-select --install`, `brew install uv node`.
   - Windows: `winget install --id=astral-sh.uv -e` and `winget install --id=OpenJS.NodeJS.LTS -e`, then a **new** PowerShell window (PATH).
   - Linux: uv from https://docs.astral.sh/uv/getting-started/installation/, Node.js from the package manager; for graphics cards the Vulkan loader (`libvulkan1` / `vulkan-loader`).

3. **Install the runtime and look at the catalog.** The first command installs the Python environment and the npm packages (a few hundred MB from PyPI and npm), builds the interface and downloads no model. The second is read-only:
   ```bash
   ./setup.sh --models none                                        # Mac, Linux
   ./setup.sh --list
   ```
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\setup.ps1 -Models none   # Windows
   powershell -ExecutionPolicy Bypass -File .\setup.ps1 -List
   ```
   The list prints the catalog for this computer with the size, the fit and a `*` for each recommended entry, including the engine build chosen for the graphics card (llama.cpp and, on x64 PCs, stable-diffusion.cpp: CUDA, Vulkan or CPU). On Windows and Linux, setup also writes `STUDIO_HOME/desktop.json` for the desktop app.

4. **Ask once, in one message:**
   - **Download:** the size of the recommended set from the list, from huggingface.co and github.com (plus static.libnnc.org on a Mac). Typical: Mac with 32 GB ~42 GB (30–90 minutes); PC with a graphics card ~12–16 GB; PC without one ~2 GB (chat, knowledge and dictation). Offer the alternatives: `minimal` (smallest chat model), without extras (no helper model, dictation, knowledge and upscaling), or no models now (the app's welcome screen then recommends models for their hardware). On a PC without a graphics card, mention that an image model can be added later but is slow.
   - **Licenses:** for **every** entry in the set they want that needs consent, name the license, link its text and ask whether they have read and accept it. [docs/LICENSES.md](docs/LICENSES.md) has a column "Consent" for each id. In the recommended sets this is only Qwen Image 2.1 Turbo (Mac with 24 GB or more): *Qwen Research License*, non-commercial use, https://huggingface.co/Qwen/Qwen-Image-2.1/blob/main/LICENSE. Never accept a license for them. `--accept-licenses` accepts the licenses of **all** chosen models at once, so use it only if they accepted each one; otherwise install the others without it.
   - **Storage location:** only if they mentioned another place or the free space is too small on the default drive (Mac `~/Projekte/studio`, Windows `%LOCALAPPDATA%\CloudfreeStudio`, Linux see [docs/INSTALL.md](docs/INSTALL.md#4-choose-a-storage-location-optional)). Then set `STUDIO_HOME` before every command, including step 3 (`export STUDIO_HOME=…` on Mac and Linux, `$env:STUDIO_HOME = '…'` in PowerShell), and tell them how to keep it (`~/.zprofile` or `~/.bashrc`; on Windows `[Environment]::SetEnvironmentVariable('STUDIO_HOME', '…', 'User')`). Change their profile or user environment only if they say yes. On Windows, prefer a short path such as `D:\CloudfreeStudio`.

5. **Download the models in one go.** It takes long, so run it in the background if your tool can:
   ```bash
   ./setup.sh --models recommended --accept-licenses   # only if the person accepted the license in step 4
   ./setup.sh --models recommended                     # otherwise: models that need consent are skipped
   ```
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\setup.ps1 -Models recommended -AcceptLicenses   # only after consent
   powershell -ExecutionPolicy Bypass -File .\setup.ps1 -Models recommended
   ```
   Use their choice instead of `recommended` if they made one (`minimal` or ids from the list, comma-separated), add `--no-extras` / `-NoExtras` if they asked for it, and skip this step if they want to choose in the app. Setup adds the engines the models need (the llama.cpp and stable-diffusion.cpp builds for this graphics card), downloads everything from the catalog and verifies every file by sha256. If it ends with errors, run the same command again (downloads resume). If a checksum stays wrong, **do not** bypass the check: report it to the person.

6. **Verify:**
   ```bash
   ./setup.sh --verify                                   # Mac, Linux
   cd server && uv run pytest -q && cd ..
   cd web && npx tsc -b --noEmit && npx vitest run && cd ..
   ```
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\setup.ps1 -Verify   # Windows
   ```
   The full server test suite is written for macOS and Linux; on Windows, CI runs the portable part (see [CONTRIBUTING.md](CONTRIBUTING.md)). Skip pytest on Windows unless the person works on the code.

7. **Start** and test briefly. First check whether something already answers on port 8790 (`curl -s http://localhost:8790/api/status`, on Windows `curl.exe -s …`): if so, the person's Studio is running; leave it alone and skip the start.
   ```bash
   ./start.sh &                                                     # Mac, Linux
   curl -s http://localhost:8790/api/status | head -c 600
   ```
   On Windows, start it in the background with a shutdown token, so you can stop it cleanly again:
   ```powershell
   $env:STUDIO_SHUTDOWN_TOKEN = [guid]::NewGuid().ToString('N') + [guid]::NewGuid().ToString('N')
   $p = Start-Process powershell -ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-File','.\start.ps1' -WindowStyle Hidden -PassThru
   Invoke-RestMethod http://localhost:8790/api/status        # repeat until it answers (the first start builds the interface)
   Invoke-WebRequest -UseBasicParsing -Method Post -Headers @{ 'X-Studio-Shutdown-Token' = $env:STUDIO_SHUTDOWN_TOKEN } http://127.0.0.1:8790/api/app/shutdown
   ```
   Check: `models.needs_setup` is `false` (a chat model is installed), `engine.ready` is `true` when an image model is installed (Draw Things on a Mac, stable-diffusion.cpp on a PC), and `features` reports what runs on this computer and why something does not (for example `features.helper.reason` = `model_missing` on a PC without Qwen3.5 4B or 2B as GGUF). Then stop the server again (`kill -INT <pid>` on Mac and Linux, the shutdown request above on Windows) unless the person wants it running. Without models, `needs_setup` is `true` on purpose: tell the person that the app opens a welcome screen that recommends models for their hardware.

8. **Optional app.**
   - Mac: `./mac-app/build.sh --install` (needs `swiftc`). Ask first whether it should go to `/Applications`.
   - Windows and Linux: the desktop app is built only in GitHub Actions and attached to the GitHub releases (`.exe`/`.msi`, `.AppImage`/`.deb`, with `SHA256SUMS.txt`). Point the person to the release page and [docs/INSTALL.md](docs/INSTALL.md#desktop-app-windows-and-linux); downloading or installing it is their decision (the installers are unsigned, SmartScreen warns). Never build it locally and never install Rust or the Tauri CLI for it.

9. **Report** in a few lines: what was installed (including the engine builds), where (`STUDIO_HOME`), how to start (`./start.sh`, `start.ps1` or the app), what does not run on this computer and why, that models can be added or removed later under **Models** in the sidebar, and that a git install updates with `./setup.sh --update` / `.\setup.ps1 -Update` (or Settings › About & updates).

## Rules for agents

- **Create or change nothing outside the repo and `STUDIO_HOME`.** Do not edit shell profiles or the Windows user environment without permission. Do not install system tools yourself (no `winget`, `brew`, `apt` on the person's behalf), and never change the PowerShell execution policy permanently.
- **No hand-built engines.** llama.cpp and stable-diffusion.cpp come only as the catalog's release builds through setup or the model manager. These are official builds, with one exception the owner approved: stable-diffusion.cpp for Linux on arm64, which has none, is built from the unchanged source by `.github/workflows/engine-linux-arm64.yml`. Do not compile them, do not install Rust or the Tauri CLI, and do not build the desktop app locally: it is built only in GitHub Actions.
- **Never delete data.** The data folders (`data/` and `media/` in new installs, `daten/` and `medien/` in older ones) belong to the person: chats, settings and images. Never rename or move an existing install's folders. Move things to the Trash instead of `rm`.
- **Never disable checksums.** Setup and you take models and engines only from `server/src/studio_server/catalog.json`; new downloads need an entry there with a pinned URL, size and sha256. The app also has a model search on Hugging Face (`hub.py`). Adding a model from it is the person's decision and click: the entry is pinned to a revision, each file needs a SHA-256 from Hugging Face, and it is stored in `data/hub-models.json`. Engines never come from there.
- **Never accept a license for the person.** `--accept-licenses` and the license checkbox in the app are their decision.
- **Keep it local:** Studio uses the network only after a click of the person: model search and registration (huggingface.co), downloads (the catalog's hosts), the update check and an update (GitHub, PyPI, npm). A program the person connects under Settings › Connections (MCP) may use the network by itself; it starts only after a click, and Studio talks to it only on this computer. Nothing else, no telemetry, no remote fonts, no CDNs. In the Offline and Enterprise modes the server and the models have no network at all. The server binds only to `127.0.0.1`/`::1`.
- **Ports 8790, 8884 and 8886** belong to the person's running Studio (Standard, Enterprise, Offline), 8887 to the smoke test of the portable build. For tests, start your own instance with `STUDIO_HOME=<temp>` and a `STUDIO_PORT` from 8800 to 8879 (and `STUDIO_STATIC_DIR=<temp>/static` if you build the interface for it). Never stop a Studio you did not start.
- **Do not load models** while the person is using Studio (memory). `GET /api/status` shows `llm.state` and the queue.
- **Never click "Check for updates" for the person or in tests.** It asks GitHub (`api.github.com/.../releases/latest`) and must stay the person's click. Tests inject a transport or a local fake URL into `UpdateManager`. Never run `setup.sh --update` on the person's checkout unless they ask.
- **Connections (MCP) and the agent for a folder** run on the person's files. Never connect a program, start one, let a tool run without asking or accept a proposal of the agent for the person.
- **The local API (`/v1`) is off by default.** Do not switch it on for the person, and never print, log or commit its token (`data/local-api.json`).

## Working on the code

- Server: `server/src/studio_server/` (FastAPI). Tests: `cd server && uv run pytest -q`, lint: `uv run ruff check`. Tests run with fakes and need no model.
- Interface: `web/src/` (React + TypeScript). `npx tsc -b --noEmit`, `npm run lint`, `npx vitest run`, build: `npm run build` (into `server/static`).
- Mac app: `mac-app/Sources/` (Swift 6, AppKit). Build: `./mac-app/build.sh`.
- Security modes of the packaged apps: `scripts/studio_modes.py` (supervisor on every system), `scripts/model_worker.py` (approved downloads) and `server/src/studio_server/enterprise.py`. macOS: `scripts/enterprise_launcher.py` (volume and sandbox profile), `guard_mac.py`. Linux: `scripts/modes_linux.py`, `guard_linux.py`, `desktop/linux/`. Windows: `scripts/modes_windows.py`, `scripts/enterprise-setup.ps1`, `guard_windows.py`. A failed lock must stop the start, never lead to a weaker mode. Tests: `server/tests/test_modes*.py`, `test_enterprise*.py`; the real locks of Windows and Linux are tested only in CI (`scripts/ci/modes_*_check.py`). Behavior: [docs/MODES.md](docs/MODES.md).
- Portable server for the Mac zip and the desktop installers: `scripts/portable.py`, test: `server/tests/test_packaging.py`.
- Desktop app for Windows and Linux: `desktop/` (Tauri 2, Rust). Built and tested only in GitHub Actions (`.github/workflows/desktop.yml`); see [desktop/README.md](desktop/README.md).
- **Platforms.** Everything that differs between macOS, Windows and Linux (processes and process groups, stopping child processes, keep-awake, power and memory readings, the Trash/Recycle Bin, the single-instance lock, the default `STUDIO_HOME`) goes through `server/src/studio_server/platform_support.py`. Add `IS_WINDOWS` / `IS_LINUX` branches there; never change what the macOS branch does. Never import `mlx*` at module level outside the MLX workers: the server must start on Windows and Linux. Test other systems on a Mac with `platform_support.simulate_os(...)` and fake programs (`tests/fake_llama_server.py`, `tests/fake_sd.py`); the real engines run only in CI. Details: [CONTRIBUTING.md](CONTRIBUTING.md#platform-code).
- `setup.ps1` and `start.ps1` must stay ASCII-only and run on Windows PowerShell 5.1 (no `&&`, no `??`, no `-Parallel`).
- `scripts/pre-commit.sh` runs before every commit (ruff, pytest, tsc, ESLint, Vitest); install it with `scripts/install-hooks.sh`. It checks `server/`, `web/` and the Python files in `scripts/`; after a change in `mac-app/`, run the build yourself.
- Behavior is described in [SPEC.md](SPEC.md), design and accessibility rules in [DESIGN.md](DESIGN.md). When you change behavior, replace the old statement there; do not add a new one next to it.
- **Two languages.** The interface, server messages and the apps speak English and German. A new Studio takes the language of the computer or the browser (German: German, everything else: English) and says so; an existing installation keeps its language. The setup scripts write English. Every visible text goes through the dictionaries in both languages: web `web/src/i18n/en|de/` (`t()`, see `web/src/i18n/README.md`), server `i18n.register(...)` / `msg()` in `server/src/studio_server/i18n.py`, Mac app `mac-app/Sources/L10n.swift`, desktop app `desktop/src-tauri/src/l10n.rs`. Logs, comments and docs are English.
- **Paths.** Never join data folder names yourself: use `config.Settings` (`data_path()`, `media_path()`, `models_dir`, `engine_root`), which knows the English and the legacy layout.
- **Exit codes of the server:** 75 means "restart requested" (after an update or a restore); the Mac app and the desktop app start it again. In Offline and Enterprise, 76 means that a connection to the outside was found and 77 that the check failed three times in a row, 78 that the system refused the lock and nothing was started; the app then says so and does not start it again. Keep `start.sh` `exec`ing the server and `start.ps1` passing the code on.
- **No new runtime network access.** The complete list is in [SECURITY.md](SECURITY.md#network), all after a click. Anything new needs the same treatment (click only, netwatch allowlist, SECURITY.md) and must stay blocked in Offline and Enterprise.
- **Models and engines** that Studio offers are defined only in `server/src/studio_server/catalog.json` (shared by `setup.sh`, `setup.ps1` and the app); each entry needs a row in [docs/LICENSES.md](docs/LICENSES.md) (`tests/test_licenses_doc.py` checks it). Chat backends implement `llm.LLMBackend` (`MlxBackend`, `LlamaCppBackend`); image engines register in `image_engines.py` (`drawthings`, `sdcpp`), the workspace renders through `creative.py` (video, image comparison, styles) and `guided.py` (guided pictures and clips), on a Mac with Draw Things and `flux_session.py` (MLX editing), on Windows and Linux with `sdcpp_session.py`; embedding backends come from `knowledge.create_embed_backend` (`LlamaCppEmbedder` on every system; no GPL-licensed `mlx-embeddings`). A catalog entry Studio no longer uses gets `"retired": true` instead of being deleted, so an old copy on disk stays removable on the Models page.
- **Do not rename** internal identifiers: `studio_server`, `studio-server`, `STUDIO_*`, API routes (English aliases may be added, never removed), localStorage keys, JSON keys on disk.
- Accessibility is mandatory: text ≥ 4.5:1, controls and focus ≥ 3:1, everything usable by keyboard, nothing truncated in either language (see DESIGN.md, section "Accessibility").
- The tests against real engines (`tests/test_llamacpp_real.py`, `tests/test_embedding_llamacpp_real.py`, `tests/test_sdcpp_real.py`) run only in CI; locally they are skipped and the other tests use fake servers and a fake `sd-cli`. Do not download llama.cpp, stable-diffusion.cpp, GGUF or safetensors models to a development machine just to run them.
