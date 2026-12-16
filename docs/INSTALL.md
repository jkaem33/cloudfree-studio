# Installation

This guide sets up Cloudfree Studio on a Mac with Apple silicon. You need a network connection only for this; afterwards everything runs offline. Plan for 30–90 minutes depending on your connection (~55 GB download).

## 1. Check the requirements

- A Mac with **Apple silicon** (M1 or later) and **macOS 14** or later
- **32 GB of memory.** The text model takes ~20 GB, the image model ~15 GB while rendering; Cloudfree Studio never keeps both loaded at once. With 16 GB, Studio starts, but the models do not fit.
- **~60 GB free** on the drive that holds `STUDIO_HOME` (see below)

## 2. Install the tools

```bash
xcode-select --install       # Xcode Command Line Tools (compiler, git, swiftc for the Mac app)
```

Install [Homebrew](https://brew.sh) if you don't have it, then:

```bash
brew install uv node
```

| Tool | Used for | Version |
|---|---|---|
| Xcode Command Line Tools | git, compiler, `swiftc` (Mac app only) | latest |
| [uv](https://docs.astral.sh/uv/) | Python 3.13 and the server dependencies (MLX, FastAPI, …) | 0.13 or later |
| Node.js + npm | building the interface | 20 or later |

You don't need to install Python yourself: uv fetches the right version (`server/.python-version`).

## 3. Get the repo

```bash
git clone https://github.com/jkaem33/cloudfree-studio.git
cd cloudfree-studio
```

## 4. Choose a storage location (optional)

Models, engine, chats and images live **outside** the repo in `STUDIO_HOME`, by default `~/Projekte/studio`. To use another place (an external SSD, for example), set the variable **before** setup and keep it for every start:

```bash
echo 'export STUDIO_HOME="$HOME/CloudfreeStudio"' >> ~/.zprofile
source ~/.zprofile
```

The Mac app does not read this variable from your shell. With a custom `STUDIO_HOME`, start Studio with `./start.sh`, or keep the default location.

## 5. Set up

```bash
./setup.sh
```

The script

1. checks macOS, chip, memory, free space and the tools,
2. installs the Python environment (`server/.venv`, via `uv sync --frozen`) and the npm packages, and builds the interface,
3. downloads the image engine `draw-things-cli` (v26.1128.0) from the Draw Things community GitHub releases,
4. downloads the models and verifies every file by sha256:

| Model | Purpose | Source | Size |
|---|---|---|---|
| Qwen3.6-35B-A3B 4-bit | chat | Hugging Face `mlx-community/Qwen3.6-35B-A3B-4bit` | ~20 GB |
| Qwen Image 2.1 Turbo (8-bit) | image draft | static.libnnc.org (the engine's model server) | 7.2 GB |
| Qwen Image 2.1 (8-bit) | image final | static.libnnc.org | 7.2 GB |
| Qwen3-VL 8B Instruct (8-bit) | text encoder of the image models | static.libnnc.org | 8.8 GB |
| Qwen Image 2.1 VAE | image decoder | static.libnnc.org | 0.7 GB |
| *Extra:* Qwen3.5-4B 4-bit | prompt helper, image descriptions | Hugging Face `mlx-community/Qwen3.5-4B-4bit` | 3.0 GB |
| *Extra:* Whisper large-v3-turbo q4 | dictation | Hugging Face `mlx-community/whisper-large-v3-turbo-q4` | 0.5 GB |
| *Extra:* Qwen3-Embedding 0.6B 8-bit | knowledge from your folders | Hugging Face `mlx-community/Qwen3-Embedding-0.6B-8bit` | 0.6 GB |
| *Extra:* Real-ESRGAN ×2, ×4 | upscaling | static.libnnc.org | 34 MB each |

Hugging Face models are pinned to a fixed revision; any change shows up as a checksum mismatch. No Hugging Face account is needed.

Options:

```bash
./setup.sh --no-extras   # chat and images only (saves ~4 GB; helper, dictation, knowledge and upscaling stay off)
./setup.sh --verify      # download nothing, verify all existing files by sha256
```

You can run the script again at any time: finished work is skipped and interrupted downloads resume. A file with a wrong checksum is never used; it is set aside as `*.broken-…`.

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

On first start, Cloudfree Studio creates `daten/` and `medien/` in `STUDIO_HOME` and shows in the sidebar whether the image engine is ready.

## 7. Check that everything works

- Bottom of the sidebar: **Draw Things Engine** with a green dot, and **"Nur auf diesem Mac"** (only on this Mac) in green.
- Chat: send a message. The first time, Qwen loads (~20 s); afterwards it writes ~50 tokens/s on an M5.
- Images: create a draft (~45 s on a fanless MacBook Air M5).
- Dictation, notifications and knowledge folders are switched on in the settings (⌘,).

## Updating

```bash
git pull
./setup.sh                     # downloads only what changed
./start.sh                     # rebuilds the interface if needed
./mac-app/build.sh --install   # only if mac-app/ changed
```

## Uninstalling

1. Quit Studio (⌘Q in the app, or `Ctrl+C`).
2. Move `/Applications/Cloudfree.app` to the Trash.
3. Move `STUDIO_HOME` (default `~/Projekte/studio`) to the Trash. **It contains your chats and images**, so back up what you want to keep first.
4. Delete the repo folder.

## Troubleshooting

| Message | Fix |
|---|---|
| `uv fehlt` / `Node.js fehlt` (missing) | `brew install uv node` |
| `Prüfsumme stimmt nicht` (checksum mismatch) | run `./setup.sh` again; if it persists, delete the `*.broken-*` file and download again |
| download stops | run it again; it resumes |
| "Auf Port 8790 antwortet schon ein Server" (port in use) | another Studio is still running: quit it there |
| image engine red in the sidebar | `./setup.sh --verify` shows what is missing |
| memory display "erhöht" (elevated), Mac gets slow | close other large apps; unload Qwen from the model pill |

More in the [manual](MANUAL.md#troubleshooting-image-engine).
