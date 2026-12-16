<p align="center">
  <img src="web/public/favicon.svg" width="96" height="96" alt="Cloudfree Studio logo: a C holding a blue pixel">
</p>

<h1 align="center">Cloudfree Studio</h1>

<p align="center">
  Private AI on your own Mac: chat with a local language model and create images with Qwen Image –<br>
  fully offline, no account, no cloud.
</p>

<p align="center">
  <a href="docs/INSTALL.md">Install</a> ·
  <a href="docs/MANUAL.md">Manual</a> ·
  <a href="SPEC.md">Architecture</a> ·
  <a href="CHANGELOG.md">Changelog</a>
</p>

---

## What it is

Cloudfree Studio is one workspace for two things that usually happen in the cloud:

- **Chat** with Qwen3.6 (35B-A3B, 4-bit, via [MLX](https://github.com/ml-explore/mlx)): thinking on/off, personas and response styles, documents and images in the chat, dictation with Whisper, and answers from your own folders with sources.
- **Images** with Qwen Image 2.1 via the [Draw Things engine](https://github.com/drawthingsai/draw-things-community) (`draw-things-cli`): a fast draft in ~45 s, a final as a refinement, variants, upscaling, retouching, storyboards, projects, and a night shift that works through the queue while the Mac is plugged in.

Everything runs on the Mac it is installed on. The server listens only on `127.0.0.1`/`::1`, models load without a network, and there is no telemetry. The text and image models share the Mac's memory: Cloudfree Studio keeps only one loaded at a time and unloads the text model after 15 minutes of idle time.

The interface is light and tested for accessibility (keyboard, screen readers, contrast per WCAG AA). It is currently in German; English as the default with German as an option is in progress. An optional native Mac app adds a Dock icon and a menu bar status item.

## Requirements

| | Minimum | Recommended |
|---|---|---|
| Mac | Apple silicon (M1 or later) | M3 or later |
| macOS | 14 Sonoma | latest |
| Memory | 32 GB | 32 GB or more |
| Free disk space | 60 GB | 80 GB |
| Tools | Xcode Command Line Tools, [uv](https://docs.astral.sh/uv/), Node.js 20+ | Homebrew |

Intel Macs, Windows and Linux are not supported: MLX and the Draw Things engine run on Apple silicon only.

## Quick start

```bash
xcode-select --install            # if not installed yet
brew install uv node              # or install uv and Node another way
git clone https://github.com/jkaem33/cloudfree-studio.git
cd cloudfree-studio
./setup.sh                        # dependencies, image engine and models (~55 GB), checksum-verified
./start.sh                        # → http://localhost:8790
```

Optionally build the Mac app and put it in `/Applications`:

```bash
./mac-app/build.sh --install
```

All steps, storage locations, options and troubleshooting: **[docs/INSTALL.md](docs/INSTALL.md)**.
To let an AI coding agent do the setup for you, point it at **[AGENTS.md](AGENTS.md)**.

## Layout

```
server/     Python server (FastAPI, uv): chat, image jobs, engine control, memory and battery logic
web/        interface (React, TypeScript, Vite) – built into server/static
mac-app/    native shell (AppKit + WKWebView) that starts and stops the server
scripts/    engine check, git hook
setup.sh    setup including model downloads with sha256 verification
start.sh    start from the terminal
```

Data lives outside the repo in `STUDIO_HOME` (default `~/Projekte/studio`): `modelle/` (models), `engine/`, `daten/` (chats, settings, logs) and `medien/` (images). The German folder names are kept so existing installations keep their data.

## Documentation

- [docs/INSTALL.md](docs/INSTALL.md) – setup step by step
- [docs/MANUAL.md](docs/MANUAL.md) – usage, operation, settings, troubleshooting
- [SPEC.md](SPEC.md) – architecture and behavior in detail
- [DESIGN.md](DESIGN.md) – design system and accessibility rules
- [PRODUCT.md](PRODUCT.md) – product idea and decisions
- [mac-app/README.md](mac-app/README.md) – the Mac app
- [docs/LICENSES.md](docs/LICENSES.md) – licenses of the models and components
- [CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md) · [CHANGELOG.md](CHANGELOG.md)

## License

Not decided yet; until then all rights are reserved. The models and the Draw Things engine have their own licenses, see [docs/LICENSES.md](docs/LICENSES.md). Note that Qwen Image 2.1 is released under the *Qwen Research License*.
