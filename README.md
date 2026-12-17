<p align="center">
  <img src="web/public/favicon.svg" width="96" height="96" alt="Cloudfree Studio logo: two overlapping windows with a blue overlap">
</p>

<h1 align="center">Cloudfree Studio</h1>

<p align="center">
  Private AI on your own computer: chat with a local language model and create images –<br>
  offline, no account, no cloud. On a Mac, on Windows and on Linux.
</p>

<p align="center">
  <a href="docs/INSTALL.md">Install</a> ·
  <a href="docs/HARDWARE.md">Hardware</a> ·
  <a href="docs/MANUAL.md">Manual</a> ·
  <a href="AGENTS.md">Install with an AI agent</a> ·
  <a href="SPEC.md">Architecture</a> ·
  <a href="CHANGELOG.md">Changelog</a>
</p>

---

## What it is

Cloudfree Studio is one workspace for two things that usually happen in the cloud:

- **Chat** with a local language model: thinking on/off, personas and answer styles, documents and images in the chat, dictation with Whisper (Mac), and answers from your own folders with sources. On a Mac with Apple silicon the chat runs on [MLX](https://github.com/ml-explore/mlx) (default: Qwen3.6 35B-A3B, 4-bit). On Windows and Linux, GGUF models run on [llama.cpp](https://github.com/ggml-org/llama.cpp) with the build that fits the graphics card (CUDA, Vulkan or CPU).
- **Images:** on a Mac with Qwen Image 2.1 through the [Draw Things engine](https://github.com/drawthingsai/draw-things-community) (`draw-things-cli`); on Windows and Linux through [stable-diffusion.cpp](https://github.com/leejet/stable-diffusion.cpp) with Z-Image Turbo, FLUX.2 klein 4B or Qwen Image 2.1. A fast draft, a final as a refinement, variants, upscaling, retouching, storyboards, projects, and a night shift that works through the queue while the computer is plugged in.

Everything runs on the computer it is installed on. The server listens only on `127.0.0.1`/`::1`, and there is no telemetry. The network is used only by `setup.sh` / `setup.ps1` and by downloads you start yourself in the app's model manager; Studio itself runs offline. Text and image models share the computer's memory: Studio keeps only one large model loaded at a time and unloads the chat model after 15 minutes of idle time.

The interface is English by default, with German as an option (Settings › Language). It is light and tested for accessibility (keyboard, screen readers, contrast per WCAG AA). An optional native Mac app adds a Dock icon and a menu bar status item; on Windows and Linux an optional desktop app does the same with a window and a tray icon.

## Quick start

**One line** (installs uv if missing, gets the latest release into the data folder and installs the runtime; you then pick the models in the app):

```bash
curl -LsSf https://raw.githubusercontent.com/jkaem33/cloudfree-studio/main/install.sh | sh
```

```powershell
irm https://raw.githubusercontent.com/jkaem33/cloudfree-studio/main/install.ps1 | iex
```

The first is for Mac and Linux, the second for Windows PowerShell. Read a script before you pipe it into a shell: [install.sh](install.sh), [install.ps1](install.ps1). Node.js 20 or later must be installed first (and on a Mac the Xcode Command Line Tools).

**Or step by step**, after cloning:

One command after cloning. It checks the computer, installs the dependencies, picks the engines and models that fit this hardware, downloads them and verifies every file by sha256.

Mac and Linux:

```bash
git clone https://github.com/jkaem33/cloudfree-studio.git && cd cloudfree-studio && ./setup.sh && ./start.sh
```

Windows (PowerShell, no admin rights):

```powershell
git clone https://github.com/jkaem33/cloudfree-studio.git; cd cloudfree-studio
powershell -ExecutionPolicy Bypass -File .\setup.ps1
powershell -ExecutionPolicy Bypass -File .\start.ps1
```

Then open `http://localhost:8790`. On a Mac with 32 GB this downloads ~49 GB (chat, images and the extras); on a PC with a graphics card typically 12–16 GB. To see first what it would pick, install only the runtime (`./setup.sh --models none` / `.\setup.ps1 -Models none`) and then list the catalog (`--list` / `-List`).

You need [uv](https://docs.astral.sh/uv/), Node.js 20 or later and, on a Mac, the Xcode Command Line Tools. Setup checks them and tells you the install command if one is missing (Mac: `xcode-select --install`, `brew install uv node`; Windows: `winget install --id=astral-sh.uv -e`, `winget install --id=OpenJS.NodeJS.LTS -e`).

Prefer to choose models in the app? Install only the runtime: the first start then shows a setup screen with recommendations for your hardware, and you download from there. Everything later happens on the **Models** page (Settings › Models).

Optional apps: on a Mac `./mac-app/build.sh --install` puts **Cloudfree** in `/Applications`; for Windows and Linux the desktop app's installers (`.exe`, `.msi`, `.AppImage`, `.deb`) are attached to each [GitHub release](https://github.com/jkaem33/cloudfree-studio/releases) from 2.0 on. They are not code-signed yet, see [INSTALL.md](docs/INSTALL.md#desktop-app-windows-and-linux).

**With an AI agent:** give it this repository and say "Set up Cloudfree Studio". [AGENTS.md](AGENTS.md) tells it every step on macOS, Windows and Linux, what to ask you (the download size, the Qwen Image license) and what it must not do.

All options, storage locations and troubleshooting: **[docs/INSTALL.md](docs/INSTALL.md)**.

## Hardware

| | Status | Chat | Images | Knowledge | Dictation, helper model | App |
|---|---|---|---|---|---|---|
| **Mac with Apple silicon**, macOS 14+, 32 GB | supported, tested on a real Mac (M5, 32 GB) | MLX (or llama.cpp with GGUF) | Draw Things engine, Qwen Image 2.1 | yes (MLX) | yes | Mac app |
| Mac with Apple silicon, 8–24 GB | supported with smaller models (not tested on such a Mac) | the catalog picks a smaller model (Qwen3.5 2B to 9B) | the image model needs ~17 GB while rendering; the app says whether it fits | yes | yes | Mac app |
| **Windows 10/11 x64** (NVIDIA, AMD, Intel or no graphics card) | new in 2.0, **not yet tested on real PC hardware** | llama.cpp (CUDA, Vulkan or CPU) | stable-diffusion.cpp (CUDA, Vulkan or CPU), Z-Image Turbo by default | yes (llama.cpp) | not yet (need a Mac) | desktop app (.exe/.msi) |
| **Linux x64** (NVIDIA, AMD, Intel or no graphics card) | new in 2.0, **not yet tested on real PC hardware** | llama.cpp (CUDA, Vulkan or CPU) | stable-diffusion.cpp (Vulkan or CPU), needs Ubuntu 24.04 / Debian 13 / Fedora 40 or newer | yes (llama.cpp) | not yet | desktop app (.AppImage/.deb) |
| Windows or Linux on arm64 | chat and knowledge only, untested | llama.cpp (CPU) | no build for arm64 | yes | not yet | browser |
| Intel Mac, 32-bit Windows | not supported | – | – | – | – | – |

Hardware detection (OS, chip, memory, graphics card and its memory, driver) runs locally and decides which engine builds and models setup and the app recommend and how well each one fits ("Fits", "Tight fit", "Processor only", "Too large"). Details, memory tables and the build per graphics card: **[docs/HARDWARE.md](docs/HARDWARE.md)**.

**What is tested where:** everything on the Mac is tested for real (all models, the image engine, the Mac app). The Windows and Linux path is tested locally with fakes (a fake `llama-server`, a fake `sd-cli`, a simulated Windows API) and in GitHub Actions against the real engines: the official llama.cpp and stable-diffusion.cpp builds and small test models (all pinned by sha256) run on Linux and Windows runners, the server starts and stops on Windows, and the desktop installers are built there. Those runners have no graphics card, so only the CPU builds run in CI. No real PC with a graphics card has run Studio yet; reports are welcome.

## Layout

```
server/     Python server (FastAPI, uv): chat backends, image jobs, model manager, memory and battery logic
  src/studio_server/catalog.json   the model catalog: every downloadable file with URL, size and sha256
web/        interface (React, TypeScript, Vite), English and German – built into server/static
mac-app/    native Mac shell (AppKit + WKWebView) that starts and stops the server
desktop/    desktop app for Windows and Linux (Tauri 2), built only in GitHub Actions
scripts/    engine check (verify-engine.sh), git hook
setup.sh    one-step setup for macOS and Linux: dependencies, engines and models from the catalog, sha256-verified
setup.ps1   the same for Windows (PowerShell 5.1 or later)
start.sh    start from the terminal (macOS, Linux); start.ps1 on Windows
```

Data lives outside the repo in `STUDIO_HOME` (default: `~/Projekte/studio` on a Mac, `%LOCALAPPDATA%\CloudfreeStudio` on Windows, `~/.local/share/cloudfree-studio` on Linux unless a 1.0 install is in `~/Projekte/studio`). New installs use `data/` (chats, settings, logs), `media/` (images), `models/` and `engine/`. Installs from before December 2026 keep their German folder names (`daten/`, `medien/`, `modelle/`); Studio detects them and moves nothing.

## Documentation

- [docs/INSTALL.md](docs/INSTALL.md) – setup step by step on macOS, Windows and Linux, options, desktop app
- [docs/HARDWARE.md](docs/HARDWARE.md) – what runs on which hardware, memory tables, engine builds per graphics card, what is tested
- [docs/MANUAL.md](docs/MANUAL.md) – usage, operation, settings, troubleshooting
- [AGENTS.md](AGENTS.md) – one-step setup by an AI coding agent, rules for working on the code
- [SPEC.md](SPEC.md) – architecture and behavior in detail
- [DESIGN.md](DESIGN.md) – design system and accessibility rules
- [PRODUCT.md](PRODUCT.md) – product idea and decisions
- [mac-app/README.md](mac-app/README.md) – the Mac app
- [desktop/README.md](desktop/README.md) – the desktop app for Windows and Linux
- [docs/LICENSES.md](docs/LICENSES.md) – licenses of the models and components
- [docs/RELEASING.md](docs/RELEASING.md) – how a release is checked, built and published
- [CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md) · [CHANGELOG.md](CHANGELOG.md)

## License

Cloudfree Studio is licensed under the [Apache License 2.0](LICENSE); see also [NOTICE](NOTICE). The names "Cloudfree" and "Cloudfree Studio" are not covered by the license. The models, llama.cpp, stable-diffusion.cpp and the Draw Things engine have their own licenses, see [docs/LICENSES.md](docs/LICENSES.md). Qwen Image 2.1 is released under the *Qwen Research License*: Studio and setup ask you to read and accept it before downloading it.
