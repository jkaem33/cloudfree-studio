# Installation

This guide sets up Cloudfree Studio on a Mac, on Windows or on Linux.

**One line** (installs uv if missing, gets the latest release into the data folder and installs the runtime; you then pick the models in the app):

```bash
curl -LsSf https://raw.githubusercontent.com/jkaem33/cloudfree-studio/main/install.sh | sh
```

```powershell
irm https://raw.githubusercontent.com/jkaem33/cloudfree-studio/main/install.ps1 | iex
```

The first is for Mac and Linux, the second for Windows PowerShell. Read a script before you pipe it into a shell: [install.sh](../install.sh), [install.ps1](../install.ps1). Node.js 20 or later must be installed first (and on a Mac the Xcode Command Line Tools).

**Or step by step**, after cloning:

It installs into `STUDIO_HOME/website` (Mac `~/Projekte/studio/website`, Windows `%LOCALAPPDATA%\CloudfreeStudio\website`, Linux `~/.local/share/cloudfree-studio/website`), where the Mac app and the desktop app look for it. Options for setup go after `sh -s --` (for example `| sh -s -- --models recommended`) or, on Windows, `& ([scriptblock]::Create((irm …/install.ps1))) -Models recommended`. Running it again updates a git install to the latest release; `./setup.sh --update` / `.\setup.ps1 -Update` does the same without the installer (see [Updating](#updating)).

The same with a clone of your own:

**Mac and Linux** (Terminal):

```bash
git clone https://github.com/jkaem33/cloudfree-studio.git && cd cloudfree-studio && ./setup.sh && ./start.sh
```

**Windows** (PowerShell, no admin rights needed):

```powershell
git clone https://github.com/jkaem33/cloudfree-studio.git; cd cloudfree-studio; powershell -ExecutionPolicy Bypass -File .\setup.ps1; powershell -ExecutionPolicy Bypass -File .\start.ps1
```

Then open `http://localhost:8790`. The rest of this page explains what these commands do, the options, the desktop app for Windows and Linux, and what to do when something goes wrong. You need a network connection only for setup and for model downloads you start in the app; afterwards Studio runs offline.

To let an AI coding agent (Claude Code, Codex, Cursor …) do all of this for you, give it the repository and point it at [AGENTS.md](../AGENTS.md).

Which features run on which computer, and which graphics cards are used how: **[HARDWARE.md](HARDWARE.md)**.

## 1. Check the requirements

**Mac (supported, tested on a real Mac):**

- A Mac with **Apple silicon** (M1 or later) and **macOS 14** or later. Intel Macs are not supported.
- **Memory:** 32 GB for the full setup (chat with Qwen3.6 35B-A3B and images with Qwen Image 2.1; Studio never keeps both loaded at once). With 8–24 GB, setup and the app pick smaller chat models; the image model needs ~17 GB while rendering, so the app only recommends it when it fits.
- **Disk space:** ~60 GB free for the full setup on the drive that holds `STUDIO_HOME` (see step 4). A minimal setup needs a few GB.

**Windows (new in 2.0, not yet tested on real PC hardware):**

- **Windows 10** (22H2, build 19045) or **Windows 11**, 64-bit. x64 PCs get chat, images, upscaling and knowledge; arm64 PCs get chat and knowledge on the processor.
- **Memory:** 16 GB or more is a good start; 8 GB runs a small chat model. A graphics card from NVIDIA, AMD or Intel makes images and larger chat models fast; without one, everything runs on the processor (slow for images).
- **Disk space:** ~20 GB for the recommended set on a PC with a graphics card, a few GB for a minimal setup.

**Linux (new in 2.0 for images and knowledge, not yet tested on real PC hardware):**

- x64 with an NVIDIA, AMD or Intel graphics card, or only the processor. arm64 gets chat and knowledge on the processor.
- For images: Ubuntu 24.04, Debian 13, Fedora 40 or newer (the official stable-diffusion.cpp builds need a recent glibc), and the Vulkan loader (`libvulkan1` / `vulkan-loader`) for graphics cards.
- Memory and disk space as on Windows.

**Dictation** (Whisper) and the **helper model** need a Mac with Apple silicon in this version. Details and the reasons: [HARDWARE.md](HARDWARE.md).

## 2. Install the tools

| Tool | Used for | Version |
|---|---|---|
| Xcode Command Line Tools (Mac only) | git, compiler, `swiftc` for the Mac app | latest |
| [uv](https://docs.astral.sh/uv/) | Python 3.13 and the server dependencies | 0.13 or later |
| Node.js + npm | building the interface | 20 or later |
| git | getting the repo and updates | any recent |

**Mac:**

```bash
xcode-select --install       # Xcode Command Line Tools
brew install uv node         # needs Homebrew: https://brew.sh
```

**Windows** (with winget, which is part of current Windows 10 and 11; no admin rights needed for uv):

```powershell
winget install --id=astral-sh.uv -e
winget install --id=OpenJS.NodeJS.LTS -e
winget install --id=Git.Git -e
```

Then open a **new** PowerShell window, so the new programs are on the `PATH`.

**Linux:** install uv from [its website](https://docs.astral.sh/uv/getting-started/installation/), Node.js 20 or later from your package manager or [nodejs.org](https://nodejs.org), and git. For graphics cards, also the Vulkan loader (`sudo apt install libvulkan1` on Debian/Ubuntu).

You don't need to install Python yourself: uv fetches the right version (`server/.python-version`). `setup.sh` and `setup.ps1` check every tool and print the install command if one is missing; they never install system tools by themselves.

## 3. Get the repo

```bash
git clone https://github.com/jkaem33/cloudfree-studio.git
cd cloudfree-studio
```

## 4. Choose a storage location (optional)

Models, engines, chats and images live **outside** the repo in `STUDIO_HOME`. The default depends on the system:

| System | Default `STUDIO_HOME` |
|---|---|
| macOS | `~/Projekte/studio` |
| Windows | `%LOCALAPPDATA%\CloudfreeStudio` (for example `C:\Users\you\AppData\Local\CloudfreeStudio`) |
| Linux | `~/Projekte/studio` if an install from version 1.0 is already there, otherwise `~/.local/share/cloudfree-studio` (or `$XDG_DATA_HOME/cloudfree-studio`) |

To use another place (an external SSD, a second drive), set the variable **before** setup and keep it for every start.

Mac (zsh) and Linux (bash: `~/.bashrc` instead of `~/.zprofile`):

```bash
echo 'export STUDIO_HOME="$HOME/CloudfreeStudio"' >> ~/.zprofile
source ~/.zprofile
```

Windows (for your user account, then open a new PowerShell window):

```powershell
[Environment]::SetEnvironmentVariable('STUDIO_HOME', 'D:\CloudfreeStudio', 'User')
```

On Windows, keep the path short: many Windows programs stop at 260 characters per path, and model files have long names. `setup.ps1` warns above 100 characters.

The Mac app does not read this variable from your shell. With a custom `STUDIO_HOME` on a Mac, start Studio with `./start.sh`, or keep the default location. The desktop app for Windows and Linux reads `STUDIO_HOME` from the environment.

**Folder layout.** A new install gets English folder names:

```
STUDIO_HOME/
  data/      chats, settings, logs, model state (data/models.json)
  media/     your images (media/images/), previews, trash
  models/    chat, helper, dictation and knowledge models; image models in models/drawthings/ (Mac)
             or models/sdcpp/ (Windows, Linux)
  engine/    the Draw Things engine (Mac: engine/<version>/, engine/current), llama.cpp
             (engine/llama.cpp/<build>/) and stable-diffusion.cpp (engine/sd.cpp/<build>/)
  desktop.json   Windows and Linux: tells the desktop app where the repo is
```

An install from before December 2026 has the German names `daten/`, `medien/`, `modelle/` and `engine/aktuell`. Studio and setup detect that layout (if `daten/` or `modelle/` exists) and keep using it. Nothing is renamed or moved. `STUDIO_LAYOUT=en|legacy` forces one.

## 5. Set up

Mac and Linux:

```bash
./setup.sh
```

Windows:

```powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

(`-ExecutionPolicy Bypass` applies only to this one run and changes no system setting. If your PowerShell already allows local scripts, `.\setup.ps1` is enough.)

Both scripts do the same:

1. check the system (OS, processor, memory, graphics card, free space) and the tools,
2. install the Python environment (`server/.venv`, via `uv sync --frozen`) and the npm packages, and build the interface (on Mac and Linux also the git hook for the code checks),
3. on Windows and Linux, write `STUDIO_HOME/desktop.json`, so the desktop app finds this repo,
4. detect the hardware and pick the **recommended** engines and models for it from the model catalog (`server/src/studio_server/catalog.json`),
5. ask you to accept licenses that need it (the Qwen Research License of Qwen Image 2.1),
6. download the engines and models and verify every file by sha256.

Steps 4 to 6 are the same Python code on every system and in the app (`studio_server.model_setup`), so setup and the app always agree on what fits.

**On a Mac with 32 GB**, "recommended" is the full setup (~49 GB):

| Model | Purpose | Source | Size |
|---|---|---|---|
| Qwen3.6-35B-A3B 4-bit (MLX) | chat | Hugging Face `mlx-community/Qwen3.6-35B-A3B-4bit` | 20.4 GB |
| Qwen Image 2.1, Turbo, text encoder and VAE (8-bit) | images (draft and final) | static.libnnc.org (the engine's model server) | 23.8 GB |
| draw-things-cli v26.1128.0 | image engine | GitHub releases of the Draw Things community | 0.3 GB |
| *Extra:* Qwen3.5-4B 4-bit (MLX) | prompt helper, chat titles, image descriptions | Hugging Face `mlx-community/Qwen3.5-4B-4bit` | 3.1 GB |
| *Extra:* Whisper large-v3-turbo q4 (MLX) | dictation | Hugging Face `mlx-community/whisper-large-v3-turbo-q4` | 0.5 GB |
| *Extra:* Qwen3-Embedding 0.6B (GGUF Q8_0) | knowledge from your folders | Hugging Face `Qwen/Qwen3-Embedding-0.6B-GGUF` | 0.6 GB |
| *Extra:* llama.cpp b13368 (macOS, Metal) | knowledge engine (`llama-server --embedding`) | GitHub releases of ggml-org/llama.cpp | 18 MB |
| *Extra:* Real-ESRGAN ×2, ×4 | upscaling | static.libnnc.org | 67 MB |

**On a Windows or Linux PC**, "recommended" depends on the graphics card. A typical PC with 32 GB and a 12 GB NVIDIA card gets (~16 GB):

| Model | Purpose | Source | Size |
|---|---|---|---|
| llama.cpp b13368 (CUDA, Vulkan or CPU build) | chat and knowledge engine | GitHub releases of ggml-org/llama.cpp | 0.02–0.8 GB |
| Qwen3.5 9B Q4_K_M (GGUF) | chat | Hugging Face `unsloth/Qwen3.5-9B-GGUF` | 6.6 GB |
| stable-diffusion.cpp master-1257 (CUDA 12, Vulkan or CPU build) | image engine | GitHub releases of leejet/stable-diffusion.cpp | 0.02–1.0 GB |
| Z-Image Turbo (GGUF 4-bit, with Qwen3-4B text encoder and FLUX VAE) | images (draft and final) | Hugging Face (leejet, unsloth, Comfy-Org) | 6.7 GB |
| *Extra:* Qwen3-Embedding 0.6B (GGUF Q8_0) | knowledge from your folders | Hugging Face `Qwen/Qwen3-Embedding-0.6B-GGUF` | 0.6 GB |
| *Extra:* Real-ESRGAN ×4 | upscaling | Hugging Face `Comfy-Org/Real-ESRGAN` | 67 MB |

Smaller PCs get a smaller chat model; PCs without a graphics card get no image model by default (an image takes minutes on the processor), but you can add one on the Models page. FLUX.2 klein 4B (can edit images) and Qwen Image 2.1 in 4-bit and 8-bit are optional image models for PCs; Qwen Image needs your consent to its license. Examples per hardware: [HARDWARE.md](HARDWARE.md#examples-what-setup-recommends).

The catalog also lists GGUF chat models for llama.cpp on a Mac (Qwen3.5 2B, 4B and 9B, Qwen3.6 35B-A3B). `./setup.sh --list` / `.\setup.ps1 -List` shows the catalog for this computer, with the fit and a `*` for the recommended entries (it needs the Python environment, so on a fresh clone run setup with `--models none` / `-Models none` first).

Hugging Face files are pinned to a fixed revision, GitHub files to a release; any change shows up as a checksum mismatch. No account is needed.

### Options

| `setup.sh` (Mac, Linux) | `setup.ps1` (Windows) | Effect |
|---|---|---|
| `./setup.sh` | `.\setup.ps1` | recommended models for this computer |
| `--models minimal` | `-Models minimal` | only the smallest chat model that runs here |
| `--models none` | `-Models none` | runtime only; choose the models in the app |
| `--models ID,ID` | `-Models ID,ID` | exactly these catalog entries (see the list), plus the engines they need |
| `--models all` | `-Models all` | everything in the catalog that runs here |
| `--no-extras` | `-NoExtras` | without the extras (helper model, dictation, knowledge, upscaling) |
| `--accept-licenses` | `-AcceptLicenses` | count licenses that need consent as read and accepted |
| `--list` | `-List` | show the catalog for this computer (`*` = recommended) |
| `--verify` | `-Verify` | download nothing, verify every installed file by sha256 |
| `--help` | `-Help` | the help text |

`setup.ps1` also understands the `setup.sh` spelling (`--models minimal`, `--no-extras` …).

Use `--accept-licenses` only after you have read the license yourself: [Qwen Research License](https://huggingface.co/Qwen/Qwen-Image-2.1/blob/main/LICENSE). Without it, setup asks on the terminal; in a non-interactive run it skips models whose license is not accepted and tells you.

You can run the script again at any time: finished work is skipped and interrupted downloads resume. A file with a wrong checksum is never installed.

## 6. Start

**From the terminal** (Mac, Linux):

```bash
./start.sh
```

**From PowerShell** (Windows):

```powershell
powershell -ExecutionPolicy Bypass -File .\start.ps1
```

Then open `http://localhost:8790` in your browser. Stop it with `Ctrl+C`. The first start may build the interface, which takes a minute.

**As a Mac app (optional):**

```bash
./mac-app/build.sh --install
```

**Cloudfree** is then in `/Applications`. Opening it starts the server and shows Studio in its own window; ⌘Q stops the server again. Details: [mac-app/README.md](../mac-app/README.md).

**As a desktop app on Windows and Linux (optional):** see [Desktop app](#desktop-app-windows-and-linux) below.

### First start

On first start Studio creates its data folders in `STUDIO_HOME`. The interface is in English; you can switch to German at the top of Settings (⌘, on a Mac, Ctrl+, elsewhere) under "Language / Sprache".

If no chat model is installed yet (for example after `--models none`), a **welcome screen** opens. It shows this computer's hardware and three sets: *Recommended*, *Without extras* and *Minimal*, each with its models, download size and how well they fit. If a set includes a model whose license needs your consent, you tick a checkbox first. "Download" starts the downloads and shows their progress; when they are done, "Start" opens the chat. "Choose models individually" opens the Models page instead, and "Later" closes the screen for this session.

### The Models page

Settings › Models (also in the command palette, ⌘K / Ctrl+K, and in the model pill's popover) lists every catalog entry for this computer, grouped as chat, image, extras and engines. For each one you see the size, the license, how well it fits this hardware and whether it is installed and checked. You can download (with pause, resume and cancel), check the files again, choose which chat model and (on Windows and Linux) which image model is active, and move a model to the Trash. Studio checks the free disk space before every download and verifies every file by sha256 before it uses it.

The model manager is the only part of Studio that uses the network, and only after you click Download. It connects only to the catalog's hosts (huggingface.co, github.com, static.libnnc.org and their download servers).

## 7. Check that everything works

- Bottom of the sidebar: the image engine (**Draw Things Engine** on a Mac, **stable-diffusion.cpp** on Windows and Linux) with a green dot, and **"Only on this computer"** in green (in the security section of the engine popover).
- Chat: send a message. The first time, the chat model loads (~20 s for Qwen3.6 35B-A3B on a Mac); afterwards it writes ~50 tokens/s on an M5.
- Images: create a draft (~45 s on a fanless MacBook Air M5; on a PC it depends on the graphics card, see [HARDWARE.md](HARDWARE.md#speed-classes)).
- Dictation (Mac), notifications and knowledge folders are switched on in Settings.
- `./setup.sh --verify` / `.\setup.ps1 -Verify` checks every installed file by sha256 and changes nothing.

## Desktop app (Windows and Linux)

The desktop app is a small window around Studio, the counterpart of the Mac app: it starts the server (with `start.ps1` or `start.sh` from your repo), shows Studio in its own window, has a tray icon with the status, "Unload Chat Model", "Open in Browser" and "Show Logs", and stops the server cleanly when you quit. It follows the Studio language. Details: [desktop/README.md](../desktop/README.md).

It needs the repo and setup from above: run `setup.ps1` / `setup.sh` first. Setup writes `STUDIO_HOME/desktop.json` with the repo path, so the app finds it; otherwise the app asks for the folder on first start.

**Download:** the installers are attached to each [GitHub release](https://github.com/jkaem33/cloudfree-studio/releases) from 2.0 on, together with `SHA256SUMS.txt`. They are built only by GitHub Actions (`.github/workflows/desktop.yml`), never on a developer's computer.

| System | File | Install |
|---|---|---|
| Windows | `Cloudfree-Studio_<version>_x64-setup.exe` | for your user account, no admin rights |
| Windows | `Cloudfree-Studio_<version>_x64_en-US.msi` | for all users (needs admin rights) |
| Linux | `Cloudfree-Studio_<version>_amd64.AppImage` | `chmod +x` the file, then start it |
| Linux (Debian, Ubuntu) | `cloudfree-studio_<version>_amd64.deb` | `sudo apt install ./cloudfree-studio_<version>_amd64.deb` |

Check a download against `SHA256SUMS.txt` (Windows: `Get-FileHash <file>`; Linux: `sha256sum -c SHA256SUMS.txt --ignore-missing`).

**The installers are not code-signed.**
- **Windows:** SmartScreen shows "Windows protected your PC" for a new, unsigned download. Click "More info", then "Run anyway". The app needs Microsoft's WebView2 runtime, which is part of Windows 11 and current Windows 10; where it is missing, the installer downloads it from Microsoft once (this needs the network during installation).
- **Linux:** the packages are built on Ubuntu 22.04 and need glibc 2.35 or newer and WebKitGTK 4.1 (Ubuntu 22.04, Debian 12, Fedora 36 or newer). The .deb depends on `libwebkit2gtk-4.1-0`, `libgtk-3-0` and `libayatana-appindicator3-1`; without the appindicator library the app runs without a tray icon.

The desktop app has not been tested on a real PC yet; CI builds it and runs its unit tests. If it does not start, `start.ps1` / `./start.sh` plus a browser always work.

## Other hardware and environment variables

**Intel Macs** are not supported. **32-bit Windows** is not supported. **WSL2** is no longer needed on Windows: use `setup.ps1`. Running the Linux path inside WSL2 may work but is not tested.

### Environment variables

| Variable | Effect |
|---|---|
| `STUDIO_HOME` | data folder (see step 4) |
| `STUDIO_PORT` | port of the server (default `8790`) |
| `STUDIO_LLM_BACKEND` | `mlx`, `llamacpp` or `auto` (default): which backend runs the chat model |
| `STUDIO_MODEL_DIR` | use this model folder or `.gguf` file instead of the one chosen in the app |
| `STUDIO_LLAMA_SERVER` | path to a `llama-server` binary (otherwise the build in `engine/llama.cpp/`) |
| `STUDIO_LLAMA_GPU_LAYERS` | layers on the graphics card (default all; `0` = processor only) |
| `STUDIO_LLAMA_ARGS` | extra `llama-server` flags |
| `STUDIO_LLM_MMPROJ` | `none` turns off image input for GGUF models with a vision projector |
| `STUDIO_IMAGE_ENGINE` | `drawthings`, `sdcpp` or `auto` (default: Draw Things on a Mac with Apple silicon, stable-diffusion.cpp elsewhere) |
| `STUDIO_SDCPP_BIN` | path to an `sd-cli` binary (otherwise the build in `engine/sd.cpp/`) |
| `STUDIO_SDCPP_ARGS` | extra `sd-cli` flags (network options are refused) |
| `STUDIO_EMBED_BACKEND` | `llamacpp` or `auto` (default); both use llama.cpp, the only knowledge backend. The old value `mlx` (up to 2.1.0) counts as `auto` and logs a warning |
| `STUDIO_EMBED_GPU_LAYERS` | layers of the embedding model on the graphics card (default: like `STUDIO_LLAMA_GPU_LAYERS`) |
| `STUDIO_TRASH_DIR` | where "Move to Trash" moves models (default: the system's Trash or Recycle Bin) |

A `llama-server` or `sd-cli` on your `PATH` is never used automatically.

## Updating

Studio never looks for updates by itself. **Settings › About & updates › Check for updates** asks GitHub once, only when you click it, for the latest release and shows its notes. Nothing else is sent than an ordinary request for that public page (see [SECURITY.md](../SECURITY.md)).

### Git installs (the one-line installer, or a clone on a release)

If your copy is a git checkout that sits exactly on a release tag and has no local changes, Studio offers **Update** after the check. It asks twice: once before it downloads and installs the new release, once before it restarts. The Mac app and the desktop app restart the server by themselves; in a terminal, start it again with `./start.sh` / `.\start.ps1`.

The same from a terminal (Studio may keep running, restart it afterwards):

```bash
./setup.sh --update                  # asks, then updates to the latest release
./setup.sh --update --tag v2.1.0     # exactly this release (also to go back)
./setup.sh --update --yes            # without the question
```

```powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1 -Update
powershell -ExecutionPolicy Bypass -File .\setup.ps1 -Update -Tag v2.1.0 -Yes
```

It does exactly this and nothing else:

1. checks that the folder is a git checkout, exactly on a release tag (`vX.Y.Z`), without changed tracked files;
2. `git fetch --tags origin` and picks the highest release tag (or the one from `--tag`);
3. asks before it changes anything (unless `--yes` / `-Yes`);
4. `git checkout <tag>`;
5. `uv sync --frozen` in `server/`, `npm ci` and the interface build in `web/`.

Chats, images, settings, models, engines and `desktop.json` are never touched, and no models are downloaded. If a step fails, the message says how to go back (`./setup.sh --update --tag <previous release>`). New models of a release, if any, appear on the Models page.

| Exit code | Meaning |
|---|---|
| 0 | updated, or already up to date |
| 2 | wrong options, or the question could not be asked (no terminal and no `--yes`) |
| 3 | changed files in the checkout (commit, stash or undo them first) |
| 4 | not a git checkout, git missing, or not exactly on a release tag (a development checkout: update it with git yourself) |
| 5 | `git fetch` failed (offline?) |
| 6 | the release tag does not exist |
| 7 | `uv sync`, `npm ci` or the interface build failed |

The script also prints marker lines such as `::step fetch` and `::done v2.1.0`; the app reads them to show the progress.

### Development checkouts and other installs

On a branch (for example `main` with your own commits), update with git yourself:

```bash
git pull
./setup.sh --models none       # dependencies and interface; downloads no models
./mac-app/build.sh --install   # Mac, only if mac-app/ changed
```

A copy from a release archive (no `.git`) cannot update itself: download the new release from the [release page](https://github.com/jkaem33/cloudfree-studio/releases), or run the one-line installer again.

### The Mac app and the desktop app

They do not update themselves. The Mac app is built from your repo (`./mac-app/build.sh --install` after an update that changed `mac-app/`). A new desktop app version comes as a new installer from the [release page](https://github.com/jkaem33/cloudfree-studio/releases); compare it with `SHA256SUMS.txt` from the same release before you install it.

## Uninstalling

1. Quit Studio (⌘Q in the Mac app, Quit in the desktop app's tray, or `Ctrl+C` in the terminal).
2. Remove the app: Mac: move `/Applications/Cloudfree.app` to the Trash. Windows: Settings › Apps › Cloudfree Studio › Uninstall. Linux: delete the AppImage, or `sudo apt remove cloudfree-studio`.
3. Move `STUDIO_HOME` to the Trash (Mac: `~/Projekte/studio`; Windows: `%LOCALAPPDATA%\CloudfreeStudio`; Linux: see step 4). **It contains your chats and images**, so back up what you want to keep first.
4. Delete the repo folder.

To remove only a model, use Move to Trash on the Models page. On Windows, large items (over 1 GB, which includes most models) go into a `.trash` folder next to them instead of the Recycle Bin, because Windows would delete them for good. That frees no space until you delete the folder yourself when you are sure; the Models page names it after the move.

## Troubleshooting

| Message | Fix |
|---|---|
| `uv missing` / `Node.js/npm missing` | Mac: `brew install uv node`; Windows: the `winget` commands in step 2, then a new PowerShell window; Linux: see step 2 |
| Windows: "running scripts is disabled on this system" | start with `powershell -ExecutionPolicy Bypass -File .\setup.ps1` (or `.\start.ps1`) |
| Windows: SmartScreen blocks the desktop app installer | "More info" › "Run anyway" (the installer is not code-signed); compare it with `SHA256SUMS.txt` first |
| checksum mismatch | run setup again; the broken part is discarded and downloaded again. If it persists, do not work around it: report it as an issue |
| download stops | run it again (or Resume on the Models page); it continues where it stopped |
| "Not enough free space: … needed, … free" | free space on the drive of `STUDIO_HOME`, or choose a smaller set |
| "A server already answers on port 8790" | another Studio is still running: quit it there |
| image engine red in the sidebar | `./setup.sh --verify` / `.\setup.ps1 -Verify` shows what is missing |
| Linux: stable-diffusion.cpp says glibc is too old | the official builds need Ubuntu 24.04, Debian 13, Fedora 40 or newer |
| Linux: images or chat run on the processor despite a graphics card | install the Vulkan loader (`libvulkan1`) and the GPU driver; for CUDA chat also the CUDA runtime (see [HARDWARE.md](HARDWARE.md#which-engine-build-studio-picks)). Then delete the engine on the Models page and download it again |
| Windows: "DLL not found" from an engine | update the graphics driver; for NVIDIA CUDA builds, Studio installs the CUDA runtime next to the engine itself |
| memory display "elevated", the computer gets slow | close other large apps; unload the chat model from the model pill |
| "No chat model installed" | open Settings › Models and download one, or run setup |

More in the [manual](MANUAL.md#troubleshooting-image-engine).
