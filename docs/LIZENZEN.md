# Lizenzen der Komponenten

Cloudfree Studio selbst hat noch keine Lizenz (siehe [README](../README.md#lizenz)). Die Modelle und Werkzeuge, die `setup.sh` lädt, gehören nicht zum Repo und haben eigene Lizenzen. Wer Studio nutzt oder weitergibt, muss sie beachten. Stand: 16.12.2026 – maßgeblich sind die verlinkten Originale.

| Komponente | Wofür | Lizenz | Hinweis |
|---|---|---|---|
| [draw-things-cli](https://github.com/drawthingsai/draw-things-community) v26.1128.0 | Bild-Engine | **GPL-3.0** | Wird als eigenständiges Programm gestartet, nicht eingebunden. Bei Weitergabe des Programms gelten die GPL-Pflichten (Quellcode-Hinweis). |
| [Qwen Image 2.1](https://huggingface.co/Qwen/Qwen-Image-2.1) (und Turbo) | Bildmodelle | **Qwen Research License** | Eigene Lizenz von Alibaba/Qwen; erlaubt nach unserem Verständnis Forschung und nicht-kommerzielle Nutzung. Vor kommerzieller Nutzung die Lizenz im Original prüfen. |
| [Qwen3-VL 8B Instruct](https://huggingface.co/Qwen) (8-Bit, als Text-Encoder) | Teil des Bildmodells | Apache-2.0 | |
| [Qwen3.6-35B-A3B](https://huggingface.co/Qwen/Qwen3.6-35B-A3B) (MLX 4-Bit von mlx-community) | Chat | Apache-2.0 | |
| [Qwen3.5-4B](https://huggingface.co/Qwen/Qwen3.5-4B) (MLX 4-Bit) | Prompt-Helfer | Apache-2.0 | |
| [Qwen3-Embedding-0.6B](https://huggingface.co/mlx-community/Qwen3-Embedding-0.6B-8bit) (MLX 8-Bit) | Wissen | Apache-2.0 | |
| [Whisper large-v3-turbo](https://huggingface.co/openai/whisper-large-v3-turbo) (MLX q4) | Diktat | MIT | |
| [Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN) ×2/×4 | Hochskalieren | BSD-3-Clause | |
| [MLX](https://github.com/ml-explore/mlx), mlx-lm, mlx-vlm, mlx-whisper, mlx-embeddings | Rechnen auf Apple Silicon | MIT | über `uv sync` |
| Python- und npm-Abhängigkeiten | Server und Oberfläche | überwiegend MIT/BSD/Apache-2.0 | siehe `server/uv.lock`, `web/package-lock.json` |

Erzeugte Bilder: Die Nutzungsbedingungen der Bildmodelle gelten auch für ihre Ausgaben, soweit die Lizenz das regelt.
