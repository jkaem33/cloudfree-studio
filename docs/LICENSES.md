# Licenses of the models and engines

Cloudfree Studio itself is under the [Apache License 2.0](../LICENSE). The models and engines are not part of the repository or of the release files. Setup or the Models page downloads them when you ask for it, and each has its own license.

This page lists every entry of the model catalog (`server/src/studio_server/catalog.json`, as of 22 December 2026). A server test compares the two. What the release files themselves contain is in [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md).

This is an overview, not legal advice. The linked originals decide. If you want to earn money with a result, read the license of the model that made it first: some licenses also cover what a model produces.

## How to read the tables

- **Entry** is the id for `setup.sh --models ID`.
- **License** names and links what the catalog states. Where a package consists of several parts, the catalog states the license for the whole package and names further licenses it knows of.
- **Consent: yes** means Studio and setup download the package only after you accepted the license.
- **limited** marks licenses that restrict what you may do. Studio marks the same entries on the Models page. An entry without this mark has a license that allows commercial use, with the usual duties such as keeping the license text.

## Models

### Chat, helper model, dictation and knowledge

| Entry | Package | Used for | Computers | License | Consent | Limits |
|---|---|---|---|---|---|---|
| `qwen3.6-35b-a3b-mlx` | Qwen3.6 35B-A3B (MLX 4-bit) | chat | Mac | [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0) | no | – |
| `qwen3.5-4b-mlx` | Qwen3.5 4B (MLX 4-bit) | prompt helper, titles, image descriptions | Mac | [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0) | no | – |
| `whisper-large-v3-turbo-mlx` | Whisper large-v3-turbo (MLX q4) | dictation | Mac | [MIT License](https://opensource.org/license/mit) | no | – |
| `whisper-small-onnx` | Whisper Small (INT8) | dictation | Windows, Linux | [MIT License](https://github.com/openai/whisper/blob/main/LICENSE) | no | – |
| `whisper-turbo-onnx` | Whisper Turbo (INT8) | dictation | Windows, Linux | [MIT License](https://github.com/openai/whisper/blob/main/LICENSE) | no | – |
| `qwen3-embedding-0.6b-mlx` | Qwen3 Embedding 0.6B (MLX 8-bit) | knowledge | Mac | [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0) | no | no longer used; you can move it to the Trash |
| `qwen3-embedding-0.6b-gguf` | Qwen3 Embedding 0.6B (GGUF Q8_0) | knowledge | all | [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0) | no | – |
| `qwen3.5-2b-gguf` | Qwen3.5 2B (GGUF Q4_K_M) | chat; on a PC also titles and prompt helper | all | [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0) | no | – |
| `qwen3.5-4b-gguf` | Qwen3.5 4B (GGUF Q4_K_M) | chat; on a PC also titles, prompt helper and image descriptions | all | [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0) | no | – |
| `qwen3.5-9b-gguf` | Qwen3.5 9B (GGUF Q4_K_M) | chat | all | [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0) | no | – |
| `qwen3.6-35b-a3b-gguf` | Qwen3.6 35B-A3B (GGUF UD-Q4_K_M) | chat | all | [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0) | no | – |

Whisper Small and Turbo are OpenAI's models, converted to ONNX by the author of sherpa-onnx (`csukuangfj`). The two converted packages state no license of their own. The license above is that of the originals: OpenAI releases the code and the weights of Whisper under the MIT License in its GitHub repository. OpenAI's page for Whisper Small on Hugging Face names Apache-2.0 instead; both allow commercial use.

### Images and upscaling

| Entry | Package | Used for | Computers | License | Consent | Limits |
|---|---|---|---|---|---|---|
| `seedvr2-3b` | SeedVR2 3B (Q6P) | restoring details in pictures and video | Mac | [Apache-2.0](https://huggingface.co/ByteDance-Seed/SeedVR2-3B) | yes | – |
| `flux-1-schnell-drawthings` | FLUX.1 Schnell (Q8P) | images | Mac | [Apache-2.0](https://huggingface.co/black-forest-labs/FLUX.1-schnell) | yes | – |
| `flux2-klein-4b-mlx` | FLUX.2 Klein 4B (BF16 · MLX) | images | Mac | [Apache-2.0](https://huggingface.co/black-forest-labs/FLUX.2-klein-4B/tree/e7b7dc27f91deacad38e78976d1f2b499d76a294) | yes | – |
| `flux2-klein-base-4b-mlx` | FLUX.2 Klein Base 4B (BF16 · MLX) | images | Mac | [Apache-2.0](https://huggingface.co/black-forest-labs/FLUX.2-klein-base-4B/tree/a3b4f4849157f664bdbc776fd7453c2783562f4d) | yes | – |
| `flux-2-klein-4b-q8p-drawthings` | FLUX.2 Klein 4B (Q8P) | images | Mac | [Apache-2.0](https://huggingface.co/black-forest-labs/FLUX.2-klein-4B) | yes | – |
| `flux-2-klein-4b-q6p-drawthings` | FLUX.2 Klein 4B (Q6P) | images | Mac | [Apache-2.0](https://huggingface.co/black-forest-labs/FLUX.2-klein-4B) | yes | – |
| `flux-2-klein-4b-i8x-drawthings` | FLUX.2 Klein 4B (I8X) | images | Mac | [Apache-2.0](https://huggingface.co/black-forest-labs/FLUX.2-klein-4B) | yes | – |
| `z-image-turbo-drawthings` | Z-Image Turbo · Q8P | images | Mac | [Apache-2.0](https://huggingface.co/Tongyi-MAI/Z-Image-Turbo) | yes | – |
| `z-image-turbo-q6p-drawthings` | Z-Image Turbo (Q6P) | images | Mac | [Apache-2.0](https://huggingface.co/Tongyi-MAI/Z-Image-Turbo) | yes | – |
| `z-image-turbo-i8x-drawthings` | Z-Image Turbo (I8X) | images | Mac | [Apache-2.0](https://huggingface.co/Tongyi-MAI/Z-Image-Turbo) | yes | – |
| `qwen-image-2.1` | Qwen Image 2.1 Turbo (8-bit) | images | Mac | [Qwen Research License](https://huggingface.co/Qwen/Qwen-Image-2.1/blob/main/LICENSE) | yes | **limited:** as we understand it, research and non-commercial use; keep Qwen's license notice when you pass it on |
| `qwen-image-2.1-base` | Qwen Image 2.1 (8-bit) | images | Mac | [Qwen Research License](https://huggingface.co/Qwen/Qwen-Image-2.1/blob/main/LICENSE) | yes | **limited:** as we understand it, research and non-commercial use; no longer used, you can move it to the Trash |
| `realesrgan` | Real-ESRGAN (2x and 4x) | upscaling | Mac | [BSD 3-Clause License](https://github.com/xinntao/Real-ESRGAN/blob/master/LICENSE) | no | – |
| `z-image-turbo-sdcpp` | Z-Image Turbo (GGUF 4-bit) | images | Windows, Linux, Mac (Intel) | [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0) | no | – |
| `qwen-image-2.1-sdcpp` | Qwen Image 2.1 Turbo (GGUF 4-bit) | images | Windows, Linux, Mac (Intel) | [Qwen Research License](https://huggingface.co/Qwen/Qwen-Image-2.1/blob/main/LICENSE) | yes | **limited:** as we understand it, research and non-commercial use; keep Qwen's license notice when you pass it on |
| `qwen-image-2.1-sdcpp-q8` | Qwen Image 2.1 Turbo (GGUF 8-bit) | images | Windows, Linux, Mac (Intel) | [Qwen Research License](https://huggingface.co/Qwen/Qwen-Image-2.1/blob/main/LICENSE) | yes | **limited:** as we understand it, research and non-commercial use; keep Qwen's license notice when you pass it on |
| `flux.2-klein-4b-sdcpp` | FLUX.2 klein 4B (GGUF 8-bit) | images | Windows, Linux, Mac (Intel) | [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0) | no | – |
| `realesrgan-sdcpp` | Real-ESRGAN (4x (2x by downscaling)) | upscaling | Windows, Linux, Mac (Intel) | [BSD 3-Clause License](https://github.com/xinntao/Real-ESRGAN/blob/master/LICENSE) | no | – |

### Guided pictures and video

| Entry | Package | Used for | Computers | License | Consent | Limits |
|---|---|---|---|---|---|---|
| `sd15-controlnet-canny` | SD 1.5 · ControlNet Canny (1.1 · F16) | guided pictures and video | Mac | [CreativeML OpenRAIL-M](https://huggingface.co/lllyasviel/control_v11p_sd15_canny) | yes | **limited:** use restrictions listed in the license |
| `sd15-controlnet-tile` | SD 1.5 · ControlNet Tile (1.1 · F16) | guided pictures and video | Mac | [CreativeML OpenRAIL-M](https://huggingface.co/lllyasviel/control_v11f1e_sd15_tile) | yes | **limited:** use restrictions listed in the license |
| `sd15-controlnet-ip2p` | SD 1.5 · ControlNet Instruct Pix2Pix (1.1 · F16) | guided pictures and video | Mac | [CreativeML OpenRAIL-M](https://huggingface.co/lllyasviel/control_v11e_sd15_ip2p) | yes | **limited:** use restrictions listed in the license |
| `sd15-controlnet-depth` | SD 1.5 · ControlNet Depth (1.1 · F16) | guided pictures and video | Mac | [CreativeML OpenRAIL-M + Depth Anything V2 · CC BY-NC 4.0](https://huggingface.co/lllyasviel/control_v11f1p_sd15_depth), [Depth Anything V2 (CC BY-NC 4.0)](https://huggingface.co/depth-anything/Depth-Anything-V2-Large) | yes | **limited:** non-commercial, because of the depth estimator Depth Anything V2; plus the use restrictions of OpenRAIL-M |
| `sd15-controlnet-openpose` | SD 1.5 · ControlNet OpenPose (1.1 · F16) | guided pictures and video | Mac | [CreativeML OpenRAIL-M](https://huggingface.co/lllyasviel/control_v11p_sd15_openpose) | yes | **limited:** use restrictions listed in the license |
| `sd15-controlnet-lineart` | SD 1.5 · ControlNet Lineart (1.1 · F16) | guided pictures and video | Mac | [CreativeML OpenRAIL-M](https://huggingface.co/lllyasviel/control_v11p_sd15_lineart) | yes | **limited:** use restrictions listed in the license |
| `minimax-h3-ref2va` | MiniMax H3 Ref2VA (I4X) | video | Mac | [MiniMax H3 Community License](https://huggingface.co/MiniMaxAI/MiniMax-H3) | yes | **limited:** its own conditions; read them before any use beyond trying it out |
| `wav2lip-96` | Wav2Lip (96 · ONNX) | lip sync | all | [Wav2Lip · Non-commercial research](https://github.com/Rudrabha/Wav2Lip#disclaimer) | yes | **limited:** non-commercial research, and only with the consent of the person shown |
| `wan-2.1-t2v-1.3b` | Wan 2.1 T2V 1.3B (Q8P) | video | Mac | [Apache-2.0](https://huggingface.co/Wan-AI/Wan2.1-T2V-1.3B) | yes | – |
| `wan-2.2-ti2v-5b` | Wan 2.2 TI2V 5B (Q8P) | video | Mac | [Apache-2.0](https://huggingface.co/Wan-AI/Wan2.2-TI2V-5B) | yes | – |
| `sd15-controlnet-canny-sdcpp` | SD 1.5 · ControlNet Canny (1.1) | guided pictures and video | Windows, Linux, Mac (Intel) | [CreativeML OpenRAIL-M](https://huggingface.co/stable-diffusion-v1-5/stable-diffusion-v1-5), [ControlNet 1.1 (OpenRAIL)](https://huggingface.co/lllyasviel/ControlNet-v1-1) | yes | **limited:** use restrictions listed in the license |
| `sd15-controlnet-depth-sdcpp` | SD 1.5 · ControlNet Depth (1.1) | guided pictures and video | Windows, Linux, Mac (Intel) | [CreativeML OpenRAIL-M](https://huggingface.co/stable-diffusion-v1-5/stable-diffusion-v1-5), [ControlNet 1.1 (OpenRAIL)](https://huggingface.co/lllyasviel/ControlNet-v1-1) | yes | **limited:** use restrictions listed in the license |
| `sd15-controlnet-openpose-sdcpp` | SD 1.5 · ControlNet OpenPose (1.1) | guided pictures and video | Windows, Linux, Mac (Intel) | [CreativeML OpenRAIL-M](https://huggingface.co/stable-diffusion-v1-5/stable-diffusion-v1-5), [ControlNet 1.1 (OpenRAIL)](https://huggingface.co/lllyasviel/ControlNet-v1-1) | yes | **limited:** use restrictions listed in the license |
| `wan-2.2-ti2v-5b-sdcpp` | Wan 2.2 TI2V 5B (GGUF 4-bit) | video | Windows, Linux, Mac (Intel) | [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0) | no | – |
| `wan-2.2-ti2v-5b-sdcpp-q8` | Wan 2.2 TI2V 5B (GGUF 8-bit) | video | Windows, Linux, Mac (Intel) | [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0) | no | – |
| `wan-2.1-t2v-1.3b-sdcpp` | Wan 2.1 T2V 1.3B (FP16) | video | Windows, Linux, Mac (Intel) | [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0) | no | – |

### Text recognition, cut-outs, poses, depth and faces

A Mac uses Apple's Vision for this and needs none of these packages, except for the depth maps on a Mac with an Intel processor. They have not been tested on a real PC yet.

| Entry | Package | Used for | Computers | License | Consent | Limits |
|---|---|---|---|---|---|---|
| `pp-ocrv6-small` | PP-OCRv6 (small) | text in pictures and scanned PDFs | Windows, Linux | [Apache License 2.0](https://github.com/PaddlePaddle/PaddleOCR/blob/main/LICENSE) | no | – |
| `birefnet-lite` | BiRefNet lite (16-bit) | cutting out the subject | Windows, Linux | [MIT License](https://github.com/ZhengPeng7/BiRefNet/blob/main/LICENSE) | no | – |
| `dwpose-384` | DWPose (384) with YOLOX-L | body poses for ControlNet OpenPose | Windows, Linux | [Apache License 2.0](https://github.com/IDEA-Research/DWPose/blob/onnx/LICENSE), [YOLOX (Apache-2.0)](https://github.com/Megvii-BaseDetection/YOLOX/blob/main/LICENSE) | no | – |
| `depth-anything-v2-small` | Depth Anything V2 Small (16-bit) | depth maps for ControlNet Depth | Windows, Linux, Mac (Intel) | [Apache License 2.0](https://huggingface.co/depth-anything/Depth-Anything-V2-Small) | no | – |
| `yunet-face` | YuNet (2023) | finding faces for lip sync | Windows, Linux | [MIT License](https://huggingface.co/opencv/face_detection_yunet/blob/main/LICENSE) | no | – |

### Speech, transcription and music

| Entry | Package | Used for | Computers | License | Consent | Limits |
|---|---|---|---|---|---|---|
| `ace-step-1.5-turbo` | ACE-Step 1.5 Turbo (FP16 · ONNX) | singing and music | all | [Apache-2.0 · MIT](https://huggingface.co/shreyask/ACE-Step-v1.5-ONNX) | yes | – |
| `diffsinger-toki-1.5` | Hinase Toki 1.5 (DiffSinger · JA) | singing and music | all | [CC BY-NC-SA 4.0](https://huggingface.co/HinaseToki/toki-1.5) | yes | **limited:** non-commercial; credit Hinase Toki; pass changes on under the same license |
| `spleeter-2stems` | Spleeter · 2 stems | separate vocals and music | all | [MIT](https://github.com/deezer/spleeter) | yes | – |
| `piper-thorsten` | Thorsten · Deutsch | speech | all | [CC0 (voice) · GPL-3.0 (eSpeak NG data)](https://huggingface.co/rhasspy/piper-voices/blob/main/de/de_DE/thorsten/medium/MODEL_CARD), [eSpeak NG (GPL-3.0)](https://github.com/espeak-ng/espeak-ng/blob/master/COPYING) | yes | – |
| `piper-lessac` | Lessac · English | speech | all | [Blizzard Challenge 2013, research only (voice) · GPL-3.0 (eSpeak NG data)](https://huggingface.co/rhasspy/piper-voices/blob/main/en/en_US/lessac/medium/MODEL_CARD), [Lessac dataset license](https://www.cstr.ed.ac.uk/projects/blizzard/2013/lessac_blizzard2013/license.html), [eSpeak NG (GPL-3.0)](https://github.com/espeak-ng/espeak-ng/blob/master/COPYING) | yes | **limited:** research only, because of the voice recordings |
| `piper-kerstin` | Kerstin · Deutsch | speech | all | [CC0 (voice) · GPL-3.0 (eSpeak NG data)](https://huggingface.co/rhasspy/piper-voices/blob/main/de/de_DE/kerstin/low/MODEL_CARD), [eSpeak NG (GPL-3.0)](https://github.com/espeak-ng/espeak-ng/blob/master/COPYING) | yes | – |
| `piper-siwis` | Siwis · Français | speech | all | [CC BY 4.0 (voice) · GPL-3.0 (eSpeak NG data)](https://huggingface.co/rhasspy/piper-voices/blob/main/fr/fr_FR/siwis/medium/MODEL_CARD), [eSpeak NG (GPL-3.0)](https://github.com/espeak-ng/espeak-ng/blob/master/COPYING) | yes | credit the voice |
| `piper-paola` | Paola · Italiano | speech | all | [CC0 (voice) · GPL-3.0 (eSpeak NG data)](https://huggingface.co/rhasspy/piper-voices/blob/main/it/it_IT/paola/medium/MODEL_CARD), [eSpeak NG (GPL-3.0)](https://github.com/espeak-ng/espeak-ng/blob/master/COPYING) | yes | – |
| `piper-davefx` | Davefx · Español | speech | all | [CC0 (voice) · GPL-3.0 (eSpeak NG data)](https://huggingface.co/rhasspy/piper-voices/blob/main/es/es_ES/davefx/medium/MODEL_CARD), [eSpeak NG (GPL-3.0)](https://github.com/espeak-ng/espeak-ng/blob/master/COPYING) | yes | – |
| `piper-pim` | Pim · Nederlands | speech | all | [CC0 (voice) · GPL-3.0 (eSpeak NG data)](https://huggingface.co/rhasspy/piper-voices/blob/main/nl/nl_NL/pim/medium/MODEL_CARD), [eSpeak NG (GPL-3.0)](https://github.com/espeak-ng/espeak-ng/blob/master/COPYING) | yes | – |
| `piper-faber` | Faber · Português | speech | all | [CC0 (voice) · GPL-3.0 (eSpeak NG data)](https://huggingface.co/rhasspy/piper-voices/blob/main/pt/pt_BR/faber/medium/MODEL_CARD), [eSpeak NG (GPL-3.0)](https://github.com/espeak-ng/espeak-ng/blob/master/COPYING) | yes | – |
| `speaker-turns` | Pyannote 3.0 + CAM++ | speaker turns | all | [MIT (pyannote segmentation) · Apache-2.0 (3D-Speaker)](https://huggingface.co/csukuangfj/sherpa-onnx-pyannote-segmentation-3-0/blob/main/LICENSE), [3D-Speaker (Apache-2.0)](https://github.com/modelscope/3D-Speaker/blob/main/LICENSE) | yes | – |
| `whisper-tiny-onnx` | Whisper Tiny · INT8 | transcription | all | [MIT](https://github.com/openai/whisper/blob/main/LICENSE) | yes | – |

Models you add yourself through the Hugging Face search are not on this page. Studio shows the license their publisher states, and you accept it before the download.

### Parts inside the packages

| Part | In |
|---|---|
| Qwen3-VL 8B Instruct (text encoder, Apache-2.0) | Qwen Image 2.1 Turbo |
| Qwen3-VL 4B, Qwen3 4B (text encoders) and the FLUX.1 VAE | Z-Image Turbo |
| Qwen3 4B (text encoder) and the FLUX.2 VAE | FLUX.2 Klein 4B |
| T5 XXL, CLIP ViT-L/14 (text encoders) and the FLUX.1 VAE | FLUX.1 Schnell |
| UMT5 XXL (text encoder) and the Wan VAE | Wan 2.1, Wan 2.2 |
| Stable Diffusion 1.5, CLIP ViT-L/14 and a VAE | every ControlNet package |
| openvpi vocoder | Hinase Toki 1.5 |
| data of eSpeak NG (GPL-3.0) | every Piper voice |

The GGUF and MLX files are quantized or converted copies by unsloth, leejet, Comfy-Org, mlx-community and others. The catalog names the exact source of every file.

## Engines

An engine is a separate program. Studio starts it and does not link it.

| Entry | Program | Used for | License | Consent | Limits |
|---|---|---|---|---|---|
| `drawthings-engine` | `draw-things-cli` v26.1128.0 | images, video and upscaling on a Mac | [GNU General Public License v3.0](https://github.com/drawthingsai/draw-things-community) | no | – |
| `llama.cpp-*` | llama.cpp b13368, on a Mac with an Intel processor b13171 (`llama-server`), one build per system and graphics card | chat with GGUF models, knowledge | [MIT License](https://opensource.org/license/mit) | no | – |
| `sd.cpp-*` | stable-diffusion.cpp master-1257 (`sd-cli`), one build per system and graphics card; the one for Linux on arm64 is built by Studio from the unchanged source | images, video and upscaling on Windows, Linux and Macs with an Intel processor | [MIT License](https://github.com/leejet/stable-diffusion.cpp/blob/master/LICENSE) | no | – |

If you pass `draw-things-cli` on to others, the GPL applies to you: you must also offer the source code. The CUDA builds come with NVIDIA's CUDA runtime from the same releases, which is under NVIDIA's own license. The engine archives contain the license texts of the libraries built into them.

MLX, mlx-lm, mlx-vlm and mlx-whisper run models on a Mac too. They are Python packages of the server, see [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md).

## Not in the catalog

- FLUX.2 klein 9B: non-commercial, and the download needs an account.
- SD-Turbo and SDXL-Turbo: non-commercial community license of Stability AI.

The automatic tests on GitHub use one more tiny image model, [SDXS-512](https://huggingface.co/akleine/sdxs-512) (CreativeML Open RAIL++-M). Setup and the app never download it.
