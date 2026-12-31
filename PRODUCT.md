# Product

This file records what was decided, when and why. The dated sections describe the state on their date and are not updated. What version 3.0 does is in the [README](README.md), the [manual](docs/MANUAL.md) and [SPEC.md](SPEC.md); where they differ from a section here, they are right. The main changes since 2.x: other image engines and models besides Draw Things and Qwen Image 2.1, video, voice and music tools, a dark appearance, a model search on Hugging Face, and security modes in the packaged Mac app.

<!-- impeccable:product-schema 1 -->

## Platform

web (local server plus browser), with an optional native Mac shell

## Stack

React + Vite (TypeScript) for the interface, Python (FastAPI) for the local server, because MLX only runs from Python. Chosen by the user on 2026-12-15. Since 2026-12-17 the chat model runs behind a backend interface: MLX on Apple silicon, llama.cpp (`llama-server`, GGUF models) everywhere else.

## Users

Built for one person: the owner of the Mac. They use Cloudfree Studio privately to chat with a local language model and to generate photorealistic images, only on their MacBook (Apple M5, 32 GB), in a browser on the Mac or in the Mac app. Since 16.12.2026 Cloudfree Studio is reachable only from the computer it runs on: no home network, no phone or tablet, no login.

Since 17.12.2026 the repository is also meant for other people: someone stars it on GitHub, hands it to an AI agent (or runs one command), and gets a working install for their own hardware. Each install still serves one person on one computer.

## Product Purpose

Cloudfree Studio is a single private interface for local AI: text chat with a local LLM, image generation, and a gallery of results. Nothing leaves the machine. It replaces switching between Draw Things, LM Studio and similar apps. Success: ideas go from a short thought to a finished, high-quality image in one place, without cloud services and without waiting on the wrong model. For a new user, success also means: one step from the repository to a working app, with models that fit their hardware.

## Positioning

Built around one specific Mac and its measured limits instead of a generic model zoo. The model choices come from measurements on this machine (2026-12-15, 1216x896, seed 42):

- Qwen Image 2.1 Turbo, 8-bit, 8 steps, about 45 s (Draw Things Engine). It is the only image quality since 3.0 (2026-12-22): the owner found the former "Final" with the base model slower and worse than the Turbo picture, so the base model, "Refine as final" and the draft/final compare were removed.
- Text: Qwen3.6 35B-A3B, MLX 4-bit (about 20 GB).

Text and image models do not fit in 32 GB together, so Cloudfree Studio manages memory itself: it unloads the text model before an image job runs, after 15 minutes without use, or when the owner presses "Unload now" in the model pill. The next chat message loads it again.

## Operating Context

- One image engine, the **Draw Things Engine** (`drawthings`): the open-source headless `draw-things-cli` v26.1128.0 with the converted .ckpt files in `models/drawthings/`, always with `--local --offline --no-download-missing`. No Draw Things app, no open port. Cloudfree Studio sends every setting explicitly (`--config-json`); output is pixel-identical to the app's reference images from 2026-12-15. There is nothing to choose: the sidebar footer shows the engine's state, version and learned times in a read-only popover.
- The engine runs as one process per image job and exits afterwards, so the image model's memory is freed completely between jobs.
- The engine reports real sampling steps, so progress is real and running jobs can be cancelled. Every job and image records which engine made it; timings are learned per preset and size.
- Text engine: mlx-lm inside the Cloudfree Studio server on Apple silicon, or llama.cpp's `llama-server` as a child process on a localhost port for GGUF models (Linux, later Windows, or a smaller Mac). Model files live in `models/` in the data folder (`modelle/` in the owner's older install).
- Models and engines come from one catalog (`server/src/studio_server/catalog.json`) with pinned URLs, sizes and sha256, shared by `setup.sh` and the in-app model manager. The network is used only for downloads the person starts; a license that needs consent (Qwen Image 2.1) is accepted explicitly before its download. Hardware detection picks the recommended models and says how well each fits.
- Generated images go to `media/images/` in the data folder (`medien/bilder/` in the owner's older install) with a metadata file per image, never into the repo.
- Used only in a browser on the Mac (bound to 127.0.0.1/::1, no login). One Cloudfree Studio per data folder: a second start (or an old Cloudfree Studio still on the port) is refused before it touches anything.
- Never two models on the GPU at once, including the engine check script: while it runs, Cloudfree Studio holds the image queue and does not load Qwen.

## Capabilities and Constraints

First version:

- Text chat with streaming answers; conversations saved locally and listed in a sidebar.
- Image generation in one step, without a choice of quality.
- Prompt helper: the text model turns a short idea (German is fine) into a detailed English image prompt.
- Since 2026-12-16 (lab-measured, see `medien/labor-2026-12-16/LABOR.md`): variants ×4 as single jobs, more formats, ESRGAN upscaling, edits by instruction and masked retouch, own photos as starting picture or reference (stored without EXIF/GPS), recurring figures ("@Mia"), favourites, stars, server-side search and filters, a restorable trash with undo, PNG metadata and downloads with or without it. Style building blocks (English fragments appended to the prompt), a prompt history on arrow up, English prompt fields without German autocorrect, and a running tile that shows its source picture under a progress veil and cross-fades into the result. No negative prompt (no effect at CFG 1), no 2-MP images, no live preview (the engine has none).
- Review follow-up for images (16.12.): "Again" repeats exactly the failed job (kind, instruction, photo, mask, figures), never a doubled prompt. Edited images reuse the original's scene for variants and "Use prompt"; figures stay "@Name" so their photo goes along again. A job whose input picture is gone fails before Qwen is unloaded, and a cancel during preparation never starts the engine. While "Change …" is open, no viewer key touches the picture (⌫ takes back a mask stroke, Esc closes only the panel). A non-image dropped on Cloudfree Studio never replaces it in the tab.
- Image queue: several image jobs run one after another while chatting continues.
- Gallery of generated images with their settings.

Constraints:

- One user, no accounts, reachable only on the computer itself (no access from other devices since 16.12.2026).
- Only one large model in memory at a time.
- UI language: English and German; a new Studio takes the language of the computer or the browser. Model prompts for images: English.
- Qwen Image 2.1 license is non-commercial (research/evaluation); private use only.

Decided 2026-12-15: the Draw Things app is no longer needed; `gRPCServerCLI` is not used.

## Decided 2026-12-16: chat basics

The owner asked for a system prompt, personas and "Remember that …" notes. They are the one deliberate exception to "no settings": a base instruction file (`daten/grundanweisung.md`), personas with their own instruction, thinking default and answer style, and a visible, editable list of notes that Cloudfree Studio saves only after the owner confirms. Answer style is at most three choices ("Precise · Normal · Creative"). Chat titles come from a small helper model (Qwen3.5 4B) that runs in its own process, only when no image job waits. Long chats are summarized into a new chat instead of growing past 64k tokens. Review follow-up (16.12.): nothing the owner typed is lost silently (drafts survive tab switches, closing asks, "Insert default" does not save, deleting a note asks), a persona's defaults are undone by "Default", and Cloudfree Studio never guesses German word order for a note it cannot rewrite safely.

## Decided 2026-12-16: search, pinning, documents

Chats are searchable in full text from the sidebar and can be pinned. PDFs, text and Markdown files can be attached to a message; Qwen gets their extracted text and cites pages, the file itself is kept as well and opens as it looks in a panel beside the chat (the owner's decision, 2026-12-25; before, only the text was kept), and a size limit keeps prefill time bounded. Scanned PDFs are refused honestly (no OCR). Code gets colours and folding, formulas KaTeX, both loaded only on demand; HTML previews run in a sealed sandbox without scripts or network.

## Decided 2026-12-16: helper model, images in the chat, dictation

The small helper model (Qwen3.5 4B) writes image prompts as well as titles, and it may run beside a render or Qwen3.6 ("small may run in parallel", the one documented exception to the workbench rule, measured in the lab: no swap growth, both a bit slower). It only takes short jobs and only when enough memory is free; a render that needs the room unloads it first. Qwen3.6 looks at photos, receipts and own images in the chat through its built-in vision encoder (mlx-vlm); Cloudfree Studio keeps only a cleaned 1024 px copy without location data. Text chats stay on the proven mlx-lm path with prompt cache; the image mode loads only when a chat has images. Dictation uses local Whisper; the browser on the Mac records, nothing is stored, and the text goes into the field at the caret. No iPhone or iPad paths: Cloudfree Studio is used only on this Mac.

## Decided 2026-12-16: knowledge in idle time, own folders, image critique

Idle-time work never blocks the workbench: German image descriptions and tags (helper model with its own vision encoder) and the index of the owner's shared folders run only when nothing else runs, on mains power, one at a time, and stop after the next token when Cloudfree Studio is needed. Both can be paused in the settings. Folders are shared explicitly, only inside the home folder, never Cloudfree Studio's own data; removing a share deletes only Cloudfree Studio's index. "Knowledge" in the chat gives Qwen the best passages with sources [W1] …, shown above the question and openable. The image critique loop uses Qwen3.6's vision (confirmed in the lab): check lettering, prompt fidelity and flaws, then a better prompt that goes straight into the image composer. Idle work also respects heat and memory: it waits out the cool-down after a render and rests 30 s after every minute of GPU work on the fanless Air, never downloads iCloud placeholders, and every small model leaves memory before Qwen3.6 loads. Photos sent in a chat stay only as long as a chat (or a chat in the trash) shows them. Qwen ordering a draft itself through the "bild_erzeugen" tool came with the next package (see below); the other direction, "Discuss in chat", is there.

## Decided 2026-12-16: images from the chat, storyboards, consistent figures

Qwen3.6 may order images in the chat on its own (tool "bild_erzeugen", only when the owner asks for a picture, at most four per answer). The chat shows a job card, then the image. Qwen is unloaded for the render (memory rule) and loads again with the next message, which then knows the result; Qwen does not see the image (that is "Discuss in chat"). The tool exists only in text mode, not in Qwen's vision mode, and can be switched off in the settings. A storyboard is planned by Qwen in one pass (no reloading between planning and rendering), edited by the owner, and rendered into a contact sheet (one gallery group). Figures keep a fixed seed next to their description and reference photo: references make a figure similar but not identical (lab e), so description plus fixed seed is the fallback without a photo.

Review follow-up (16.12.): text the owner did not write must not order renders. When a chat carries attached documents or passages from their folders ("Knowledge"), Qwen's orders become proposals that start only on their click ("Order image"); pasted text in their own message counts as theirs. Calls beyond four are reported, not silently dropped. A summary never orders anything. "Render all" first saves the shot list as typed. A contact sheet holds one image per shot: a re-rolled or re-planned shot's old image stays in the gallery but leaves the sheet. "Random seed" means random even with a figure's fixed seed.

## Decided 2026-12-16: keyboard and gallery handling

Cloudfree Studio is driven from the Mac's keyboard and trackpad: a command palette (⌘K) reaches chats, images by sheet number, earlier prompts and the few actions that matter (such as "Unload Qwen"); "New chat" moved to ⌘⇧O. "?" lists every shortcut. The viewer zooms to 100 % (Z, double click, pinch) and pauses swiping while zoomed. The gallery gets a right-click menu and ⌘/⇧-click multi-select for cleaning up, with one undo for a bulk trash. No touch-only gestures (long press, phone pinch) were added: Cloudfree Studio is used only on this Mac.

Projects bundle chats, images and an image style. The owner picks the active project at the top of the sidebar; chats and the gallery then show only its content, and everything new belongs to it. Qwen gets the project's context in every chat of the project (and the prompt helper gets it too); the English style is added to every image prompt of the project, edits keep the project of their source. A night shift queues many images as "Render later", then Qwen3.6 rates each one with its vision (1–10 with a reason) and the best ones, spread over the prompts and at least 5 points, are picked. The morning summary shows the picks and all images by score and calls the scores "Qwen’s estimate": whether Qwen's judgement is reliable is not measured. Without vision there is no rating and no automatic pick; the owner picks in the morning. Own LoRA training is not offered: the CLI's `train lora` runs offline, but rejects Qwen Image 2.1 ("Unsupported LoRA trainer model version: qwenImage2_1"). Review follow-up (16.12.): the night shift loads Qwen3.6 in vision mode (about 23 GB) unattended only when 24 GB are free and memory pressure is not critical; otherwise it waits and says so, because a fanless Air must not swap through the night. A project survives a failed list request (it is reset only when a successful load lacks it); typed project text is never dropped without "Discard changes?"; inside a project the sidebar lists only its night shifts (the running one always).

## Decided 2026-12-16: status and control

Cloudfree Studio tells the truth about time and memory. Long runs show a clock time ("done around 14:32") from a heat-aware estimate that learns how the fanless Air throttles; the memory pill measures real footprints instead of fixed numbers. The queue can be reordered by drag, jumped ("Next") and paused by hand. The prompt helper says why it has to wait and queues behind the image job instead of greying out. A Mac notification (opt-in, only when Cloudfree Studio is not in front) and the tab title report progress. A settings page holds the few things worth changing (idle unload, default format, notifications, "Render later" times, an explicit trash deadline, base instruction and personas); the image engine's parameters stay fixed. Devices and remote access are out: Cloudfree Studio is used only on this Mac. Folders for documents (RAG) come later.

Review follow-up (16.12.): a pause holds every job that has not started, including one that already waits for memory. Bulk actions on hundreds of images never freeze Cloudfree Studio and work beyond 200 selected images. Mac notifications name only the sheet number, never the prompt, because macOS keeps them in its history and may show them on the lock screen. The settings page never reports a trash deadline as on when saving failed. Only runs that start on a cool chip teach the heat estimate.

## Decided 2026-12-16: Draw Things Engine only

The owner kept (A) the Draw Things Engine and dropped (B) MLX (mflux). In the comparison (A) was 1.7x faster for drafts (41–54 s vs 70–74 s) and 2x faster for finals (257 s vs 508–513 s), rendered sign text correctly in 4 of 4 test images (mflux 1 of 4) and needs 24.4 GB on disk instead of 37.5 GB.

The mflux code and the engine switch are gone from Cloudfree Studio. The mflux venv, the 8-bit copies and the Hugging Face originals went to the Trash (`~/.Trash/studio-mflux-2026-12-16`). Measurements and image references stay in `~/Projekte/studio/medien/vergleich-2026-12-16/ENTSCHEIDUNG.md`.

## Decided 2026-12-17: two languages, model manager, other hardware

- **Languages.** The interface speaks English and German (Settings › Language). A new Studio starts in German on a German computer or in a German browser, else in English. Everything the person sees follows it: the web interface, server messages, the Mac app, and the defaults that produce visible text (base instruction, personas, AI titles, image descriptions, storyboard and night-shift texts). What the person wrote is never translated. The repository, code comments and docs are English.
- **Model manager.** A Models page and a first-run welcome screen replace the setup-only model list: catalog with size, license, hardware fit and checked state; download with progress, pause, resume, cancel and sha256 check; delete moves to the Trash; the active chat model can be switched. The network is used only after a click on Download, and only to the catalog's hosts. A license with conditions is shown and accepted before its download, never assumed.
- **Hardware and backends.** Hardware detection (chip, memory, graphics card) decides recommendations and fit. Chat runs on MLX on Apple silicon or on llama.cpp with GGUF models; the image engine sits behind an interface with Draw Things as the only engine for now. On a Mac, dictation and the helper model run on MLX; on Windows and Linux they run on the processor with sherpa-onnx and llama.cpp. Embeddings run on llama.cpp everywhere.
- **One-step install.** `setup.sh` installs the runtime and, by default, the recommended models for the detected hardware; `AGENTS.md` lets an AI agent do the whole install after one round of questions. The owner's Mac stays as it is: existing data keeps its German folder names, and nothing for other platforms (llama.cpp, GGUF models) is installed on it; that path is tested in CI.

## Brand Commitments

- The owner chose the category standard (2026-12-15): a familiar chat-plus-image workspace, played straight. The craft bar is ChatGPT desktop, Claude.ai and Linear. No novelty skin.
- Name: "Cloudfree Studio" (owner's decision, 2026-12-16; short "Cloudfree" where space is tight, e.g. the Dock name). Internal identifiers (package `studio_server`, command `studio-server`, `STUDIO_*`, folders, routes, storage keys) keep their names so the owner's data stays where it is.
- Palette (owner's decision, 2026-12-16): primary Graphite #1c1c1e (main buttons, ink), secondary Paper #f4f3ef (every ground; since then bright white #ffffff), first accent Cactus Green #0c6b4a (focus, selection, links), second accent Bloom Orange #d4500c (running work, counts, search hits); both replaced Signal Blue on 2026-12-22. Details and contrast values in DESIGN.md.
- Logo: the "Cactus" from the logo kit (owner's decision, 2026-12-22; it replaced "Two windows"): it thrives where there are no clouds. See DESIGN.md.

## Evidence on Hand

- Measured timings and test images from 2026-12-15 (see Positioning).
- Engine comparison from 2026-12-16: two runs per engine and preset, extra seeds and mflux variants, images and raw logs in `~/Projekte/studio/medien/vergleich-2026-12-16/`.
- Real smoke test from 2026-12-16 with all real models in the browser (1440 and 1024): draft 41–46 s, Final as refinement 82 s, 2× upscale 17 s, Qwen3.6 52–54 tok/s with 2.4–3.2 s to the first token, Whisper 5 s including load, image description, folder knowledge and the chat tool all working. Report in `~/Projekte/studio/material/umsetzung-2026-12-16.md`, screenshots `real-*.png` in `.impeccable/review/`.
- No users besides the owner yet. The logo is the "Cactus" mark; do not invent another.

## Product Principles

1. Local and private: nothing is sent to external services.
2. Honest about time: every image job shows realistic progress and expected duration, because images take from seconds to minutes.
3. The Mac's limits are part of the design: memory and model switching are handled for the user, not left to them.
4. One way to make a picture: no choice of quality to understand, further steps (change, retouch, upscale) are explicit.
