# Installation

You can install Cloudfree Studio in two ways:

| | Ready-made app | From source |
|---|---|---|
| For | everyone who wants to use Studio | people who want to change the code, use a browser, or update with one command |
| You need | nothing else | git, uv, Node.js; on a Mac also the Command Line Tools |
| Mac | [Mac app](#mac-app) from version 3.0 on | [setup](#from-source) |
| Windows, Linux | [desktop app](#desktop-app-windows-and-linux) from version 3.0 on | [setup](#from-source) |
| Security modes Offline and Enterprise | yes | no |
| Updates | download the new file | `setup.sh --update` or the button in Settings |

Models and engines are always a separate download that you start yourself. What runs on which computer is in [HARDWARE.md](HARDWARE.md).

To let an AI coding agent do the source installation for you, give it the repository and point it at [AGENTS.md](../AGENTS.md).

## Mac app

**You need** a Mac with Apple silicon (M1 or later) and macOS 15 or later. The app brings its own Python and everything else except models. There is no ready-made app for Macs with an Intel processor; install [from source](#from-source) there and use a browser, or build the app yourself (`./mac-app/build.sh`).

1. Download `Cloudfree-<version>-macOS-arm64.zip` and `SHA256SUMS.txt` from the [release page](https://github.com/jkaem33/cloudfree-studio/releases).
2. Compare the checksum: `shasum -a 256 Cloudfree-*-macOS-arm64.zip` must print the value from `SHA256SUMS.txt`.
3. Unpack the zip and move **Cloudfree** to your Applications folder.
4. Open it. macOS refuses the first time, because the app is not notarized by Apple. Go to **System Settings › Privacy & Security**, scroll down and click **Open Anyway**.
5. The welcome screen offers sets of models for your Mac. See [First start](#first-start).

Your chats, images and models are in `~/Projekte/studio`. A source installation on the same Mac uses the same folder, so both show the same data. Only one of them can run at a time. The app does not start while another Studio uses the same folder or port 8790, and says so; quit that one first.

The app has three security modes: Standard, Offline and Enterprise. [MODES.md](MODES.md) explains them.

**To try the app without touching your data,** quit every other Studio and start it from Terminal with a folder of its own:

```bash
STUDIO_HOME="$HOME/StudioTrial" /Applications/Cloudfree.app/Contents/MacOS/Cloudfree
```

This separates chats, images, settings and models. It does not separate the chosen security mode and the Enterprise volume; they stay in `~/Library/Application Support/Cloudfree Studio Enterprise`. If you open the app from the Finder, it uses the normal folder again, because the Finder does not pass on variables from Terminal.

## Desktop app (Windows and Linux)

A window around Studio with a tray icon. The installers contain the server, Python and the interface; you need neither the repository nor `setup`.

**You need** an x64 computer. There are no installers for arm64; install [from source](#from-source) there.

Download the file for your system and `SHA256SUMS.txt` from the [release page](https://github.com/jkaem33/cloudfree-studio/releases). The file names follow this pattern:

| System | File | Install |
|---|---|---|
| Windows | `Cloudfree-Studio_<version>_x64-setup.exe` | for your user account, no admin rights; without the Enterprise mode |
| Windows | `Cloudfree-Studio_<version>_x64_en-US.msi` | for all users (needs admin rights); needed for the Enterprise mode |
| Linux | `Cloudfree-Studio_<version>_amd64.AppImage` | `chmod +x` the file, then start it |
| Linux (Debian, Ubuntu) | `Cloudfree-Studio_<version>_amd64.deb` | `sudo apt install ./Cloudfree-Studio_<version>_amd64.deb` |

Check a download against `SHA256SUMS.txt` (Windows: `Get-FileHash <file>`; Linux: `sha256sum -c SHA256SUMS.txt --ignore-missing`).

**The installers are not code-signed.**
- **Windows:** SmartScreen shows "Windows protected your PC" for a new, unsigned download. Click "More info", then "Run anyway". The app needs Microsoft's WebView2 runtime, which is part of Windows 11 and current Windows 10; where it is missing, the installer downloads it from Microsoft once (this needs the network during installation).
- **Linux:** the packages are built on Ubuntu 22.04 and need glibc 2.35 or newer and WebKitGTK 4.1 (Ubuntu 22.04, Debian 12, Fedora 36 or newer). The .deb depends on `libwebkit2gtk-4.1-0`, `libgtk-3-0` and `libayatana-appindicator3-1`; without the appindicator library the app runs without a tray icon.

Compare the checksum first (Windows: `Get-FileHash <file>`; Linux: `sha256sum -c SHA256SUMS.txt --ignore-missing`).

Nobody has tested the desktop app on a real PC yet. GitHub Actions builds the installers and runs the tests. If the app does not start, install from source and use a browser. Details: [desktop/README.md](../desktop/README.md).

## From source

**One line.** It installs uv if it is missing, gets the latest release and installs the runtime. You then choose the models in the app.

Mac and Linux:

```bash
curl -LsSf https://raw.githubusercontent.com/jkaem33/cloudfree-studio/main/install.sh | sh
```

Windows (PowerShell):

```powershell
irm https://raw.githubusercontent.com/jkaem33/cloudfree-studio/main/install.ps1 | iex
```

Read a script before you run it like this: [install.sh](../install.sh), [install.ps1](../install.ps1). [Node.js](#2-install-the-tools) must already be there, and on a Mac the Command Line Tools. The installer checks this first; if something is missing, install it and run the same line again.

The program goes to `STUDIO_HOME/website` (Mac `~/Projekte/studio/website`, Windows `%LOCALAPPDATA%\CloudfreeStudio\website`, Linux `~/.local/share/cloudfree-studio/website`). Options for setup go after `sh -s --`, for example `| sh -s -- --models recommended`. On Windows: `& ([scriptblock]::Create((irm https://raw.githubusercontent.com/jkaem33/cloudfree-studio/main/install.ps1))) -Models recommended`.

Or go step by step:

## 1. Check the requirements

| | Mac | Windows | Linux |
|---|---|---|---|
| System | macOS 15 or later | Windows 10 22H2 or Windows 11, 64-bit | for images: Ubuntu 24.04, Debian 13, Fedora 40 or newer |
| Processor | Apple silicon; Intel (slow, images need macOS 26) | x64; arm64 (slow, images need Windows 11) | x64; arm64 (slow) |
| Memory | 32 GB for the full set; 8–24 GB with smaller models | 8 GB for a small chat model, better 16 GB or more | as Windows |
| Graphics card | built in; not used on an Intel Mac | NVIDIA, AMD or Intel makes it fast; it also works without | the same, plus the Vulkan loader (`libvulkan1` / `vulkan-loader`) |
| Free disk space | about 60 GB for the full set, a few GB for a small one | about 20 GB with images, a few GB without | as Windows |

- **Tested on real hardware:** a MacBook Air M5 with 32 GB. Windows and Linux are tested only in GitHub Actions, without a graphics card.
- **macOS 14:** setup accepts it, but one Python package (OpenCV) has no ready-made file for macOS 14, so your Mac would have to compile it. We have not tried that.
- **Macs with an Intel processor and arm64 PCs** do everything on the processor: small chat models are usable, one picture takes minutes, a clip hours. They are tested only in GitHub Actions, with tiny models.
- 32-bit Windows is not supported ([why](HARDWARE.md#features-per-system)).
- On a PC, video and guided pictures, dictation, chat titles and image descriptions are not yet tested on real hardware. The full list is in [HARDWARE.md](HARDWARE.md#features-per-system).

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

**Linux:** install uv from [its website](https://docs.astral.sh/uv/getting-started/installation/), Node.js 20 or later from [nodejs.org](https://nodejs.org/en/download) (package managers often have an older version), and git. For graphics cards, also the Vulkan loader (`sudo apt install libvulkan1` on Debian/Ubuntu).

You don't need to install Python yourself: uv fetches the right version (`server/.python-version`). `setup.sh`, `setup.ps1` and the one-line installer check the tools first and print the install command if one is missing; they never install system tools by themselves.

## 3. Get the repo

```bash
git clone https://github.com/jkaem33/cloudfree-studio.git
cd cloudfree-studio
```

This gives you the development state. For the latest release, run `git checkout` with its tag, for example `git checkout v4.0.1`. Only an install on a release tag can update itself.

## 4. Choose a storage location (optional)

Models, engines, chats and images live **outside** the repo in `STUDIO_HOME`:

| System | Default `STUDIO_HOME` |
|---|---|
| macOS | `~/Projekte/studio` |
| Windows | `%LOCALAPPDATA%\CloudfreeStudio` |
| Linux | `~/.local/share/cloudfree-studio` (or `$XDG_DATA_HOME/cloudfree-studio`); `~/Projekte/studio` if an install from version 1.0 is there |

To use another place, set the variable **before** setup and keep it for every start.

Mac (Linux with bash: `~/.bashrc` instead of `~/.zprofile`):

```bash
echo 'export STUDIO_HOME="$HOME/CloudfreeStudio"' >> ~/.zprofile
source ~/.zprofile
```

Windows (then open a new PowerShell window):

```powershell
[Environment]::SetEnvironmentVariable('STUDIO_HOME', 'D:\CloudfreeStudio', 'User')
```

On Windows, keep the path short: many programs stop at 260 characters per path. `setup.ps1` warns above 100 characters.

In a folder outside your user folder, such as `D:\CloudfreeStudio`, every account of this PC can usually read and change everything. `setup.ps1` closes the folders for chats, settings and pictures to other accounts if it creates them new, but not the models and programs beside them, and not folders that exist already or that the desktop app makes. If other people use the PC: right-click the folder › Properties › Security › Advanced, disable the inheritance and convert the rights, add your own account with full control, and then remove Users, Authenticated Users and Everyone. **Check Studio** in the app says whether the folder with your chats is open.

An app that you open from the Finder does not see variables from `~/.zprofile`. With another `STUDIO_HOME` on a Mac, start Studio with `./start.sh` or start the app from Terminal as shown under [Mac app](#mac-app).

**Only the models on another drive:** set `STUDIO_MODELS_DIR` to the full path of an existing folder. If the drive is missing at the start, Studio says so and continues when it is back.

**Folders.** A new install gets English names:

```
STUDIO_HOME/
  data/      chats, settings, logs, lists of models
  media/     your images, videos and audio, previews, Studio's trash
  models/    chat, helper, dictation, knowledge and voice models; image and video models in
             models/drawthings/ (Mac) or models/sdcpp/ (Windows, Linux)
  engine/    draw-things-cli (engine/<version>/, engine/current), llama.cpp, stable-diffusion.cpp
  desktop.json   Windows and Linux: tells the desktop app where the repo is
```

Installs from before December 2026 have the German names `daten/`, `medien/`, `modelle/` and `engine/aktuell`. Studio detects them, keeps them and renames nothing.

## 5. Set up

Mac and Linux:

```bash
./setup.sh
```

Windows:

```powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

`-ExecutionPolicy Bypass` applies only to this one run.

Setup

1. checks the system and the tools,
2. installs the Python environment and the npm packages and builds the interface (on Mac and Linux also the git hook for the code checks),
3. on Windows and Linux, writes `STUDIO_HOME/desktop.json`,
4. picks the **recommended** engines and models for your hardware, shows the size and asks once before it downloads more than 1 GB (not with `--models` / `-Models`, and not without a terminal),
5. asks you to accept each license that needs it,
6. downloads the files and checks each one by sha256.

**On a Mac with 32 GB**, "recommended" is the full setup (~42 GB):

| Model | Purpose | Source | Size |
|---|---|---|---|
| Qwen3.6-35B-A3B 4-bit (MLX) | chat | Hugging Face `mlx-community/Qwen3.6-35B-A3B-4bit` | 20.4 GB |
| Qwen Image 2.1 Turbo with text encoder and VAE (8-bit) | images | static.libnnc.org (the engine's model server) | 16.6 GB |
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
| Z-Image Turbo (GGUF 4-bit, with Qwen3-4B text encoder and FLUX VAE) | images | Hugging Face (leejet, unsloth, Comfy-Org) | 6.7 GB |
| *Extra:* Qwen3-Embedding 0.6B (GGUF Q8_0) | knowledge from your folders | Hugging Face `Qwen/Qwen3-Embedding-0.6B-GGUF` | 0.6 GB |
| *Extra:* Whisper Small INT8 (ONNX) | dictation | Hugging Face `csukuangfj/sherpa-onnx-whisper-small` | 0.4 GB |
| *Extra:* Real-ESRGAN ×4 | upscaling | Hugging Face `Comfy-Org/Real-ESRGAN` | 67 MB |

Smaller computers get smaller models. On a PC, chat titles, the prompt helper and image descriptions use Qwen3.5 4B (GGUF); where setup chose another chat model, add it on the Models page if you want them. A PC without a graphics card (built-in graphics do not count) gets no image model, because one image takes minutes on the processor; you can add one later. More examples: [HARDWARE.md](HARDWARE.md#examples-what-setup-recommends). Video, voices, music and more image models are never part of the recommended set; you add them on the Models page.

`./setup.sh --list` / `.\setup.ps1 -List` shows the catalog for this computer, with a `*` for recommended entries. On a fresh clone, run setup with `--models none` / `-Models none` first.

Every download is pinned to one revision or release. You need no account.

### Options

| `setup.sh` (Mac, Linux) | `setup.ps1` (Windows) | Effect |
|---|---|---|
| no option | no option | recommended models for this computer, after a question |
| `--models minimal` | `-Models minimal` | only a small chat model |
| `--models none` | `-Models none` | runtime only; choose the models in the app |
| `--models ID,ID` | `-Models ID,ID` | exactly these entries, plus the engines they need. The ids are in the list and in [LICENSES.md](LICENSES.md) |
| `--models all` | `-Models all` | everything in the catalog that runs here (about 300 GB on a Mac) |
| `--no-extras` | `-NoExtras` | without helper model, dictation, knowledge and upscaling |
| `--accept-licenses` | `-AcceptLicenses` | counts **every** license of the chosen models as read and accepted |
| `--list` | `-List` | show the catalog |
| `--verify` | `-Verify` | download nothing, check every installed file by sha256 |
| `--update` | `-Update` | update, see [Updating](#updating) |
| `--help` | `-Help` | the help text |

`setup.ps1` also understands the spelling of `setup.sh`.

Use `--accept-licenses` only after you have read the licenses. They are linked in [LICENSES.md](LICENSES.md). Without the option, setup asks. If it cannot ask, it skips those models and says so.

You can run setup again at any time. It skips finished work and resumes downloads. It never installs a file with a wrong checksum.

## 6. Start

Mac and Linux:

```bash
./start.sh
```

Windows:

```powershell
powershell -ExecutionPolicy Bypass -File .\start.ps1
```

Then open `http://localhost:8790`. `Ctrl+C` stops Studio.

**Your own Mac app from source (optional):** `./mac-app/build.sh --install` builds **Cloudfree** and puts it into `/Applications`. This app starts the server from your repo. It has no security modes. Details: [mac-app/README.md](../mac-app/README.md).

### First start

A new Studio starts in German if your computer or your browser is set to German, else in English. It says so on the welcome screen or in the first notice, where one click changes it; later you change it at the top of Settings, under "Language / Sprache". An existing installation keeps its language.

Without a chat model, a **welcome screen** opens. It shows your hardware and up to three sets: *Recommended*, *Without extras* (hidden where it is the same as *Start small*) and *Start small*, each with its models, download size and fit. Without a suitable graphics card, or on a Mac with little memory, no set contains an image model; the screen says so. Where a license needs your consent, you tick a box first. **Download** starts and shows the progress and the time left. The chat model comes first: **Start chatting** opens the chat as soon as it is ready, and the rest goes on in the background. **Choose models individually** opens the Models page, and **Later** closes the screen.

**Models** in the sidebar lists everything you can add, in groups: chat, images, videos, voice and music, knowledge, and the programs behind the models. The [manual](MANUAL.md#models) explains it.

### When Studio uses the network

Only after a click, and never in the Offline mode:

- downloads and the model search (huggingface.co, github.com, static.libnnc.org),
- **Check for updates**, and an update you start (github.com).

[SECURITY.md](../SECURITY.md#network) has the details.

## 7. Check that everything works

- The line at the bottom left says **All ready, local only**. Without an image model it says **Chat ready, local only**.
- Send a chat message. The first answer takes longer, because the model loads first.
- Create an image.
- `./setup.sh --verify` / `.\setup.ps1 -Verify` checks every installed file and changes nothing.

## Environment variables

You need none of them for normal use.

They work when you start Studio with `./start.sh` or `start.ps1`. The ready-made Mac app reads only the first three, and only in Standard and Offline; it ignores the others, and in Enterprise it ignores all of them. The app for Windows and Linux reads all of them in Standard, `STUDIO_MODELS_DIR` and `STUDIO_LAYOUT` in Offline, and none in Enterprise.

| Variable | Effect |
|---|---|
| `STUDIO_HOME` | data folder, see [step 4](#4-choose-a-storage-location-optional) |
| `STUDIO_MODELS_DIR` | another folder for the models; a full path that must exist |
| `STUDIO_LAYOUT` | `en` or `legacy`: forces the English or the German folder names |
| `STUDIO_PORT` | port of the server (default `8790`) |
| `STUDIO_HOST` | address of the server; only this computer is allowed (default `127.0.0.1`) |
| `STUDIO_LLM_IDLE_MINUTES` | default for unloading an idle chat model (15; `0` = never). The setting in the app wins |
| `STUDIO_LLM_BACKEND` | `mlx`, `llamacpp` or `auto` (default) for the chat |
| `STUDIO_MODEL_DIR` | use this model folder or `.gguf` file for the chat instead of the one chosen in the app |
| `STUDIO_LLAMA_SERVER` | path to a `llama-server` of your own |
| `STUDIO_LLAMA_GPU_LAYERS` | layers of the chat model on the graphics card. Default, also `auto`: as many as fit, the rest runs on the processor. `all`: every layer, even if it does not fit; a number: that many; `0`: processor only |
| `STUDIO_LLAMA_ARGS` | extra `llama-server` options |
| `STUDIO_LLM_MMPROJ` | `none` turns off image input for GGUF models |
| `STUDIO_IMAGE_ENGINE` | `drawthings`, `sdcpp` or `auto` (default: Draw Things on a Mac, stable-diffusion.cpp elsewhere) |
| `STUDIO_SDCPP_BIN` | path to an `sd-cli` of your own |
| `STUDIO_SDCPP_ARGS` | extra `sd-cli` options (network options are refused) |
| `STUDIO_EMBED_BACKEND` | `llamacpp` or `auto` (default), both the same |
| `STUDIO_EMBED_GPU_LAYERS` | the same for the knowledge model (default: like `STUDIO_LLAMA_GPU_LAYERS`) |
| `STUDIO_TRASH_DIR` | where "Move to Trash" puts models (default: the system's Trash) |

Studio never uses a `llama-server` or `sd-cli` from your `PATH` by itself.

## Updating

Studio never looks for updates by itself. **Settings › About & updates › Check for updates** asks GitHub once and shows the notes of the latest release. If nobody has looked for two months, Studio reminds you once; it asks GitHub only when you click **Look now**. If an update did not work and Studio went back to the version before, a notice says so at the next start.

### Mac app and desktop app

They do not update themselves. After the check, Studio names the file for your computer and what to do with it:

1. Make a [backup](MANUAL.md#backup).
2. Download the new file and check it against `SHA256SUMS.txt`.
3. Quit Studio. Replace the app, or run the new installer. Your data stays where it is.
4. Open Studio. Your system does not know the new version yet and blocks it once more, as after the first installation:
   - **Mac:** go to **System Settings › Privacy & Security**, scroll down and click **Open Anyway**. macOS may also ask again about the microphone and notifications.
   - **Windows:** the blue SmartScreen window appears when you open the installer. Click "More info", then "Run anyway".

### Git installs (the one-line installer, or a clone on a release)

If your copy is a git checkout that sits exactly on a release tag and has no local changes, Studio offers **Update** after the check. It asks twice: once before it downloads and installs the new release, once before it restarts. The Mac app and the desktop app restart the server by themselves; in a terminal, start it again with `./start.sh` / `.\start.ps1`.

The same from a terminal. Studio may keep running; restart it afterwards. On Windows a running program cannot be replaced, so the last step happens when Studio starts again:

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

Chats, images, settings, models, engines and `desktop.json` are never touched, and no models are downloaded. If a step fails, for example because the internet connection is gone, nothing is lost: run the same command again, or click **Try again** in Settings. You can also go back (`./setup.sh --update --tag <previous release>`, in Settings **Back to the previous version**). If you just start Studio, it completes the update first; if that does not work, it goes back to the previous version by itself. New models of a release, if any, appear on the Models page.

| Exit code | Meaning |
|---|---|
| 0 | updated, or already up to date |
| 2 | wrong options, or the question could not be asked (no terminal and no `--yes`) |
| 3 | changed files in the checkout (commit, stash or undo them first) |
| 4 | not a git checkout, git missing, or not exactly on a release tag (a development checkout: update it with git yourself) |
| 5 | `git fetch` failed (offline?) |
| 6 | the release tag does not exist |
| 7 | uv is older than the release needs (nothing was changed), or `uv sync`, `npm ci` or the interface build failed |

The script also prints marker lines such as `::step fetch` and `::done v2.1.0`; the app reads them to show the progress.

### Development checkouts and other installs

On a branch (for example `main` with your own commits), update with git yourself:

```bash
git pull
./setup.sh --models none       # dependencies and interface; downloads no models
./mac-app/build.sh --install   # Mac, only if mac-app/ changed
```

A copy from a release archive (no `.git`) cannot update itself, and the one-line installer keeps it as it is. Quit Studio, move the folder `website` in your `STUDIO_HOME` to the Trash and run the one-line installer again. Your chats, images and models lie beside that folder, not in it.

## Uninstalling

1. Quit Studio (⌘Q in the Mac app, Quit in the desktop app's tray, `Ctrl+C` in the terminal).
2. Remove the app. Mac: move Cloudfree to the Trash. Windows: Settings › Apps › Cloudfree Studio › Uninstall. Linux: delete the AppImage, or `sudo apt remove cloudfree-studio`.
3. Move `STUDIO_HOME` to the Trash. **It contains your chats and images**, so save what you want to keep first.
4. Move the folder with the checksums of the engines and the chosen security mode to the Trash. Mac: `~/Library/Application Support/Cloudfree Studio Enterprise`. Linux: `~/.local/share/cloudfree-studio-enterprise`. Windows: `%LOCALAPPDATA%\Cloudfree Studio Enterprise`. **If you used Enterprise on a Mac or on Linux, the encrypted volume with all its data is in there.** Windows, if you used Enterprise, first: open PowerShell as administrator in the program folder and run `powershell -ExecutionPolicy Bypass -File enterprise-setup.ps1 -Action Remove`. It removes the scheduled tasks, keeps the encrypted drive and prints where it is. Do this before you uninstall the app.
5. If you set `STUDIO_MODELS_DIR`, delete that folder too.
6. Delete the repo folder, if you have one outside `STUDIO_HOME`.

To remove only a model, use **Move to Trash** on the Models page. On Windows, items over 1 GB go into a `.trash` folder next to them, because Windows would delete them for good. That frees no space until you delete the folder yourself; the Models page names it.

## Troubleshooting

| Message | Fix |
|---|---|
| `uv missing` / `Node.js/npm missing` | Mac: `brew install uv node`; Windows: the `winget` commands in step 2, then a new PowerShell window; Linux: uv and Node.js from their websites, see step 2 |
| Windows: "running scripts is disabled on this system" | start with `powershell -ExecutionPolicy Bypass -File .\setup.ps1` (or `powershell -ExecutionPolicy Bypass -File .\start.ps1`) |
| Windows: SmartScreen blocks the desktop app installer | "More info" › "Run anyway" (the installer is not code-signed); compare it with `SHA256SUMS.txt` first |
| checksum mismatch | run setup again; the broken part is discarded and downloaded again. If it persists, do not work around it: report it as an issue |
| download stops | run it again (or Resume on the Models page); it continues where it stopped |
| "Not enough free space: … needed, … free" | free space on the drive of `STUDIO_HOME`, or choose a smaller set |
| "A server already answers on port 8790" | another Studio is still running: quit it there |
| the line at the bottom left says "Chat ready, local only" although you have an image model | click it: the row of the image engine names the cause. `./setup.sh --verify` / `.\setup.ps1 -Verify` shows what is missing |
| Linux: stable-diffusion.cpp says glibc is too old | the builds need Ubuntu 24.04, Debian 13, Fedora 40 or newer |
| Linux: images or chat run on the processor despite a graphics card | click the model display above the chat: it names the cause (see [HARDWARE.md](HARDWARE.md#which-engine-build-studio-picks)). Install the GPU driver and, for the Vulkan builds, the Vulkan loader (`libvulkan1`). Then delete the engine on the Models page and download it again |
| Windows: "DLL not found" from an engine | update the graphics driver; for NVIDIA CUDA builds, Studio installs the CUDA runtime next to the engine itself |
| memory display "elevated", the computer gets slow | close other large apps; unload the chat model from the model pill |
| "No chat model installed" | open **Models** and download one, or run setup |

More in the [manual](MANUAL.md#troubleshooting-image-engine).
