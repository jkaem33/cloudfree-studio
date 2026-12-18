# Licenses of the components

Cloudfree Studio itself is licensed under the [Apache License 2.0](../LICENSE). The models and tools that `setup.sh` and the in-app model manager download are not part of the repo and come with their own licenses. Anyone using or redistributing Studio must respect them. Each entry in the model catalog (`server/src/studio_server/catalog.json`) names its license, and the Models page links to it. As of 18 Dec 2026; the linked originals are authoritative. What this project itself bundles into its release files (the desktop app's Rust crates, the logo) is listed in [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md).

## Mac

| Component | Used for | License | Note |
|---|---|---|---|
| [draw-things-cli](https://github.com/drawthingsai/draw-things-community) v26.1128.0 | image engine (Mac) | **GPL-3.0** | Started as a separate program, not linked. Redistributing the program brings the GPL obligations (source code notice). |
| [Qwen Image 2.1](https://huggingface.co/Qwen/Qwen-Image-2.1) (and Turbo) | image models | **Qwen Research License** | Alibaba/Qwen's own license; as we understand it, it allows research and non-commercial use. Check the [license text](https://huggingface.co/Qwen/Qwen-Image-2.1/blob/main/LICENSE) before any commercial use. `setup.sh` and the app download it only after you accept it (`--accept-licenses` or the license checkbox). |
| [Qwen3-VL 8B Instruct](https://huggingface.co/Qwen) (8-bit, as text encoder) | part of the image model | Apache-2.0 | |
| [Qwen3.6-35B-A3B](https://huggingface.co/Qwen/Qwen3.6-35B-A3B) (MLX 4-bit by mlx-community) | chat | Apache-2.0 | |
| [Qwen3.5-4B](https://huggingface.co/Qwen/Qwen3.5-4B) (MLX 4-bit) | prompt helper, titles, image descriptions | Apache-2.0 | |
| Qwen3.5 2B, 4B, 9B and Qwen3.6 35B-A3B as GGUF ([unsloth](https://huggingface.co/unsloth) quantizations, with `mmproj` vision projectors where available) | chat through llama.cpp | Apache-2.0 | Quantized uploads of the Qwen models; same license as the originals. |
| [Qwen3-Embedding-0.6B](https://huggingface.co/mlx-community/Qwen3-Embedding-0.6B-8bit) (MLX 8-bit) | knowledge | Apache-2.0 | |
| [Whisper large-v3-turbo](https://huggingface.co/openai/whisper-large-v3-turbo) (MLX q4) | dictation | MIT | |
| [Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN) ×2/×4 | upscaling | BSD-3-Clause | |
| [llama.cpp](https://github.com/ggml-org/llama.cpp) (official release builds, `llama-server`) | chat backend for GGUF models; knowledge embeddings on Windows and Linux | MIT | Started as a separate program, not linked. The Windows CUDA builds also need NVIDIA's CUDA runtime (`cudart`) from the same release, under NVIDIA's license. |
| [MLX](https://github.com/ml-explore/mlx), mlx-lm, mlx-vlm, mlx-whisper | compute on Apple silicon | MIT | via `uv sync` |
| [mlx-embeddings](https://github.com/Blaizzy/mlx-embeddings) | knowledge embeddings on the Mac (helper process) | **GPL-3.0** (per its package metadata) | via `uv sync`, not redistributed by this project. See [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md#server-python). |
| Python and npm dependencies | server and interface | mostly MIT/BSD/Apache-2.0 | see `server/uv.lock`, `web/package-lock.json` and the summary in [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md) |

## Windows and Linux (2.0)

| Component | Used for | License | Note |
|---|---|---|---|
| [stable-diffusion.cpp](https://github.com/leejet/stable-diffusion.cpp) (official release builds `master-1257-9496c7b`, `sd-cli`) | image engine | **MIT** | Started as a separate program, not linked. The archives also contain the license texts of the libraries built into it: ggml (MIT), libwebp and libwebm (BSD-3-Clause), BoringSSL/OpenSSL, and CUTLASS (BSD-3-Clause) in the CUDA build. The Windows CUDA build comes with NVIDIA's CUDA runtime (`cudart`, `cublas`) from the same release, under NVIDIA's license. |
| [Z-Image Turbo](https://huggingface.co/leejet/Z-Image-Turbo-GGUF) (GGUF 4-bit by leejet) | image model (default on PCs) | Apache-2.0 | |
| [Qwen3-4B-Instruct-2507](https://huggingface.co/unsloth/Qwen3-4B-Instruct-2507-GGUF) (GGUF by unsloth) | text encoder of Z-Image Turbo | Apache-2.0 | |
| FLUX.1 VAE `ae.safetensors` ([Comfy-Org/Z-Image-Turbo](https://huggingface.co/Comfy-Org/Z-Image-Turbo)) | image decoder of Z-Image Turbo | Apache-2.0 | An ungated copy; the original repo needs a sign-in. |
| [FLUX.2 klein 4B](https://huggingface.co/leejet/FLUX.2-klein-4B-GGUF) (GGUF 8-bit by leejet), [Qwen3-4B](https://huggingface.co/unsloth/Qwen3-4B-GGUF) and the FLUX.2 VAE ([Comfy-Org/Flux-2-Klein-4B](https://huggingface.co/Comfy-Org/Flux-2-Klein-4B)) | optional image model (can edit) | Apache-2.0 | The 9B variant of FLUX.2 klein has a non-commercial license and is not in the catalog. |
| [Qwen Image 2.1](https://huggingface.co/Qwen/Qwen-Image-2.1) as GGUF ([leejet](https://huggingface.co/leejet/Qwen-Image-2.1-GGUF) base model, [unsloth](https://huggingface.co/unsloth/Qwen-Image-2.1-Turbo-GGUF) Turbo) and its VAE ([Comfy-Org](https://huggingface.co/Comfy-Org/Qwen-Image-2.1)) | optional image model (4-bit and 8-bit) | **Qwen Research License** | As on the Mac: non-commercial as we understand it, downloaded only after you accept it. Redistribution must keep Qwen's license notice. |
| [Qwen3-VL-8B-Instruct GGUF](https://huggingface.co/Qwen/Qwen3-VL-8B-Instruct-GGUF) (with the `mmproj` vision projector) | text encoder of Qwen Image 2.1 | Apache-2.0 | |
| [Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN) ×4plus ([Comfy-Org safetensors copy](https://huggingface.co/Comfy-Org/Real-ESRGAN)) | upscaling | BSD-3-Clause | The safetensors copy has a checksum that can be pinned and needs no Python pickle loader. |
| [Qwen3-Embedding-0.6B GGUF](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF) (Q8_0, official) | knowledge | Apache-2.0 | |
| Desktop app: [Tauri](https://tauri.app) 2, tauri-build and the plugins single-instance, dialog and opener; serde_json, sys-locale, libc | the app shell for Windows and Linux | MIT OR Apache-2.0 | Built into the installers. |
| Microsoft Edge WebView2 Runtime | the desktop app's web view on Windows | Microsoft software license | A Windows component, not part of the installers. Where it is missing, the installer downloads Microsoft's bootstrapper. |
| WebKitGTK, GTK 3, libayatana-appindicator | the desktop app's web view and tray on Linux | LGPL-2.1 or later (WebKitGTK), LGPL (GTK, appindicator) | System libraries: the .deb depends on them; the AppImage may carry some GTK libraries. |

Only for the automatic tests in GitHub Actions (never downloaded by setup or the app): [SDXS-512](https://huggingface.co/akleine/sdxs-512) (CreativeML Open RAIL++-M) as a tiny image model, pinned by sha256 in the workflow.

Not in the catalog because of their licenses: SD-Turbo and SDXL-Turbo (Stability AI non-commercial community license), FLUX.2 klein 9B (non-commercial, gated).

Generated images: the terms of the image models also apply to their outputs where the license covers them.
