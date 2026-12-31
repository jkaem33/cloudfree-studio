# Hardware: what runs where

This page says which features run on which computer, which engine build Studio picks for which graphics card, how much memory the models need, and what has been tested.

**In short:** a Mac with Apple silicon gets every feature. Windows and Linux PCs get chat, images, short videos, guided pictures, upscaling, knowledge, dictation, image descriptions and the voice tools. The PC side has **not been tested on a real PC yet**, only in GitHub Actions without a graphics card. Video and guided pictures on a PC were tested only with a stand-in for the engine, not yet with the real models ([details](#memory-for-video-guided-pictures-and-music)).

## Features per system

"–" means the feature is not available there. The app then says why.

| | Mac, Apple silicon | Windows 10/11 x64 | Linux x64 | Windows on arm64 | Linux on arm64 | Mac, Intel processor |
|---|---|---|---|---|---|---|
| Chat | MLX (or llama.cpp with GGUF) | llama.cpp (GGUF) | llama.cpp (GGUF) | llama.cpp, processor only | llama.cpp, processor only | llama.cpp, processor only |
| Images (from a prompt or photo, variants, edit, retouch) | Draw Things engine; Qwen Image 2.1 Turbo by default | stable-diffusion.cpp | stable-diffusion.cpp | Windows 11: stable-diffusion.cpp (x64 build, translated by Windows) | stable-diffusion.cpp (Studio's own build), processor only | macOS 26: stable-diffusion.cpp, processor only |
| Upscaling | Real-ESRGAN ×2, ×4 | Real-ESRGAN ×4 (×2 = ×4, then scaled down) | as Windows | Windows 11: as Windows x64 | as Linux x64 | macOS 26: as Windows |
| Knowledge from your folders | llama.cpp embeddings (Metal) | llama.cpp embeddings | llama.cpp embeddings | llama.cpp embeddings | llama.cpp embeddings | llama.cpp embeddings |
| Dictation (Whisper) | yes (MLX) | yes, processor | as Windows | yes, processor | yes, processor | yes, processor |
| Helper model (chat titles, prompt helper; image descriptions while idle) | yes (MLX) | with Qwen3.5 4B or 2B (GGUF), processor; descriptions need the 4B | as Windows | as Windows x64 | as Windows x64 | as Windows |
| Clip from text or a first picture (Video) | Wan 2.1, Wan 2.2 | Wan 2.1, Wan 2.2 | as Windows | Windows 11: as Windows x64 | as Linux x64 | macOS 26: as Windows |
| Film from your pictures with movement and music (Video), no model | yes | yes | yes | yes | yes | yes |
| Image comparison and LoRA styles (Workspace) | yes; styles for Qwen Image 2.1 (`.ckpt`) | yes; styles for the image model in use (`.safetensors`) | as Windows | Windows 11: as Windows x64 | as Linux x64 | macOS 26: as Windows |
| Guided pictures and clips | ControlNet (6 kinds), FLUX.2 Klein, Wan 2.2 | ControlNet Canny, Depth and OpenPose, FLUX.2 klein, Qwen Image 2.1; clips frame by frame, up to 240 frames | as Windows | Windows 11: as Windows x64 | as Linux x64 | macOS 26: as Windows |
| Restoring detail with SeedVR2, MiniMax H3 | yes | – | – | – | – | – |
| Text recognition (OCR) and cutting out a subject | yes (Apple Vision) | with models from Models, on the processor | as Windows | as Windows x64 | as Windows x64 | yes (Apple Vision) |
| Lip sync (Wav2Lip, processor) | yes | with YuNet to find the faces | as Windows | as Windows x64 | as Windows x64 | yes |
| Speech, transcription, speaker turns, singing voice, separating vocals (processor) | yes | yes | yes | yes | yes | yes |
| Score editor, timeline, layers, texts and code, workflows | yes | yes | yes | yes | yes | yes |
| Security modes Offline and Enterprise (packaged apps) | yes | yes; Enterprise needs Pro, Enterprise or Education | yes; Enterprise needs gocryptfs, Ubuntu 24.04 and later need the .deb | – | – | – |
| Ready-made app | Mac app (macOS 15 or later) | desktop app (.msi, .exe) | desktop app (.AppImage, .deb) | none, use the browser | none, use the browser | none, use the browser or build your own (`./mac-app/build.sh`) |
| Setup | `./setup.sh` | `.\setup.ps1` | `./setup.sh` | `.\setup.ps1` | `./setup.sh` | `./setup.sh` |
| Tested on real hardware | yes (M5, 32 GB) | no | no | no | no | no |

**arm64 and Intel Macs:** everything runs on the processor, so expect small chat models and minutes per picture, and hours for a clip. GitHub Actions installs Studio on such computers, chats, and renders and enlarges a small picture with tiny models. Video and guided pictures have not run there, and nobody has measured the speed.

- **Windows on arm64:** stable-diffusion.cpp has no build for it. Studio uses the x64 build, which Windows 11 translates. Windows 10 on arm64 cannot do that.
- **Mac with an Intel processor:** the official stable-diffusion.cpp build needs macOS 26. With macOS 15 you get everything else. The last official llama.cpp build for these Macs is b13171, a little older than the one for other computers; newer chat models may need a newer one.
- **Linux on arm64:** stable-diffusion.cpp has no official build for it. Studio builds it itself in GitHub Actions, from the unchanged source of the same release ([workflow](../.github/workflows/engine-linux-arm64.yml)). Like the x64 build it needs glibc 2.38 or newer (Ubuntu 24.04, Debian 13, Raspberry Pi OS based on Debian 13).

**32-bit Windows is not supported:** none of the engines has a build for it, and a 32-bit program can use at most 4 GB of memory, too little for the models.

**Dictation, helper model and image descriptions on a PC** run on the processor, so that they never take graphics memory from the chat or an image. They are not yet tested on real PC hardware, and their speed is not measured.

- **Dictation** uses Whisper Small (0.4 GB, recommended) or Whisper Turbo (1 GB, fewer mistakes, for a strong processor). Choose between them on the Models page. The microphone was not tried inside the desktop app; a browser at `http://localhost:8790` can record.
- **Helper model:** Studio uses a small chat model that is installed: Qwen3.5 4B (GGUF), else Qwen3.5 2B (GGUF), in a second llama.cpp process. It never downloads one for this. If setup chose Qwen3.5 9B for your computer, add Qwen3.5 4B on the Models page. Qwen3.5 2B cannot look at pictures.
- Before loading, Studio checks the free memory: about 5 GB for Qwen3.5 4B, 1.4 GB for Whisper Small, 2.4 GB for Whisper Turbo.

## Which engine build Studio picks

`setup.ps1`, `setup.sh` and the app's model manager use the same code for this (`hardware.llama_build` and `catalog.sdcpp_build` in `server/src/studio_server/`), so they always agree. All builds are the official release builds of the upstream projects (one exception: stable-diffusion.cpp for Linux on arm64), pinned to one release and checked by sha256 (see the model catalog `server/src/studio_server/catalog.json`).

**Chat and knowledge: llama.cpp** (release b13368; on a Mac with an Intel processor b13171, the last one with a build for it)

| Graphics card | Windows x64 | Linux x64 |
|---|---|---|
| NVIDIA, driver 580 or newer | CUDA 13.5 (with the CUDA runtime from the same release) | CUDA 13.5 (with the CUDA runtime) |
| NVIDIA, driver 551–579 (Windows) / 570–579 (Linux) | CUDA 12.4 (with the CUDA runtime) | CUDA 12.8 (with the CUDA runtime) |
| NVIDIA with an older driver | Vulkan | Vulkan (needs the Vulkan loader) |
| AMD or Intel, also built-in graphics | Vulkan | Vulkan (needs the Vulkan loader) |
| none, or no Vulkan loader on Linux | CPU | CPU |
| arm64 | CPU | CPU |

On a Mac with Apple silicon it is the macOS arm64 build (Metal); there it runs the knowledge search, and GGUF chat models if you choose one (the chat uses MLX by default). On a Mac with an Intel processor it is the CPU build: it does not use the graphics card.

**Images: stable-diffusion.cpp** (release master-1257-9496c7b)

| Graphics card | Windows x64 | Linux x64 |
|---|---|---|
| NVIDIA, driver 572 or newer | CUDA 12 (CUDA 12.8; the CUDA runtime comes as a second download) | Vulkan (there is no official Linux CUDA build) |
| NVIDIA with an older driver | Vulkan | Vulkan |
| AMD or Intel, also built-in graphics | Vulkan | Vulkan (needs the Vulkan loader) |
| none | CPU (slow) | CPU (slow) |
| arm64 | the x64 CPU build, translated by Windows 11 (very slow) | CPU, built by Studio (slow) |

On a Mac with an Intel processor and macOS 26 it is the official macOS build, which contains both processor types. Studio keeps it on the processor.

The CUDA and Vulkan builds also contain the CPU code, and the CPU code picks the best instruction set (SSE, AVX2, AVX-512) when it starts.

Notes:
- **Built-in graphics** (Intel UHD and Iris, AMD Radeon Graphics) report 128 MB to 2 GB of their own memory and compute in the normal RAM. Below 3 GB of graphics memory, Studio therefore recommends models and names picture times as for a computer without a graphics card. Only the engine builds stay the ones for the graphics. Built-in graphics that own a large part of the memory (AMD Strix Halo) count as a graphics card.
- **Intel graphics cards (Arc) on Linux:** Studio cannot read their memory there. It recommends models and names picture times as for a computer without a graphics card, although the engines use the card.
- **Vulkan on Linux** needs the system's `libvulkan.so.1` (package `libvulkan1` on Debian/Ubuntu, `vulkan-loader` on Fedora/Arch) and a GPU driver with Vulkan support (Mesa RADV for AMD, Mesa ANV for Intel, the NVIDIA driver). Without the loader, Studio uses the CPU builds.
- **Linux builds of stable-diffusion.cpp** are made on Ubuntu 24.04. They probably need glibc 2.38 or newer (Ubuntu 24.04, Debian 13, Fedora 40 or newer). On older systems sd-cli does not start, and Studio says that the system's C library (glibc) is too old instead of rendering.
- **llama.cpp CUDA on Linux** needs the CUDA runtime libraries (`libcudart`, `libcublas`, `libcublasLt`). Studio downloads them with the engine, from the same llama.cpp release (0.4–0.6 GB), and does not touch the system. `libcuda.so.1` comes with the NVIDIA driver. An engine installed with version 3.4.0 or older lacks the runtime: move llama.cpp to the Trash on the Models page and download it again.
- **The chat runs on the processor despite a graphics card:** llama.cpp says nothing about this itself. On Linux, Studio therefore asks the engine for its graphics cards before it loads the chat model. If a CUDA or Vulkan build finds none, the chat still works, and the model display above the chat and **Settings** name the cause: the CUDA runtime is missing, the NVIDIA driver is missing, or there is no usable card.
- **Changing the graphics card or the driver:** the build is chosen at install time. After installing a GPU driver, delete the engine on the Models page (it goes to the Trash) and download it again, so Studio picks the GPU build.
- **AMD on Linux and Windows** uses Vulkan, not ROCm. ROCm builds exist upstream but are not in the catalog.

## Memory per model

Studio keeps only one large model loaded at a time, so the largest model decides what a computer needs. The Models page says for every model how it runs on this computer: "Runs well here", "Runs, but it is tight", "Runs more slowly here" (partly on the graphics card), "Runs slowly here" (processor only), "Runs here without a graphics card too" (a chat model small enough for the processor), "Too large for this computer" or "Not for this computer".

**Chat (GGUF, llama.cpp)**

| Model | Download | Memory to run | RAM (minimum / recommended) | Fully on the GPU from |
|---|---|---|---|---|
| Qwen3.5 2B Q4_K_M | 1.3 GB | ~2.4 GB | 4 / 8 GB | 4 GB graphics memory (a 3 GB card runs it partly on the processor) |
| Qwen3.5 4B Q4_K_M | 3.4 GB | ~4.7 GB | 8 / 16 GB | 6 GB |
| Qwen3.5 9B Q4_K_M | 6.6 GB | ~8 GB | 16 / 24 GB | 10 GB (an 8 GB card runs it partly on the processor) |
| Qwen3.6 35B-A3B UD-Q4_K_M | 23.0 GB | ~25 GB | 32 / 48 GB | 28 GB (a 24 GB card holds most of it) |

"Memory to run" is the weights plus 5 % and 1 GB for the context, the rule `hardware.needed_bytes` uses. Studio plans with at most 90 % of the graphics memory and 60 % of the RAM for a model that runs on the processor.

**A chat model larger than the graphics memory is split:** llama.cpp puts as many layers on the card as its free memory holds when the model loads, keeps about 1 GB of it free, and computes the rest on the processor. The length of the context stays the same. If other apps use the card, more of the model runs on the processor, and answers come more slowly. The knowledge model works the same way. `STUDIO_LLAMA_GPU_LAYERS` sets the number of layers yourself ([INSTALL.md](INSTALL.md#environment-variables)); a model that then does not fit does not load. This splitting is not yet tested on a real graphics card.

**Images (stable-diffusion.cpp)**

| Model | Download | RAM | GPU memory (estimate) | License | Recommended by setup |
|---|---|---|---|---|---|
| Z-Image Turbo (GGUF 4-bit) | 6.7 GB | 8 GB, better 16 GB | ~6 GB | Apache-2.0 | yes, when it fits |
| FLUX.2 klein 4B (GGUF 8-bit), can edit | 7.1 GB | 8 GB, better 16 GB | ~6.5 GB | Apache-2.0 | no (optional) |
| Qwen Image 2.1 Turbo (GGUF 4-bit), can edit | 11.1 GB | 16 GB, better 32 GB | ~7.5 GB | Qwen Research License | no (optional, needs your consent) |
| Qwen Image 2.1 Turbo (GGUF 8-bit) | 18.2 GB | 32 GB, better 48 GB | ~11 GB | Qwen Research License | no (optional, needs your consent) |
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
| Linux, 32 GB, RTX 3060 12 GB (driver 580) | Qwen3.5 9B on CUDA 13.5 | Z-Image Turbo on Vulkan | ~15 GB |
| Windows or Linux, 16 GB, no graphics card | Qwen3.5 2B on the CPU | none recommended (can be added, slow) | ~2 GB |
| Windows or Linux, 16 GB, built-in graphics (Intel UHD, Iris Xe, Radeon Graphics) | Qwen3.5 2B on Vulkan | none recommended (can be added, slow) | ~2 GB |
| Mac with an Intel processor, 16 GB | Qwen3.5 2B on the CPU | none recommended (can be added with macOS 26, slow) | ~2 GB |
| Mac with Apple silicon, 32 GB | Qwen3.6 35B-A3B (MLX) | Qwen Image 2.1 Turbo (Draw Things) | ~42 GB |

On a computer without a graphics card, setup does not recommend an image model, because one image takes minutes on the processor. You can still add one on the Models page: it marks the quickest one as "Best choice here" and says for each how long one image takes. Voices, dictation, the knowledge search and the models that look at pictures run on the processor on every computer, so they are no slower without a graphics card.

## Speed classes

These are rough classes to set expectations, not measurements. Nothing on the PC side has been measured on real hardware yet; the app replaces its guide values with your own measured times after the first runs.

| Class | Chat | One image (Z-Image Turbo, 1216×896) |
|---|---|---|
| Model fits the graphics memory (CUDA or Vulkan) | fast | guide value ~30 s |
| Model partly on the GPU, rest in RAM | usable, noticeably slower | slower; depends on the PCIe bus |
| Processor only, or built-in graphics | slow; small models (2B, 4B) are usable | guide value ~9 min |
| Mac M5, 32 GB (measured) | ~50 tokens/s with Qwen3.6 35B-A3B | ~45 s with Qwen Image 2.1 Turbo |

The guide values per model and preset are in the catalog (`sdcpp.presets.*.guide_seconds`).

## What is tested, and how

| What | How | Where |
|---|---|---|
| Mac: chat, images with Qwen Image 2.1 Turbo, dictation, helper model | by hand with the real models | a MacBook Air M5 with 32 GB |
| Mac: every other model | the Models page shows it per entry. **Tested here** means that Studio has produced something with this model on this computer. **Compatible** means only that format, parts and engine match | your computer |
| Server and interface on every system | automatic tests with stand-ins for the engines | locally and in GitHub Actions |
| llama.cpp chat | the real `llama-server` with a small model, processor only | GitHub Actions (Linux and Windows, x64 and arm64; Macs with an Intel processor) |
| llama.cpp knowledge | the real `llama-server --embedding` | GitHub Actions (Linux) |
| stable-diffusion.cpp | the real `sd-cli` renders and enlarges a small image, processor only | GitHub Actions (Linux and Windows, x64 and arm64; Mac with an Intel processor and macOS 26) |
| Packaged server | starts from the finished package and answers | GitHub Actions (Mac, Windows, Linux) |
| Desktop app | installers are built, unit tests run; on Linux it also starts against a stand-in | GitHub Actions |

**Not tested at all:** a real graphics card on Windows or Linux, a person's own arm64 PC or Intel Mac, video and guided pictures on those, dictation, the helper model and image descriptions with the real models on a PC, the desktop app and the installers on a real PC, long runs on a PC laptop's battery, MiniMax H3 (it needs 64 GB of free memory). If Studio ran on yours, please [say so in two minutes](https://github.com/jkaem33/cloudfree-studio/issues/new?template=worked.yml).

## Known limits

- **Deleting on Windows:** Studio never deletes models for good. Items up to 1 GB go to the Recycle Bin; larger ones go into a `.trash` folder next to them. That frees no space until you delete the folder yourself. The Models page names it.
- **Path length on Windows:** many programs stop at 260 characters. Keep `STUDIO_HOME` short.
- **Memory figures** on Linux and Windows cover the memory of the processes, not of the graphics card.
- **Keep-awake on Linux** needs `systemd-inhibit`. Without it, sleep can interrupt a long job.
- **Network self-test** needs `lsof` on Linux.
- **Unsigned installers:** Windows warns at the first start, see [INSTALL.md](INSTALL.md#desktop-app-windows-and-linux).

## Memory for video, guided pictures and music

Before a job starts, Studio checks that this much memory is available. The values come from the catalog. They are planning values with a reserve, not measurements.

| Package | Download | Available memory |
|---|---|---|
| Wan 2.1 T2V 1.3B | 8.7 GB | 14 GiB |
| Wan 2.2 TI2V 5B | 13.7 GB | 16 GiB |
| MiniMax H3 Ref2VA | 58 GB | 64 GiB |
| FLUX.2 Klein 4B, Klein Base 4B (MLX) | 16 GB each | 20 GiB |
| FLUX.2 Klein 4B (Draw Things) | 7.8–8.7 GB | 16 GiB |
| Z-Image Turbo (Draw Things) | 9.6–11.1 GB | 16 GiB |
| FLUX.1 Schnell | 16.6 GB | 22 GiB |
| SD 1.5 ControlNet packages | 2.9–3.5 GB each | 6–7 GiB |
| SeedVR2 3B | 4.5 GB | 10 GiB |
| Wav2Lip, singing voice, Spleeter | up to 0.4 GB | 2 GiB |
| Piper voices, speaker turns, Whisper Tiny | up to 0.1 GB | 1 GiB |
| BiRefNet lite (cut-outs, Windows and Linux) | 0.1 GB | 11 GiB (measured 10.5 GB for a moment). A computer with 16 GB is tight: close other large apps; 24 GB is comfortable |
| DWPose, Depth Anything V2 Small (Windows and Linux) | up to 0.4 GB | 2 GiB |
| PP-OCRv6, YuNet (Windows and Linux) | up to 0.04 GB | up to 1 GiB |

On Windows and Linux (x64), video and guided pictures run on stable-diffusion.cpp. A graphics card with the memory in the third column holds the whole model. With less, Studio keeps the model in the main memory and moves the parts to the card one after another, which is slower.

| Package (Windows, Linux) | Download | Graphics memory |
|---|---|---|
| Wan 2.2 TI2V 5B (GGUF 4-bit) | 8.5 GB | 8 GB |
| Wan 2.2 TI2V 5B (GGUF 8-bit) | 12.9 GB | 10 GB |
| Wan 2.1 T2V 1.3B | 6.8 GB | 6.5 GB |
| SD 1.5 ControlNet packages | 5.7 GB each | 4.5 GB |

This part was tested only with a stand-in for the engine, not yet tested with the real models or on a real PC. The times that Studio shows before the first run are estimates, not measurements. Without a graphics card, a clip takes hours. A clip that is reworked starts the engine again for every frame, so Studio allows at most 240 frames there and 600 for upscaling.

If other apps use the memory, close them first or unload the chat model.

The values of the last three rows are estimates. Text recognition, cut-outs, poses, depth and lip sync for Windows and Linux were tried with the real models on the processor of a Mac, not yet on a real PC.
