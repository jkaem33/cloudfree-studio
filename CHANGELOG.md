# Changelog

Format based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions follow [SemVer](https://semver.org/).

## [Unreleased]

## [2.2.0] – 2026-12-18

Knowledge search without GPL: on the Mac it runs on llama.cpp like on Windows and Linux, and mlx-embeddings (GPL-3.0) is gone.

### Changed
- **Knowledge on the Mac now runs on llama.cpp**, like on Windows and Linux: Qwen3-Embedding 0.6B (GGUF Q8_0) in its own `llama-server --embedding` with the Metal build (`llama.cpp-macos-arm64`). Chat, dictation and the helper model stay on MLX. On a Mac `recommended` now contains `qwen3-embedding-0.6b-gguf` and `llama.cpp-macos-arm64` instead of `qwen3-embedding-0.6b-mlx` (still ~49 GB on 32 GB). After the update, install both on the Models page (or `./setup.sh --models qwen3-embedding-0.6b-gguf`); until then knowledge reports the model as missing.
- **One-time re-index:** the existing knowledge index on a Mac was built with the MLX model. Studio notices the other model name and embeds every shared file once more by itself during idle time; until a file is done, the search does not find it. Nothing needs to be deleted.
- `STUDIO_EMBED_BACKEND` accepts `auto` and `llamacpp`; the old value `mlx` counts as `auto` and logs a warning.
- The local API names the embedding model `Qwen3 Embedding 0.6B (GGUF)` on the Mac too.
- The model catalog can mark an entry `retired`: never recommended or downloaded again, listed on the Models page only while it is on disk ("No longer used"), with "Move to Trash" as the only action. `setup.sh --list` marks it with `-`.

### Removed
- **The `mlx-embeddings` dependency (GPL-3.0)** and the MLX embedding worker (`embedding_worker.py`). No Python package in the server environment is GPL-licensed now; the remaining MLX packages (mlx, mlx-lm, mlx-vlm, mlx-audio, mlx-whisper) are MIT.
- The MLX embedding model `qwen3-embedding-0.6b-mlx` (`models/Qwen3-Embedding-0.6B-8bit`, 0.6 GB) is retired: Studio no longer uses or offers it. An existing copy shows up on the Models page as "No longer used" and can be moved to the Trash there.

## [2.1.0] – 2026-12-18

Update check on click, recovery screen, chat meter, chat as one HTML file, a local OpenAI-compatible API, and repository polish. The Mac keeps working as before.

### Added
- **Update check only on click** (Settings › About & updates): one request to the GitHub releases API (`api.github.com/repos/jkaem33/cloudfree-studio/releases/latest`), never at start, on a timer or on focus. Shows the installed and the latest version with the release notes; a failed check shows the error, never "up to date". Git installs sitting exactly on a release tag with a clean tree can update in the app (two confirmations: install, then restart); other installs get the release page. The Mac and desktop apps are not updated in place (release page, `SHA256SUMS.txt`).
- **`./setup.sh --update` / `.\setup.ps1 -Update`** (`--tag vX.Y.Z`, `--yes`): updates a git install on a release tag to the latest (or a given) release: `git fetch --tags`, checkout, `uv sync --frozen`, `npm ci` and the interface build; never touches data or models. Marker lines and fixed exit codes for the app.
- **Restart after an update:** the server exits with code 75 after `POST /api/update/restart`; the Mac app and the desktop app start it again.
- **Recovery screen** in the Mac app and the desktop app when the server does not start: last log lines, Try Again, Open Log Folder, Run Diagnostics (the server's diagnosis if it answers, else local checks), Copy Details. English and German.
- **Chat meter** in the chat header: context fill ("12k of 64k") with a bar, tokens per second, time of the last answer, time to first token and total time; warns near and at the limit with icon and words. Accessible (`role="meter"`, keyboard popover). The server sends `context` and `meter` with the chat and the `done` event (MLX and llama.cpp).
- **Chat as one offline HTML file:** "Download as HTML" in the chat menu and `GET /api/chats/{id}/export.html`: inline style (light and dark), images as data URIs, Markdown, code and math (MathML for a TeX subset) rendered as static HTML, no scripts and no remote resources.
- **Local OpenAI-compatible API** (Settings › Local API, off by default): `/v1/models`, `/v1/chat/completions` (streaming and not) and `/v1/embeddings` when an embedding model is installed, with a Bearer token (show, copy, regenerate). Uses the active chat model through the normal queue; loopback only, browser requests are refused, rate and size limits. See [docs/LOCAL-API.md](docs/LOCAL-API.md).
- **Repository:** README with logo for light and dark, badges, demo animation and screenshots; German README (`README.de.md`); `CODE_OF_CONDUCT.md` (Contributor Covenant 2.1), `SUPPORT.md`, `THIRD_PARTY_NOTICES.md`, [docs/CI.md](docs/CI.md).
- **CI:** Dependabot for uv, npm, Cargo and GitHub Actions (weekly, grouped); an npm audit gate in the web job (moderate and above fail unless accepted with a reason and an expiry date); a smoke test of `setup.sh --update` in the install.sh (Linux) job.

### Changed
- From the start of an update until the restart Studio starts no new work: changing `/api` requests get 409 `update.locked`, `/v1` answers 503 `update_pending`, image jobs and the night shift wait. The setup child runs in its own process group.
- The log filter hides local API tokens and Bearer values.
- `install.sh` / `install.ps1` check the release tag GitHub returns and point to `setup --update`.
- Every GitHub Action is pinned to a full commit SHA.
- docs/LICENSES.md: mlx-embeddings is GPL-3.0 (was listed as MIT).
- The version is 2.1.0.

## [2.0.0] – 2026-12-18

"Compatibility for all devices": Cloudfree Studio runs on Windows 10/11 and Linux PCs (x64 with NVIDIA, AMD or Intel graphics, or only the processor) with chat, images, upscaling and knowledge. The Mac keeps working exactly as before. The PC path is tested with fakes and in GitHub Actions (without a graphics card), not yet on real PC hardware.

### Added
- **One-line install:** `install.sh` (`curl … | sh`, Mac and Linux) and `install.ps1` (`irm … | iex`, Windows) install uv if missing, get the latest release into `STUDIO_HOME/website` and install the runtime; the app's welcome screen then recommends the models. Running it again updates a git install.
- **Gated releases:** a version tag runs every check and builds every file (Mac zip, Windows and Linux installers, `SHA256SUMS.txt`) on exactly that commit; the release is published only if all of it succeeded ([docs/RELEASING.md](docs/RELEASING.md)).
- **Windows support:** `setup.ps1` and `start.ps1` (Windows PowerShell 5.1 or later, no admin rights) with the same options as `setup.sh` (`-Models recommended|minimal|none|all|<ids>`, `-NoExtras`, `-AcceptLicenses`, `-List`, `-Verify`, `-Help`; the `setup.sh` spelling works too). They check Windows, memory, graphics card and tools (and print the `winget` commands for missing ones instead of installing them), install the runtime and download through the same catalog code as `setup.sh` and the app.
- **Images on Windows and Linux** through [stable-diffusion.cpp](https://github.com/leejet/stable-diffusion.cpp) (official release builds, `sd-cli`, MIT), behind the existing image-engine interface: drafts, finals as a refinement, variants, edit and retouch where the model can do it, references, upscaling with Real-ESRGAN ×4 (×2 by scaling down). One process per job, offline (network options are refused), prompts in private files, results checked like on the Mac. Models in the catalog: Z-Image Turbo (Apache-2.0, the PC default), FLUX.2 klein 4B (Apache-2.0, can edit) and Qwen Image 2.1 in 4-bit and 8-bit (Qwen Research License, needs consent). The Models page can choose the active image model.
- **Knowledge on Windows and Linux:** embeddings through llama.cpp (`llama-server --embedding`) with Qwen3-Embedding 0.6B GGUF; an index built with another backend is embedded again automatically.
- **Engine builds per graphics card:** setup and the app pick the official llama.cpp and stable-diffusion.cpp build for the GPU (CUDA with a recent NVIDIA driver, Vulkan for AMD, Intel and older NVIDIA drivers, CPU otherwise); the CUDA runtime comes along on Windows. See [docs/HARDWARE.md](docs/HARDWARE.md).
- **Desktop app for Windows and Linux** (`desktop/`, Tauri 2): starts the server, shows Studio in its own window, tray with status, "Unload Chat Model", "Open in Browser" and "Show Logs", stops the server cleanly on quit, follows the Studio language. Built only in GitHub Actions; installers (`.exe`, `.msi`, `.AppImage`, `.deb`) and `SHA256SUMS.txt` are attached to the GitHub release. Not code-signed yet.
- **`/api/status` → `features`:** what runs on this computer (chat, images, upscaling, knowledge, dictation, helper, image descriptions) and, if not, why (`platform`, `engine_missing`, `model_missing`, …); the interface explains missing features instead of hiding them.
- **`POST /api/app/shutdown`** for the desktop app, protected by a token only the app knows (`STUDIO_SHUTDOWN_TOKEN`); without a token the route does not exist.
- **Platform layer** (`platform_support.py`): process groups and stopping on Windows (Job objects, `taskkill`), keep-awake (Windows, `systemd-inhibit`), power and memory readings, Trash on Linux and the Recycle Bin on Windows (only where it cannot delete for good), single-instance lock, exclusive listen sockets on Windows.
- **New environment variables:** `STUDIO_IMAGE_ENGINE`, `STUDIO_SDCPP_BIN`, `STUDIO_SDCPP_ARGS`, `STUDIO_EMBED_BACKEND`, `STUDIO_EMBED_GPU_LAYERS`.
- **Docs:** [docs/HARDWARE.md](docs/HARDWARE.md) (what runs where, memory tables, builds per graphics card, what is tested), install guide per system, [AGENTS.md](AGENTS.md) for an AI agent install on macOS, Windows and Linux.
- **CI:** the server on Linux and Windows, the real llama.cpp and stable-diffusion.cpp builds with small pinned models, knowledge embeddings against a real `llama-server`, and the desktop installers.

### Changed
- **Default data folder per system:** Windows `%LOCALAPPDATA%\CloudfreeStudio`; Linux `~/.local/share/cloudfree-studio` (or `$XDG_DATA_HOME/cloudfree-studio`) for new installs, while an existing 1.0 install in `~/Projekte/studio` keeps being used. macOS is unchanged (`~/Projekte/studio`).
- Setup on Windows and Linux writes `STUDIO_HOME/desktop.json`, so the desktop app finds the repo.
- MLX packages are installed only on Macs with Apple silicon; numpy is a direct dependency of the server.
- The Linux llama.cpp builds get the CUDA runtime folders on their library path when they are next to the build.
- The server version is 2.0.0.
- Engine builds of one release (CPU, Vulkan, CUDA) share a folder; a `.variant` file in it names the installed one, so installing another build (for example CUDA after a driver update) really replaces it. The old build goes to the Trash.
- On Windows, a model moved into a `.trash` folder (too big for the Recycle Bin) is named on the Models page: delete that folder to free the space. Studio never deletes it.

### Not in 2.0
- Dictation (Whisper) and the helper model (prompt helper, image descriptions while idle) still need a Mac with Apple silicon; the interface says so on other computers.
- No stable-diffusion.cpp build for arm64 PCs: Windows and Linux on arm64 get chat and knowledge only.
- The Linux stable-diffusion.cpp builds need glibc 2.38 or newer (Ubuntu 24.04, Debian 13, Fedora 40); the Linux llama.cpp CUDA builds need the CUDA runtime from the system.

## [1.0.0] – 2026-12-17

First release, for Macs with Apple silicon. Cloudfree Studio is now licensed under the Apache License 2.0.

### Added
- **Two languages:** the interface, server messages and the Mac app are English by default; German can be chosen in Settings › Language / Sprache and applies at once. Texts Studio writes for you (chat titles, image descriptions, storyboard plans, night-shift ratings, export file names) follow the language; your own chats and prompts are never translated.
- **Model manager:** a Models page (Settings › Models, ⌘K, model pill) with the catalog, size, license, hardware fit and checked state; downloads with progress, pause, resume, cancel and sha256 verification, a disk-space check, "Use for chat" and "Move to Trash". Licenses with conditions (Qwen Research License) are shown and accepted before the download.
- **First-run welcome screen:** recommends a set of models for this computer (Recommended, Without extras, Minimal) and downloads it in one go.
- **llama.cpp chat backend:** GGUF models run through the official `llama-server` (local child process, offline). MLX stays the backend on Apple silicon. Groundwork for Linux and Windows; on Linux the chat works through `setup.sh`, images, dictation and knowledge still need a Mac.
- **Hardware detection:** chip, memory and graphics card decide which models are recommended and how well each fits (`/api/hardware`).
- **One model catalog** (`server/src/studio_server/catalog.json`) shared by `setup.sh` and the app, with GGUF models (Qwen3.5 2B/4B/9B, Qwen3.6 35B-A3B) and llama.cpp builds per platform and graphics card.
- **One-step setup:** `./setup.sh` installs the runtime and the recommended models for the detected hardware; new options `--models recommended|minimal|none|all|<ids>`, `--accept-licenses`, `--list`. [AGENTS.md](AGENTS.md) lets an AI agent do the whole install after one round of questions.
- **CI:** an integration test of the llama.cpp backend against the real `llama-server` with a small GGUF model on Linux.
- **Mac app "Cloudfree"** (`mac-app/`): its own window, starts and stops the server, menu bar status with "Unload Chat Model", macOS notifications, downloads, file pickers and microphone access for dictation.
- **Name and brand:** Cloudfree Studio with the "Two windows" logo (one window for chat, one for images, their blue overlap is the studio); colors graphite, white and signal blue.
- **Accessibility:** menus show full names and stay inside the window, focus stays usable in menus and dialogs, toasts with "undo" are visible and announced; axe-core reports no violations.
- **Knowledge:** a helper model writes prompts in parallel to rendering, images in chat, dictation with Whisper, image descriptions while idle, answers from your own folders with sources, image critique.
- **Bigger features:** order images straight from the chat, storyboards, fixed character seeds, projects, night shift.
- **Usability:** command palette ⌘K, keyboard shortcuts, viewer zoom, multi-select, remaining time with a thermal model, honest memory display, reorderable and pausable queue, settings page.
- **Images:** final as a refinement of the draft (~70 s instead of ~4 min), variants ×4, formats, upscaling with Real-ESRGAN, PNG metadata, favorites, search, trash with undo, photos and characters, edit and retouch, style blocks, prompt history.
- **Chat:** base instruction, response style, personas, notes, AI titles, prompt cache (first token up to 45× faster), search, pinning, code and math, documents.
- **Operation:** only on this Mac (localhost), integrity checks for engine and models, keep-awake during jobs, battery, memory and disk logic, "render later", engine update with verification, export, diagnostics, resuming interrupted answers.
- **Setup:** `setup.sh` downloads the engine and models with pinned revisions and sha256 verification; guides for people ([docs/INSTALL.md](docs/INSTALL.md)) and AI agents ([AGENTS.md](AGENTS.md)).

### Changed
- **English folder layout for new installs:** `data/`, `media/`, `models/`, `engine/current`. Existing installs keep `daten/`, `medien/`, `modelle/`, `engine/aktuell`; Studio detects the layout and moves nothing.
- **Existing installs start in English** after this update (the setting has no language yet). Switch back under Settings › Language / Sprache; an unchanged default base instruction and the built-in personas follow the language, edited ones stay as they are.
- **Network:** Studio stays offline except for downloads you start in the model manager or with `setup.sh`; the network self-test does not count those as findings.
- **English file names in the repo:** server modules, tests, web components and scripts were renamed (for example `wissen.py` → `knowledge.py`, `Einstellungen.tsx` → `Settings.tsx`, `scripts/engine-pruefen.sh` → `scripts/verify-engine.sh` with English flags such as `--release`). The old script name and the German flags still work. Restart Studio after updating, because the worker module paths changed.
- **Docs and code comments** are English throughout.
- Qwen unloads automatically after 15 minutes of idle time and can be unloaded by hand.
- Image engine: only the Draw Things engine remains (mflux removed after a comparison: 1.7× faster drafts, 2× faster finals).

### Fixed
- Ctrl+C stops the server without a traceback.
- The model pill no longer stays stuck at its old width in background windows.
- `./start.sh` reads the folder layout from the server (`config --shell`): new installs and Linux no longer show "model file missing" notes for `modelle/drawthings`, and the image engine is checked only on a Mac where it is installed. It now syncs with `uv sync --frozen`.
- `./setup.sh --verify` without `--models` checks only what is installed, so it passes after `--models minimal`/`none` or a declined license.

## Beginning (16 Dec 2026)

- Local chat with Qwen3.6 35B-A3B (MLX) and image generation with Qwen Image 2.1 via `draw-things-cli`.

[Unreleased]: https://github.com/jkaem33/cloudfree-studio/compare/v2.2.0...HEAD
[2.2.0]: https://github.com/jkaem33/cloudfree-studio/releases/tag/v2.2.0
[2.1.0]: https://github.com/jkaem33/cloudfree-studio/releases/tag/v2.1.0
[2.0.0]: https://github.com/jkaem33/cloudfree-studio/releases/tag/v2.0.0
[1.0.0]: https://github.com/jkaem33/cloudfree-studio/releases/tag/v1.0.0
