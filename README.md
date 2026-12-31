<p align="center"><b>English</b> · <a href="README.de.md">Deutsch</a></p>

<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/logo-light.svg">
    <img src="docs/assets/logo-light.svg" width="440" alt="Cloudfree Studio">
  </picture>
</h1>

<p align="center">
  Private AI on your own computer: chat, images, video, voice and music.<br>
  No account, no cloud. On a Mac, on Windows and on Linux.
</p>

<p align="center">
  <a href="https://github.com/jkaem33/cloudfree-studio/releases/latest"><img src="https://img.shields.io/github/v/release/jkaem33/cloudfree-studio?label=release" alt="Latest release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-blue" alt="License: Apache 2.0"></a>
  <a href="https://github.com/jkaem33/cloudfree-studio/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/jkaem33/cloudfree-studio/ci.yml?branch=main&label=CI" alt="CI status"></a>
</p>

<p align="center">
  <a href="docs/INSTALL.md">Install</a> ·
  <a href="docs/HARDWARE.md">Hardware</a> ·
  <a href="docs/MANUAL.md">Manual</a> ·
  <a href="AGENTS.md">Install with an AI agent</a> ·
  <a href="SPEC.md">Architecture</a> ·
  <a href="CHANGELOG.md">Changelog</a>
</p>

https://github.com/user-attachments/assets/b925e0d4-d6bb-49f1-aa9e-b46aeed9b882

<p align="center"><sub>Launch trailer: 45 seconds, with music, in German. It shows the screens of version 3.0 in a 3D scene. The answers and the picture were made on a Mac by Qwen3.5 and Qwen Image 2.1 Turbo; the waiting time for the picture is cut.</sub></p>

---

## What it is

Cloudfree Studio runs AI models on the computer in front of you. Your chats, documents and pictures stay there.

- **Chat** with a local language model. You can add documents (PDF, also scanned, Word, Excel, text, CSV and code) and images, see the documents as they look beside the chat, let it answer from your own folders with sources, go back to earlier answers, bring chats over from ChatGPT or Claude, and export to Word, Excel, PowerPoint, Markdown or HTML.
- **Images:** from a prompt or your own photo in one step. With variants, retouching, enlarging, storyboards, projects, and a night shift that works through a list of ideas while the computer is plugged in.
- **Workspace:** let an agent read a folder and propose changes that you accept one by one, compare texts and code, read the text in pictures and scans, run several steps one after another or on a schedule, combine image layers, cut clips on a timeline, transcribe and speak text, write melodies.
- **Video:** short clips from a sentence or one of your pictures, made in the background; films from your pictures with movement and music, without any model; changing a picture or clip with a guide image. On a PC it was tested only with a stand-in for the video engine, not yet with the real models or on a real PC.

What runs on your computer depends on its memory and graphics card. The [hardware page](docs/HARDWARE.md) says so in detail, and the app shows for every model whether it fits. Many of the tools for video, voices and music are marked **Experimental** in the app: they work, but expect mistakes.

**Privacy.** The program answers only on this computer, and there is no telemetry. Studio uses the internet only after a click: to search for models, to download them, to check for updates and to install one. The ready-made apps also have an [Offline and an Enterprise mode](docs/MODES.md) that switch off even that.

**Good to know**

- The interface is in English or German, with a light and a dark appearance. A new Studio starts in German on a German computer, else in English; you can change it at the top of the settings.
- Only one large model is loaded at a time. After 15 minutes without use, Studio unloads the chat model.
- Other programs on the computer can use the chat model through a [local API](docs/LOCAL-API.md) (off by default).
- Some models may not be used commercially. The app shows this before the download, and [docs/LICENSES.md](docs/LICENSES.md) lists every license.

## Screenshots

<p align="center">
  <img src="docs/assets/demo.webp" width="840" alt="Animation: on the start page a question is typed into the chat and gets a two-sentence answer from the local Qwen model, then the image mode turns a short description into a picture of a black panther in dark water and opens it.">
</p>

<p align="center"><sub>The interface of version 4.0. The answer and the picture were made on a Mac with 32 GB by Qwen3.6 35B-A3B and Qwen Image 2.1 Turbo and are played back here. The waiting times are cut; the picture takes about a minute.</sub></p>

<table>
  <tr>
    <td width="50%"><img src="docs/assets/screenshot-chat.webp" alt="Chat view: a question about local AI and privacy, the answer of the local model below it, three suggested next questions, and the name of the model in the header."></td>
    <td width="50%"><img src="docs/assets/screenshot-image.webp" alt="Image viewer: a black panther in dark water with golden eyes, beside it the button Change this picture, a list with More like this, Make a video from it, Make larger and Download, then the prompt and a description written by Studio."></td>
  </tr>
  <tr>
    <td>Chat with a local model, with suggestions for the next question.</td>
    <td>Images in seconds to minutes, then change them, enlarge them or let them move.</td>
  </tr>
  <tr>
    <td colspan="2"><img src="docs/assets/screenshot-video.webp" alt="Video page: three finished videos, a panther that comes closer, steam above a cup of coffee and a sailing boat in the morning, below them the field for the next clip with format and length."></td>
  </tr>
  <tr>
    <td colspan="2">Short clips from a sentence or a picture, and films from your own pictures. The two clips were made by Wan 2.2 on the same Mac in 5 and 12 minutes.</td>
  </tr>
</table>

## Quick start

**Ready-made app.** From version 3.0 on, the [release page](https://github.com/jkaem33/cloudfree-studio/releases) has an app that contains everything except the models:

- **Mac** with Apple silicon and macOS 15 or later: `Cloudfree-<version>-macOS-arm64.zip`
- **Windows** x64: the `.exe` or `.msi` file; **Linux** x64: the `.AppImage` or `.deb` file

The files are not signed by Apple or Microsoft, so your system warns you at the first start. [INSTALL.md](docs/INSTALL.md) shows how to check the file and open it.

**From source, in one line.** You need [Node.js](https://nodejs.org) 20 or later, and on a Mac the Command Line Tools (`xcode-select --install`). The first line is for Mac and Linux, the second for Windows PowerShell. Read a script before you run it like this: [install.sh](install.sh), [install.ps1](install.ps1).

```bash
curl -LsSf https://raw.githubusercontent.com/jkaem33/cloudfree-studio/main/install.sh | sh
```

```powershell
irm https://raw.githubusercontent.com/jkaem33/cloudfree-studio/main/install.ps1 | iex
```

**From source, step by step** (Mac and Linux; for Windows see [INSTALL.md](docs/INSTALL.md#5-set-up)):

```bash
git clone https://github.com/jkaem33/cloudfree-studio.git
cd cloudfree-studio
./setup.sh
./start.sh
```

Then open `http://localhost:8790`. Setup picks models that fit your computer. That is about 42 GB on a Mac with 32 GB, 12 to 16 GB on a PC with a graphics card, and 2 GB on a PC without one.

**With an AI agent:** give it this repository and say "Set up Cloudfree Studio". [AGENTS.md](AGENTS.md) tells it every step and what it has to ask you.

**First steps:** the [manual](docs/MANUAL.md) starts with the first chat and the first image.

## Hardware

| | Chat, knowledge, dictation | Images | Video | Tested |
|---|---|---|---|---|
| Mac with Apple silicon, 32 GB or more | yes | yes | yes | on a MacBook Air M5 with 32 GB |
| Mac with Apple silicon, 8–24 GB | with smaller models | depends on the memory | depends on the memory | no |
| Windows 10/11 or Linux, x64 | yes | yes; slow without a graphics card | yes; without a graphics card a clip takes hours | only in GitHub Actions, without a graphics card; video only with a stand-in for the engine |
| Windows 11, arm64 | yes, on the processor | yes, very slow | yes; a clip takes hours | only in GitHub Actions, with tiny models; video not at all |
| Mac with an Intel processor | yes, on the processor | from macOS 26, slow | from macOS 26; a clip takes hours | only in GitHub Actions, with tiny models; video not at all |
| Linux, arm64 | yes, on the processor | yes, slow | yes; a clip takes hours | only in GitHub Actions, with tiny models; video not at all |
| 32-bit Windows | no | no | no | – |

32-bit Windows is the gap that remains: none of the engines has a build for it, and a 32-bit program can use at most 4 GB of memory, too little for these models.

Nobody has run Studio on a real PC with a graphics card yet. If you do, please [tell us](https://github.com/jkaem33/cloudfree-studio/issues/new?template=worked.yml) how it went.

## Layout

```
server/     Python server (FastAPI): chat, images, models, memory and battery logic
  src/studio_server/catalog.json   the catalog: every model and engine with source, size and sha256
web/        interface (React, TypeScript), built into server/static
mac-app/    native Mac app (Swift)
desktop/    desktop app for Windows and Linux (Tauri), built only in GitHub Actions
scripts/    portable build, security modes, checks, CI helpers
setup.sh, setup.ps1     install, download models, update
start.sh, start.ps1     start from a terminal
```

Your data is not in the repository but in its own folder, on a Mac in `~/Projekte/studio`. See [INSTALL.md](docs/INSTALL.md#4-choose-a-storage-location-optional).

## Documentation

For users:

- [docs/INSTALL.md](docs/INSTALL.md) – install, update, remove
- [docs/MANUAL.md](docs/MANUAL.md) – every feature, step by step
- [docs/HARDWARE.md](docs/HARDWARE.md) – what runs where
- [docs/MODES.md](docs/MODES.md) – Standard, Offline and Enterprise in the ready-made apps
- [docs/LOCAL-API.md](docs/LOCAL-API.md) – use the chat model from other programs
- [docs/LICENSES.md](docs/LICENSES.md) – licenses of the models and engines
- [SECURITY.md](SECURITY.md) – what is protected, what goes over the network, how to report a problem
- [SUPPORT.md](SUPPORT.md) – where to ask
- [CHANGELOG.md](CHANGELOG.md) – what changed

For developers:

- [CONTRIBUTING.md](CONTRIBUTING.md) and [AGENTS.md](AGENTS.md) – how to work on the code
- [SPEC.md](SPEC.md) – architecture and behavior in detail
- [DESIGN.md](DESIGN.md), [PRODUCT.md](PRODUCT.md) – design rules, product decisions
- [docs/CI.md](docs/CI.md), [docs/RELEASING.md](docs/RELEASING.md) – automatic checks and releases
- [mac-app/README.md](mac-app/README.md), [desktop/README.md](desktop/README.md) – the two apps
- [docs/ENTERPRISE.md](docs/ENTERPRISE.md) – an older separate package for organizations
- [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) – what the release files contain
- [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)

## License

Studio's own code is under the [Apache License 2.0](LICENSE); see also [NOTICE](NOTICE). The names "Cloudfree" and "Cloudfree Studio" and the logo are not covered by it. The release files also contain libraries of other projects, some of them under the GPL. From 3.0 on, each package as a whole is therefore passed on under the GPL-3.0, with its source code next to it: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Using it has no conditions. Models and engines have their own licenses: [docs/LICENSES.md](docs/LICENSES.md).
