# Changelog

Format based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions follow [SemVer](https://semver.org/).

## [Unreleased]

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

[Unreleased]: https://github.com/jkaem33/cloudfree-studio/compare/v1.0.0...HEAD
[1.0.0]: https://github.com/jkaem33/cloudfree-studio/releases/tag/v1.0.0
