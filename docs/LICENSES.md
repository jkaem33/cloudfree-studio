# Licenses of the components

Cloudfree Studio itself does not have a license yet (see the [README](../README.md#license)). The models and tools that `setup.sh` and the in-app model manager download are not part of the repo and come with their own licenses. Anyone using or redistributing Studio must respect them. Each entry in the model catalog (`server/src/studio_server/catalog.json`) names its license, and the Models page links to it. As of 17 Dec 2026; the linked originals are authoritative.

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
| [llama.cpp](https://github.com/ggml-org/llama.cpp) (official release builds, `llama-server`) | chat backend for GGUF models | MIT | Started as a separate program, not linked. The Windows CUDA builds also need NVIDIA's CUDA runtime (`cudart`) from the same release, under NVIDIA's license. |
| [MLX](https://github.com/ml-explore/mlx), mlx-lm, mlx-vlm, mlx-whisper, mlx-embeddings | compute on Apple silicon | MIT | via `uv sync` |
| Python and npm dependencies | server and interface | mostly MIT/BSD/Apache-2.0 | see `server/uv.lock`, `web/package-lock.json` |

Generated images: the terms of the image models also apply to their outputs where the license covers them.
