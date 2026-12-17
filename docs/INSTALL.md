# Installation

This guide sets up Cloudfree Studio. The short version is one command:

```bash
git clone https://github.com/jkaem33/cloudfree-studio.git && cd cloudfree-studio && ./setup.sh && ./start.sh
```

The rest of this page explains what that command does, the options, and what to do on other hardware. You need a network connection only for setup and for model downloads you start in the app; afterwards Studio runs offline.

To let an AI coding agent (Claude Code, Codex, Cursor …) do all of this for you, give it the repository and point it at [AGENTS.md](../AGENTS.md).

## 1. Check the requirements

**Mac (supported, tested):**

- A Mac with **Apple silicon** (M1 or later) and **macOS 14** or later. Intel Macs are not supported.
- **Memory:** 32 GB for the full setup (chat with Qwen3.6 35B-A3B and images with Qwen Image 2.1; Studio never keeps both loaded at once). With 8–24 GB, setup and the app pick smaller chat models; the image model needs ~17 GB while rendering, so the app only recommends it when it fits.
- **Disk space:** ~60 GB free for the full setup on the drive that holds `STUDIO_HOME` (see step 4). A minimal setup needs a few GB.

**Linux (groundwork):** x64 or arm64 with an NVIDIA graphics card (CUDA), another card with Vulkan, or only the processor. Chat runs through llama.cpp with GGUF models. Images, dictation, knowledge and the helper model need a Mac for now. See [Other hardware](#other-hardware).

**Windows:** not supported natively yet. Use WSL2 and follow the Linux path (not tested).

## 2. Install the tools

| Tool | Used for | Version |
|---|---|---|
| Xcode Command Line Tools (Mac only) | git, compiler, `swiftc` for the Mac app | latest |
| [uv](https://docs.astral.sh/uv/) | Python 3.13 and the server dependencies | 0.13 or later |
| Node.js + npm | building the interface | 20 or later |

On a Mac:

```bash
xcode-select --install       # Xcode Command Line Tools
brew install uv node         # needs Homebrew: https://brew.sh
```

On Linux, install uv from its website and Node.js from your package manager or [nodejs.org](https://nodejs.org).

You don't need to install Python yourself: uv fetches the right version (`server/.python-version`). `setup.sh` checks every tool and prints the install command if one is missing; it never installs system tools by itself.

## 3. Get the repo

```bash
git clone https://github.com/jkaem33/cloudfree-studio.git
cd cloudfree-studio
```

## 4. Choose a storage location (optional)

Models, engines, chats and images live **outside** the repo in `STUDIO_HOME`, by default `~/Projekte/studio`. To use another place (an external SSD, for example), set the variable **before** setup and keep it for every start:

```bash
echo 'export STUDIO_HOME="$HOME/CloudfreeStudio"' >> ~/.zprofile
source ~/.zprofile
```

The Mac app does not read this variable from your shell. With a custom `STUDIO_HOME`, start Studio with `./start.sh`, or keep the default location.

**Folder layout.** A new install gets English folder names:

```
STUDIO_HOME/
  data/      chats, settings, logs, model state (data/models.json)
  media/     your images (media/images/), previews, trash
  models/    chat, helper, dictation and knowledge models; image models in models/drawthings/
  engine/    the Draw Things engine (engine/<version>/, engine/current) and llama.cpp (engine/llama.cpp/<build>/)
```

An install from before December 2026 has the German names `daten/`, `medien/`, `modelle/` and `engine/aktuell`. Studio and `setup.sh` detect that layout (if `daten/` or `modelle/` exists) and keep using it. Nothing is renamed or moved. `STUDIO_LAYOUT=en|legacy` forces one.

## 5. Set up

```bash
./setup.sh
```

The script

1. checks the system (OS, chip, memory, free space) and the tools,
2. installs the Python environment (`server/.venv`, via `uv sync --frozen`) and the npm packages, builds the interface and installs the git hook,
3. detects the hardware and picks the **recommended** models for it from the model catalog (`server/src/studio_server/catalog.json`),
4. asks you to accept licenses that need it (the Qwen Research License of Qwen Image 2.1),
5. downloads the engines and models and verifies every file by sha256.

On a Mac with 32 GB, "recommended" is the full setup (~49 GB):

| Model | Purpose | Source | Size |
|---|---|---|---|
| Qwen3.6-35B-A3B 4-bit (MLX) | chat | Hugging Face `mlx-community/Qwen3.6-35B-A3B-4bit` | 20.4 GB |
| Qwen Image 2.1, Turbo, text encoder and VAE (8-bit) | images (draft and final) | static.libnnc.org (the engine's model server) | 23.8 GB |
| draw-things-cli v26.1128.0 | image engine | GitHub releases of the Draw Things community | 0.3 GB |
| *Extra:* Qwen3.5-4B 4-bit (MLX) | prompt helper, chat titles, image descriptions | Hugging Face `mlx-community/Qwen3.5-4B-4bit` | 3.1 GB |
| *Extra:* Whisper large-v3-turbo q4 (MLX) | dictation | Hugging Face `mlx-community/whisper-large-v3-turbo-q4` | 0.5 GB |
| *Extra:* Qwen3-Embedding 0.6B 8-bit (MLX) | knowledge from your folders | Hugging Face `mlx-community/Qwen3-Embedding-0.6B-8bit` | 0.6 GB |
| *Extra:* Real-ESRGAN ×2, ×4 | upscaling | static.libnnc.org | 67 MB |

The catalog also lists GGUF chat models for llama.cpp (Qwen3.5 2B, 4B and 9B, Qwen3.6 35B-A3B) and the official llama.cpp builds for each platform and graphics card. On a smaller Mac or on Linux the recommendation picks from those. `./setup.sh --list` shows the catalog for this computer, with the fit and a `*` for the recommended entries (it needs the Python environment, so on a fresh clone run `./setup.sh --models none` first).

Hugging Face files are pinned to a fixed revision, GitHub files to a release; any change shows up as a checksum mismatch. No account is needed.

### Options

```bash
./setup.sh                        # recommended models for this computer
./setup.sh --models minimal       # only the smallest chat model that runs here
./setup.sh --models none          # runtime only; choose the models in the app
./setup.sh --models ID,ID         # exactly these catalog entries (see --list), plus the engines they need
./setup.sh --models all           # everything in the catalog that runs here
./setup.sh --no-extras            # without helper model, dictation, knowledge and upscaling
./setup.sh --accept-licenses      # count licenses that need consent as read and accepted
./setup.sh --list                 # show the catalog for this computer (* = recommended)
./setup.sh --verify               # download nothing, verify every installed file by sha256
```

Use `--accept-licenses` only after you have read the license yourself: [Qwen Research License](https://huggingface.co/Qwen/Qwen-Image-2.1/blob/main/LICENSE). Without it, setup asks on the terminal; in a non-interactive run it skips models whose license is not accepted and tells you.

You can run the script again at any time: finished work is skipped and interrupted downloads resume. A file with a wrong checksum is never installed.

## 6. Start

**From the terminal:**

```bash
./start.sh
```

Then open `http://localhost:8790` in your browser. Stop it with `Ctrl+C`.

**As a Mac app (optional):**

```bash
./mac-app/build.sh --install
```

**Cloudfree** is then in `/Applications`. Opening it starts the server and shows Studio in its own window; ⌘Q stops the server again. Details: [mac-app/README.md](../mac-app/README.md).

### First start

On first start Studio creates its data folders in `STUDIO_HOME`. The interface is in English; you can switch to German at the top of Settings (⌘,) under "Language / Sprache".

If no chat model is installed yet (for example after `./setup.sh --models none`), a **welcome screen** opens. It shows this computer's hardware and three sets: *Recommended*, *Without extras* and *Minimal*, each with its models, download size and how well they fit. If a set includes a model whose license needs your consent, you tick a checkbox first. "Download" starts the downloads and shows their progress; when they are done, "Start" opens the chat. "Choose models individually" opens the Models page instead, and "Later" closes the screen for this session.

### The Models page

Settings › Models (also in the command palette, ⌘K, and in the model pill's popover) lists every catalog entry for this computer, grouped as chat, image, extras and engines. For each one you see the size, the license, how well it fits this hardware and whether it is installed and checked. You can download (with pause, resume and cancel), check the files again, choose which chat model is active, and move a model to the Trash. Studio checks the free disk space before every download and verifies every file by sha256 before it uses it.

The model manager is the only part of Studio that uses the network, and only after you click Download. It connects only to the catalog's hosts (huggingface.co, github.com, static.libnnc.org and their download servers).

## 7. Check that everything works

- Bottom of the sidebar: **Draw Things Engine** with a green dot, and **"Only on this computer"** in green (in the security section of the engine popover).
- Chat: send a message. The first time, the chat model loads (~20 s for Qwen3.6 35B-A3B); afterwards it writes ~50 tokens/s on an M5.
- Images: create a draft (~45 s on a fanless MacBook Air M5).
- Dictation, notifications and knowledge folders are switched on in Settings (⌘,).
- `./setup.sh --verify` checks every installed file by sha256 and changes nothing.

## Other hardware

### Linux

```bash
./setup.sh                 # detects the GPU and picks the matching llama.cpp build and a GGUF model
./start.sh                 # then open http://localhost:8790 in a browser on the same machine
```

`setup.sh` runs on Linux as on the Mac. Hardware detection reads the memory, the graphics card and its memory (`nvidia-smi` if it is installed, otherwise the system's device files) and chooses the official llama.cpp build for it: CUDA 12.8 or 13.5 depending on the NVIDIA driver, Vulkan, or the CPU build. It then picks the largest GGUF chat model that fits. The build goes to `engine/llama.cpp/<build>/`, the model to `models/`.

On Linux only the chat works for now. Images (Draw Things engine), dictation (Whisper), knowledge (embeddings), the helper model and the Mac app need macOS on Apple silicon; these features are off there. The image engine sits behind an interface, so another image engine can be added later.

**Tested:** the llama.cpp backend runs against the real `llama-server` in GitHub Actions on Ubuntu (CPU build and a small test model). A full Linux install with a graphics card has not been tested by hand yet.

### Windows

There is no native Windows setup yet. The catalog already contains the official llama.cpp Windows builds (CPU, Vulkan, CUDA) and hardware detection understands Windows, but nothing on Windows has been tested. For now, use WSL2 with Ubuntu and follow the Linux path.

### Environment variables for the chat backend

| Variable | Effect |
|---|---|
| `STUDIO_LLM_BACKEND` | `mlx`, `llamacpp` or `auto` (default): which backend runs the chat model |
| `STUDIO_MODEL_DIR` | use this model folder or `.gguf` file instead of the one chosen in the app |
| `STUDIO_LLAMA_SERVER` | path to a `llama-server` binary (otherwise the newest build in `engine/llama.cpp/`) |
| `STUDIO_LLAMA_GPU_LAYERS` | layers on the graphics card (default all; `0` = processor only) |
| `STUDIO_LLAMA_ARGS` | extra `llama-server` flags |
| `STUDIO_LLM_MMPROJ` | `none` turns off image input for GGUF models with a vision projector |

A `llama-server` on your `PATH` is never used automatically.

## Updating

```bash
git pull
./setup.sh                     # installs dependencies and downloads only what changed
./start.sh                     # rebuilds the interface if needed
./mac-app/build.sh --install   # only if mac-app/ changed
```

Restart Studio after an update.

## Uninstalling

1. Quit Studio (⌘Q in the app, or `Ctrl+C`).
2. Move `/Applications/Cloudfree.app` to the Trash.
3. Move `STUDIO_HOME` (default `~/Projekte/studio`) to the Trash. **It contains your chats and images**, so back up what you want to keep first.
4. Delete the repo folder.

To remove only a model, use Move to Trash on the Models page.

## Troubleshooting

| Message | Fix |
|---|---|
| `uv missing` / `Node.js/npm missing` | `brew install uv node` (Linux: see step 2) |
| checksum mismatch | run `./setup.sh` again; the broken part is discarded and downloaded again. If it persists, do not work around it: report it as an issue |
| download stops | run it again (or Resume on the Models page); it continues where it stopped |
| "Not enough free space: … needed, … free" | free space on the drive of `STUDIO_HOME`, or choose a smaller set |
| "A server already answers on port 8790" | another Studio is still running: quit it there |
| image engine red in the sidebar | `./setup.sh --verify` shows what is missing |
| memory display "elevated", the Mac gets slow | close other large apps; unload the chat model from the model pill |
| "No chat model installed" | open Settings › Models and download one, or run `./setup.sh` |

More in the [manual](MANUAL.md#troubleshooting-image-engine).
