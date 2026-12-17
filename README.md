<p align="center">
  <img src="web/public/favicon.svg" width="96" height="96" alt="Cloudfree Studio logo: two overlapping windows with a blue overlap">
</p>

<h1 align="center">Cloudfree Studio</h1>

<p align="center">
  Private AI on your own computer: chat with a local language model and create images with Qwen Image –<br>
  offline, no account, no cloud.
</p>

<p align="center">
  <a href="docs/INSTALL.md">Install</a> ·
  <a href="docs/MANUAL.md">Manual</a> ·
  <a href="AGENTS.md">Install with an AI agent</a> ·
  <a href="SPEC.md">Architecture</a> ·
  <a href="CHANGELOG.md">Changelog</a>
</p>

---

## What it is

Cloudfree Studio is one workspace for two things that usually happen in the cloud:

- **Chat** with a local language model: thinking on/off, personas and answer styles, documents and images in the chat, dictation with Whisper, and answers from your own folders with sources. On a Mac with Apple silicon the chat runs on [MLX](https://github.com/ml-explore/mlx) (default: Qwen3.6 35B-A3B, 4-bit). GGUF models run on [llama.cpp](https://github.com/ggml-org/llama.cpp), which is also the path for Linux and, later, Windows.
- **Images** with Qwen Image 2.1 through the [Draw Things engine](https://github.com/drawthingsai/draw-things-community) (`draw-things-cli`): a fast draft in ~45 s, a final as a refinement, variants, upscaling, retouching, storyboards, projects, and a night shift that works through the queue while the Mac is plugged in.

Everything runs on the computer it is installed on. The server listens only on `127.0.0.1`/`::1`, and there is no telemetry. The network is used only by `setup.sh` and by downloads you start yourself in the app's model manager; Studio itself runs offline. Text and image models share the computer's memory: Studio keeps only one large model loaded at a time and unloads the chat model after 15 minutes of idle time.

The interface is English by default, with German as an option (Settings › Language). It is light and tested for accessibility (keyboard, screen readers, contrast per WCAG AA). An optional native Mac app adds a Dock icon and a menu bar status item.

## Quick start

One command after cloning. It checks the computer, installs the dependencies, picks the models that fit this hardware, downloads them and verifies every file by sha256:

```bash
git clone https://github.com/jkaem33/cloudfree-studio.git && cd cloudfree-studio && ./setup.sh && ./start.sh
```

Then open `http://localhost:8790`. On a Mac with 32 GB this downloads ~49 GB (chat, images and the extras). To see first what it would pick, run `./setup.sh --models none` (runtime only, no models) and then `./setup.sh --list`.

You need the Xcode Command Line Tools (Mac), [uv](https://docs.astral.sh/uv/) and Node.js 20 or later. `setup.sh` checks them and tells you the install command if one is missing (`xcode-select --install`, `brew install uv node`).

Prefer to choose models in the app? Run `./setup.sh --models none`: the first start then shows a setup screen with recommendations for your hardware, and you download from there. Everything later happens on the **Models** page (Settings › Models).

Optional Mac app in `/Applications`: `./mac-app/build.sh --install`.

**With an AI agent:** give it this repository and say "Set up Cloudfree Studio". [AGENTS.md](AGENTS.md) tells it every step, what to ask you (the download size, the Qwen Image license) and what it must not do.

All options, storage locations and troubleshooting: **[docs/INSTALL.md](docs/INSTALL.md)**.

## Hardware

| | Status | Chat | Images, dictation, knowledge |
|---|---|---|---|
| **Mac with Apple silicon**, macOS 14+, 32 GB | supported, tested on a real Mac (M5, 32 GB) | MLX (or llama.cpp with GGUF) | yes |
| Mac with Apple silicon, 8–24 GB | supported with smaller models (not tested on such a Mac) | the catalog picks a smaller model (Qwen3.5 2B to 9B) | dictation and knowledge yes; the image model needs ~17 GB while rendering, the app says whether it fits |
| **Linux** (x64 or arm64; NVIDIA, Vulkan or CPU) | groundwork: chat through llama.cpp | llama.cpp with GGUF models | not yet (they need MLX and the Draw Things engine) |
| **Windows** | groundwork only: use WSL2 and the Linux path | llama.cpp builds are in the catalog | not yet |
| Intel Mac | not supported | – | – |

Hardware detection (OS, chip, memory, graphics card and its memory) runs locally and decides which models the app recommends and how well each one fits ("Fits", "Tight fit", "Processor only", "Too large").

**What is tested where:** everything on the Mac is tested for real (all models, the image engine, the Mac app). The llama.cpp backend is tested locally against a fake `llama-server`, and for real in GitHub Actions on Linux: a CI job downloads the official llama.cpp build and a small GGUF model (both pinned by sha256) and runs the integration tests. Windows has not been tested.

## Layout

```
server/     Python server (FastAPI, uv): chat backends, image jobs, model manager, memory and battery logic
  src/studio_server/catalog.json   the model catalog: every downloadable file with URL, size and sha256
web/        interface (React, TypeScript, Vite), English and German – built into server/static
mac-app/    native Mac shell (AppKit + WKWebView) that starts and stops the server
scripts/    engine check (verify-engine.sh), git hook
setup.sh    one-step setup: dependencies, engines and models from the catalog, sha256-verified
start.sh    start from the terminal
```

Data lives outside the repo in `STUDIO_HOME` (default `~/Projekte/studio`). New installs use `data/` (chats, settings, logs), `media/` (images), `models/` and `engine/`. Installs from before December 2026 keep their German folder names (`daten/`, `medien/`, `modelle/`); Studio detects them and moves nothing.

## Documentation

- [docs/INSTALL.md](docs/INSTALL.md) – setup step by step, options, other hardware
- [docs/MANUAL.md](docs/MANUAL.md) – usage, operation, settings, troubleshooting
- [AGENTS.md](AGENTS.md) – one-step setup by an AI coding agent, rules for working on the code
- [SPEC.md](SPEC.md) – architecture and behavior in detail
- [DESIGN.md](DESIGN.md) – design system and accessibility rules
- [PRODUCT.md](PRODUCT.md) – product idea and decisions
- [mac-app/README.md](mac-app/README.md) – the Mac app
- [docs/LICENSES.md](docs/LICENSES.md) – licenses of the models and components
- [CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md) · [CHANGELOG.md](CHANGELOG.md)

## License

Cloudfree Studio is licensed under the [Apache License 2.0](LICENSE); see also [NOTICE](NOTICE). The names "Cloudfree" and "Cloudfree Studio" are not covered by the license. The models, llama.cpp and the Draw Things engine have their own licenses, see [docs/LICENSES.md](docs/LICENSES.md). Qwen Image 2.1 is released under the *Qwen Research License*: Studio and `setup.sh` ask you to read and accept it before downloading it.
