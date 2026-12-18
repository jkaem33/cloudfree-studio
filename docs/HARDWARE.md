# Hardware: what runs where

This page lists which Cloudfree Studio features run on which computer, which engine build Studio picks for which graphics card, and how much memory each model needs. It also says plainly what has been tested and what has not.

**Short version:** a Mac with Apple silicon is the reference machine and is tested for real. Windows 10/11 and Linux on x64 PCs get chat, images, upscaling and knowledge from version 2.0 on, through llama.cpp and stable-diffusion.cpp. That PC path has **not been tested on real PC hardware yet**. It is tested with fake engines on every change and against the real engine programs in GitHub Actions, on runners without a graphics card.

## Features per system

| | Mac, Apple silicon | Windows 10/11 x64 | Linux x64 | Windows / Linux on arm64 |
|---|---|---|---|---|
| Chat | MLX (or llama.cpp with GGUF) | llama.cpp (GGUF) | llama.cpp (GGUF) | llama.cpp, processor only |
| Images (draft, final, variants, edit, retouch) | Draw Things engine, Qwen Image 2.1 | stable-diffusion.cpp | stable-diffusion.cpp | – (no stable-diffusion.cpp build) |
| Upscaling | Real-ESRGAN ×2, ×4 | Real-ESRGAN ×4 (×2 = ×4, then scaled down) | as Windows | – |
| Knowledge from your folders | llama.cpp embeddings (Metal) | llama.cpp embeddings | llama.cpp embeddings | llama.cpp embeddings |
| Dictation (Whisper) | yes | – | – | – |
| Helper model (prompt helper, image descriptions while idle) | yes | – | – | – |
| App | Mac app "Cloudfree" (Swift) | desktop app (Tauri, .msi / .exe) | desktop app (Tauri, .AppImage / .deb) | browser only (no installer built) |
| Setup | `./setup.sh` | `.\setup.ps1` | `./setup.sh` | `.\setup.ps1` / `./setup.sh` |
| Tested on real hardware | yes (M5, 32 GB) | no | no | no |

Features that do not run on a system are not hidden silently: the server reports them in `GET /api/status` → `features` with a reason (for example "Dictation needs a Mac with Apple silicon in this version"), and the interface shows that reason.

Intel Macs are not supported. 32-bit Windows is not supported.

## Which engine build Studio picks

`setup.ps1`, `setup.sh` and the app's model manager use the same code for this (`hardware.llama_build` and `catalog.sdcpp_build` in `server/src/studio_server/`), so they always agree. All builds are the official release builds of the upstream projects, pinned to one release and checked by sha256 (see the model catalog `server/src/studio_server/catalog.json`).

**Chat and knowledge: llama.cpp** (release b13368)

| Graphics card | Windows x64 | Linux x64 |
|---|---|---|
| NVIDIA, driver 580 or newer | CUDA 13.5 (with the CUDA runtime from the same release) | CUDA 13.5 |
| NVIDIA, driver 551–579 (Windows) / 570–579 (Linux) | CUDA 12.4 (with the CUDA runtime) | CUDA 12.8 |
| NVIDIA with an older driver | Vulkan | Vulkan (needs the Vulkan loader) |
| AMD or Intel | Vulkan | Vulkan (needs the Vulkan loader) |
| none, or no Vulkan loader on Linux | CPU | CPU |
| arm64 | CPU | CPU |

On a Mac with Apple silicon it is the macOS arm64 build (Metal); there it runs the knowledge search, and GGUF chat models if you choose one (the chat uses MLX by default).

**Images: stable-diffusion.cpp** (release master-1257-9496c7b)

| Graphics card | Windows x64 | Linux x64 |
|---|---|---|
| NVIDIA, driver 572 or newer | CUDA 12 (CUDA 12.8; the CUDA runtime comes as a second download) | Vulkan (there is no official Linux CUDA build) |
| NVIDIA with an older driver | Vulkan | Vulkan |
| AMD or Intel | Vulkan | Vulkan (needs the Vulkan loader) |
| none | CPU (slow) | CPU (slow) |

The CUDA and Vulkan builds also contain the CPU code, and the CPU code picks the best instruction set (SSE, AVX2, AVX-512) when it starts.

Notes:
- **Vulkan on Linux** needs the system's `libvulkan.so.1` (package `libvulkan1` on Debian/Ubuntu, `vulkan-loader` on Fedora/Arch) and a GPU driver with Vulkan support (Mesa RADV for AMD, Mesa ANV for Intel, the NVIDIA driver). Without the loader, Studio uses the CPU builds.
- **Linux builds of stable-diffusion.cpp** are made on Ubuntu 24.04. They probably need glibc 2.38 or newer (Ubuntu 24.04, Debian 13, Fedora 40 or newer). On older systems sd-cli does not start, and Studio says that the system's C library (glibc) is too old instead of rendering.
- **llama.cpp CUDA on Linux** needs the CUDA runtime libraries (`libcudart`, `libcublas` of the matching CUDA major version). The catalog does not ship them for Linux yet (on Windows it does). Without them, `llama-server` quietly runs on the processor. Install the CUDA runtime from your distribution's or NVIDIA's packages (the CUDA toolkit is not needed in full). The chat works either way.
- **Changing the graphics card or the driver:** the build is chosen at install time. After installing a GPU driver, delete the engine on the Models page (it goes to the Trash) and download it again, so Studio picks the GPU build.
- **AMD on Linux and Windows** uses Vulkan, not ROCm. ROCm builds exist upstream but are not in the catalog.

## Memory per model

Studio keeps only one large model loaded at a time (chat model or image model, never both), so the largest model decides what a computer needs. The model manager shows for every model how well it fits this computer: "Fits", "Tight fit", "Partly on the processor", "Processor only" or "Too large".

**Chat (GGUF, llama.cpp)**

| Model | Download | Memory to run | RAM (minimum / recommended) | Fully on the GPU from |
|---|---|---|---|---|
| Qwen3.5 2B Q4_K_M | 1.3 GB | ~2.4 GB | 4 / 8 GB | 3 GB graphics memory |
| Qwen3.5 4B Q4_K_M | 3.4 GB | ~4.7 GB | 8 / 16 GB | 6 GB |
| Qwen3.5 9B Q4_K_M | 6.6 GB | ~8 GB | 16 / 24 GB | 10 GB (an 8 GB card runs it partly on the processor) |
| Qwen3.6 35B-A3B UD-Q4_K_M | 23.0 GB | ~25 GB | 32 / 48 GB | 28 GB (a 24 GB card holds most of it) |

"Memory to run" is the weights plus 5 % and 1 GB for the context, the rule `hardware.needed_bytes` uses. Studio plans with at most 90 % of the graphics memory and 60 % of the RAM for a model that runs on the processor.

**Images (stable-diffusion.cpp)**

| Model | Download | RAM | GPU memory (estimate) | License | Recommended by setup |
|---|---|---|---|---|---|
| Z-Image Turbo (GGUF 4-bit) | 6.7 GB | 8 GB, better 16 GB | ~6 GB | Apache-2.0 | yes, when it fits |
| FLUX.2 klein 4B (GGUF 8-bit), can edit | 7.1 GB | 8 GB, better 16 GB | ~6.5 GB | Apache-2.0 | no (optional) |
| Qwen Image 2.1 (GGUF 4-bit), can edit | 15.3 GB | 16 GB, better 32 GB | ~7.5 GB | Qwen Research License | no (optional, needs your consent) |
| Qwen Image 2.1 (GGUF 8-bit) | 25.9 GB | 32 GB, better 48 GB | ~11 GB | Qwen Research License | no (optional, needs your consent) |
| Real-ESRGAN ×4 (upscaling) | 67 MB | – | – | BSD-3-Clause | yes, with an image model |

stable-diffusion.cpp loads the text encoder, the image model and the image decoder one after another. When they do not fit the graphics memory together, Studio passes `--offload-to-cpu`: the parts wait in RAM and only the running part moves to the GPU. That is why an 8 GB card can run models that are larger than 8 GB in total. The GPU memory column is an estimate of the largest part plus working memory at about 1 megapixel; it has not been measured on real cards.

**Knowledge:** Qwen3-Embedding 0.6B (GGUF Q8_0, 0.64 GB download, about 1.5 GB while indexing) runs in its own small llama.cpp server next to the chat, on every system (on a Mac with the Metal build, next to the MLX chat). It is part of the extras (`-NoExtras` / `--no-extras` leaves it out).

## Examples: what setup recommends

These come from the catalog code (`catalog.recommend`) for typical computers; `.\setup.ps1 -List` or `./setup.sh --list` shows the real answer for yours.

| Computer | Chat | Images | Download |
|---|---|---|---|
| Windows, 32 GB, RTX 3060 12 GB (driver 580) | Qwen3.5 9B on CUDA 13.5 | Z-Image Turbo on CUDA 12 | ~16 GB |
| Windows, 16 GB, RTX 4060 8 GB (driver 566) | Qwen3.5 4B on CUDA 12.4 | Z-Image Turbo on Vulkan | ~12 GB |
| Windows, 32 GB, Radeon RX 7800 XT 16 GB | Qwen3.5 9B on Vulkan | Z-Image Turbo on Vulkan | ~14 GB |
| Linux, 32 GB, RTX 3060 12 GB (driver 580) | Qwen3.5 9B on CUDA 13.5 | Z-Image Turbo on Vulkan | ~14 GB |
| Windows or Linux, 16 GB, no graphics card | Qwen3.5 2B on the CPU | none recommended (can be added, slow) | ~2 GB |
| Mac with Apple silicon, 32 GB | Qwen3.6 35B-A3B (MLX) | Qwen Image 2.1 (Draw Things) | ~49 GB |

On a computer without a graphics card, setup does not recommend an image model, because one image takes minutes on the processor. You can still add one on the Models page.

## Speed classes

These are rough classes to set expectations, not measurements. Nothing on the PC side has been measured on real hardware yet; the app replaces its guide values with your own measured times after the first runs.

| Class | Chat | One draft image (Z-Image Turbo, 1216×896) |
|---|---|---|
| Model fits the graphics memory (CUDA or Vulkan) | fast, comparable to cloud chat | guide value ~20 s |
| Model partly on the GPU, rest in RAM | usable, noticeably slower | slower; depends on the PCIe bus |
| Processor only | slow; small models (2B, 4B) are usable | guide value ~6 min |
| Mac M5, 32 GB (measured) | ~50 tokens/s with Qwen3.6 35B-A3B | ~45 s with Qwen Image 2.1 |

The guide values per model and preset are in the catalog (`sdcpp.presets.*.guide_seconds`).

## What is tested, and how

| What | How | Where |
|---|---|---|
| Mac: everything | for real, by hand, on a MacBook Air M5 with 32 GB | the developer's Mac. Exception: knowledge on llama.cpp (Metal), new after 2.1.0, is so far tested only with the fake `llama-server` on the Mac and with the real one on Linux |
| Server and interface logic on every system | unit tests with fake engines (fake `llama-server`, fake `sd-cli`, fake Windows API) | locally and in GitHub Actions |
| llama.cpp chat | the real `llama-server` with a small GGUF model, CPU build | GitHub Actions (Linux and Windows) |
| llama.cpp knowledge | the real `llama-server --embedding` with Qwen3-Embedding 0.6B | GitHub Actions (Linux) |
| stable-diffusion.cpp | the real `sd-cli` (CPU build) renders a small test image and upscales it | GitHub Actions (Linux and Windows) |
| Server on Windows | starts, answers `/api/status`, stops through `POST /api/app/shutdown` | GitHub Actions (Windows) |
| Desktop app | builds the installers and runs the unit tests on Windows and Linux; on Linux also a start against a fake Studio under Xvfb (not blocking yet) | GitHub Actions; never on a real PC so far |

Not tested at all so far: any real graphics card on Windows or Linux (CUDA, Vulkan), the desktop app on a real desktop, the installers on a real PC, and long runs on a laptop battery. GitHub's standard runners have no GPU, so CI uses the CPU builds only. Reports from real PCs are very welcome (see [CONTRIBUTING.md](../CONTRIBUTING.md)).

## Honest limits in 2.0

- **Dictation and the helper model need a Mac.** Whisper and the helper model run on MLX, which exists only for Apple silicon.
- **Windows path length:** most Windows programs still stop at 260 characters per path. Keep `STUDIO_HOME` short (the default `%LOCALAPPDATA%\CloudfreeStudio` is fine; `setup.ps1` warns above 100 characters).
- **Deleting on Windows:** Studio never deletes for good. It uses the Recycle Bin only when that is safe (items up to 1 GB, and no bigger than the Recycle Bin size you set, on a fixed drive with the Recycle Bin switched on); everything else, such as a model folder, is moved into a `.trash` folder next to it. That frees no space until you delete the folder yourself; the Models page says where it is.
- **Memory figures** on Linux (Pss) and Windows (private bytes) cover the processes' RAM, not the graphics memory.
- **Keep-awake:** Windows uses the system's "keep awake" call; Linux needs `systemd-inhibit` (logind). Without it, a long job can be interrupted by sleep.
- **Network self-test:** uses `lsof` on Linux (install it if missing) and `netstat` on Windows.
- **Unsigned installers:** the desktop app installers are not code-signed. Windows SmartScreen warns on first start (see [INSTALL.md](INSTALL.md#desktop-app-windows-and-linux)).
- **stable-diffusion.cpp** publishes only rolling releases; the catalog pins one build. Settings for steps and guidance per model follow the upstream docs and model cards and are not tuned on real PCs yet.
