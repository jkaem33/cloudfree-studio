# Changelog

Format based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions will follow [SemVer](https://semver.org/) once there are releases.

## [Unreleased]

### Added
- **Mac app "Cloudfree"** (`mac-app/`): its own window, starts and stops the server, menu bar status with "unload Qwen", macOS notifications, downloads, file pickers and microphone access for dictation.
- **Name and brand:** Cloudfree Studio with the "C with pixel" logo; colors graphite, white and signal blue.
- **Accessibility:** menus show full names and stay inside the window, focus stays usable in menus and dialogs, toasts with "undo" are visible and announced; axe-core reports no violations.
- **Knowledge:** a helper model writes prompts in parallel to rendering, images in chat, dictation with Whisper, image descriptions while idle, answers from your own folders with sources, image critique.
- **Bigger features:** order images straight from the chat, storyboards, fixed character seeds, projects, night shift.
- **Usability:** command palette ⌘K, keyboard shortcuts, viewer zoom, multi-select, remaining time with a thermal model, honest memory display, reorderable and pausable queue, settings page.
- **Images:** final as a refinement of the draft (~70 s instead of ~4 min), variants ×4, formats, upscaling with Real-ESRGAN, PNG metadata, favorites, search, trash with undo, photos and characters, edit and retouch, style blocks, prompt history.
- **Chat:** base instruction, response style, personas, notes, AI titles, prompt cache (first token up to 45× faster), search, pinning, code and math, documents.
- **Operation:** only on this Mac (localhost), integrity checks for engine and models, keep-awake during jobs, battery, memory and disk logic, "render later", engine update with verification, export, diagnostics, resuming interrupted answers.
- **Setup:** `setup.sh` downloads the engine and models with pinned revisions and sha256 verification; guides for people ([docs/INSTALL.md](docs/INSTALL.md)) and AI agents ([AGENTS.md](AGENTS.md)).

### Changed
- Qwen unloads automatically after 15 minutes of idle time and can be unloaded by hand.
- Image engine: only the Draw Things engine remains (mflux removed after a comparison: 1.7× faster drafts, 2× faster finals).

### Fixed
- Ctrl+C stops the server without a traceback.
- The model pill no longer stays stuck at its old width in background windows.

## Beginning (16 Dec 2026)

- Local chat with Qwen3.6 35B-A3B (MLX) and image generation with Qwen Image 2.1 via `draw-things-cli`.
