# Cloudfree Studio – Manual

The detailed manual: usage, operation, settings and troubleshooting. Getting started and installation are covered in the [README](../README.md) and in [INSTALL.md](INSTALL.md).

A private, local AI studio: chat with a local language model and image generation with Qwen Image 2.1 through the **Draw Things Engine** (the open-source command-line program `draw-things-cli`, without the app, always offline). Nothing leaves the computer. Technical details are in [SPEC.md](../SPEC.md), the product description in [PRODUCT.md](../PRODUCT.md).

This manual describes a Mac with Apple silicon and 32 GB, the full setup: chat with **Qwen3.6 35B-A3B** on MLX ("Qwen" for short, as in the interface) and images with Qwen Image 2.1. With another chat model chosen on the Models page, everything about the chat works the same way; only speed and memory differ. On Windows and Linux PCs, images run on stable-diffusion.cpp with other image models, and dictation and the helper model are not available in this version; what runs where is in [HARDWARE.md](HARDWARE.md).

## Language

The interface is English by default. Settings (⌘,) › **Language / Sprache** switches to German and back; the change applies at once, is saved on the server and is also used by the Mac app's menus and by texts Studio writes for you (chat titles, image descriptions, storyboard plans, the night shift's ratings). Your own chats, prompts and notes are never translated. The default base instruction and the built-in personas follow the language as long as you have not edited them.

## Folders

Code and data are separate. Internal names stay the same so the data stays where it is: package `studio_server`, command `studio-server`, environment variables `STUDIO_*`, default data folder `~/Projekte/studio/` (`STUDIO_HOME`).

- `server/` – Python server (FastAPI, uv project `studio-server`)
- `web/` – interface (React + Vite), built into `server/static/`
- Data lives outside the repo in `STUDIO_HOME`. New installs use English folder names; installs from before December 2026 keep their German names, and Studio detects which one is there. This manual uses the new names:

| New install | Older install | Contents |
|---|---|---|
| `models/` | `modelle/` | chat, helper, dictation and knowledge models; `models/drawthings/` holds the image models |
| `engine/<version>/`, `engine/current` | `engine/<version>/`, `engine/aktuell` | the Draw Things Engine (the valid version is the one the link points to); `engine/llama.cpp/<build>/` for GGUF models |
| `media/images/` | `medien/bilder/` | generated images with metadata; `media/trash/` (`medien/papierkorb/`) the image trash |
| `data/` | `daten/` | chats, jobs, timings, settings, logs, model manifest |

File names inside `data/` follow the same rule, for example `data/system-prompt.md` (older: `daten/grundanweisung.md`) or `data/settings.json` (`daten/einstellungen.json`). The full list is in [SPEC.md](../SPEC.md#layout).

## Starting

**Easiest: the Mac app.** `Cloudfree` lives in `/Applications`. Opening it starts the server and shows Cloudfree Studio in its own window; ⌘Q stops it again. Details, building and installing: [mac-app/README.md](../mac-app/README.md).

Without the app, in Terminal:

1. Change to the repo folder, for example `cd ~/Projekte/studio/website`.
2. Start Cloudfree Studio:

   ```bash
   ./start.sh
   ```

   The script checks for `uv` and `npm`, installs the dependencies if needed, rebuilds the interface if anything in `web/` has changed, reports missing image engine files (as a notice only) and starts the server.
3. In the browser, open `http://localhost:8790`. There is no login: Cloudfree Studio is only reachable on this computer.
4. Stop it with `Ctrl+C` in Terminal. A running image job is cancelled when you do.

Only one Cloudfree Studio runs per data folder at a time. If you start a second one (or an older Studio is still running on port 8790), startup aborts with "Cloudfree Studio is already running with this data folder" or "A server already answers on port 8790" before it touches anything. In that case, first stop the old one, then run `./start.sh` again.

To start only the server: `cd server && uv run studio-server`. Tests: `cd server && uv run pytest`.

Settings via environment variables: `STUDIO_HOME` (default `~/Projekte/studio` on a Mac; Windows and Linux see [INSTALL.md](INSTALL.md#4-choose-a-storage-location-optional)), `STUDIO_MODEL_DIR` (chat model folder or `.gguf` file; overrides the choice on the Models page), `STUDIO_ENGINE_BIN` (default `engine/current/draw-things-cli`, `engine/aktuell/…` in older installs; without the link, the built-in version), `STUDIO_ENGINE_MODELS` (default `models/drawthings`), `STUDIO_HOST` (default `127.0.0.1`; only `127.0.0.1`, `::1` or `localhost` are allowed, anything else aborts startup), `STUDIO_ENGINE_SHA256` (expected checksum of the image engine; default: the verified v26.1128.0, empty = no check), `STUDIO_PORT` (default `8790`), `STUDIO_LLM_IDLE_MINUTES` (default `15`; minutes without use until the chat model is unloaded, `0` = never automatically), `STUDIO_LAYOUT` (`en` or `legacy`, to force a folder layout). Chat backend variables (`STUDIO_LLM_BACKEND`, `STUDIO_LLAMA_SERVER` and others) are listed in [INSTALL.md](INSTALL.md#environment-variables-for-the-chat-backend).

## Models

**First start.** If no chat model is installed, a welcome screen opens: language switch, this computer's hardware, and three sets to download (*Recommended*, *Without extras*, *Minimal*) with their models, sizes and fit. A model whose license needs your consent (Qwen Image 2.1, *Qwen Research License*) has a checkbox; the download stays blocked until you tick it. "Download" shows the overall and per-model progress, "Resume" continues one that stopped, and "Start" opens the chat. "Choose models individually" opens the Models page; "Later" closes the screen for this browser session.

**The Models page** (Settings › Models, the command palette entry "Models", or "Manage models …" in the model pill's popover) shows:

- a note that Studio is offline except for downloads you start, naming the hosts it downloads from;
- this computer: chip, memory, free space and the recommended chat backend (MLX on a Mac with Apple silicon, llama.cpp elsewhere);
- the active chat model, with an amber note when none is installed or chosen, and a warning when less than 25 GB is free;
- the catalog in four groups (chat, image, extras, engines). Each row has the name, badges (Active, Recommended, the fit), a description, the size, roles, backend and a link to the license, and its state with a progress bar ("1.1 GB of 19 GB · 14 MB/s · about 22 min left").

The fit says how a model suits this hardware: **Fits**, **Tight fit** (close other large apps while it runs), **Partly on the graphics card**, **Processor only** (works, but slowly), **Too large** or **Not for this computer**. Below a fit other than "Fits", the row says why.

Actions per model: **Download** (a license that needs consent opens a dialog first; its button is your acceptance), **Pause**, **Resume**, **Cancel** (asks first once data was downloaded; removes only the partial files), **Try again**, **Check files** (sha256 of every file), **Download again** for a damaged model, **Use for chat** (asks first and names the model that gets unloaded) and **Move to Trash** (asks first; never offered for the active chat model). A GGUF model needs the llama.cpp engine; its download is added automatically ("Also downloads llama.cpp (18 MB)").

How downloads behave: one at a time, in order. Only files listed in the catalog, only over HTTPS, only from the catalog's hosts. Every file goes to a `.part` file first, resumes where it stopped, and is put in place only when its size and sha256 match. Studio checks the free space before it starts. A download never starts by itself: after a restart, an interrupted one waits as "Paused" until you click Resume. While a download runs, the security card says so ("A download you started is running. Its connections are not counted as findings.").

After installing, a helper, dictation or knowledge model is used without a restart, and the first chat model installed becomes the active one.

## Image engine status

At the bottom of the sidebar there is always the image engine line: a dot (green = ready, yellow = problem, red = Cloudfree Studio not reachable), "Draw Things Engine" and an info icon. Clicking it opens the "Image engine" window (read-only):

- Name and version of the engine (for example v26.1128.0)
- "Ready" or the full notice of what is missing, plus the affected model files
- The times for "Draft" and "Final" at 1216 × 896, each with "n runs" (measured in Cloudfree Studio) or "Guide value" (no run at that size yet)

There is nothing to toggle and nothing to save. The same window opens via "Details" in the input field when the engine is not ready.

## Only on this computer (decision of 16 Dec 2026)

Cloudfree Studio runs only in the browser on this computer. The server listens exclusively on `127.0.0.1` and `::1`; phones, tablets and other devices on the Wi-Fi cannot reach it. That is why there is no access code and no login. Studio no longer reads the old files `daten/zugangscode.txt` and `daten/sitzungsschluessel.txt` from the time of home network access.

The protection is aimed at foreign websites in the same browser: Studio only answers to the host `localhost`, `127.0.0.1` or `[::1]` with the correct port (against DNS rebinding), rejects requests from other sites (`Origin`, `Sec-Fetch-Site`) and sends strict security headers (CSP with `frame-ancestors 'none'`, `nosniff`, `Cross-Origin-Resource-Policy: same-origin`, `Referrer-Policy: no-referrer`).

The "Image engine" window contains the **Security** section:

- **"Only on this computer":** the server is bound to loopback.
- **"No network traffic":** during a render and a chat answer, Studio checks every 2 s with `lsof` whether the server, the image engine or `llama-server` has an outbound connection. Connections of a download you started on the Models page are not a finding. This is a spot check, not a packet filter.
- **"Image engine checked":** sha256 of `draw-things-cli` against the verified build. If it differs, image jobs are blocked.
- **"Models checked":** the manifest `data/model-manifest.json` with the size and sha256 of every weights file under `models/`. At startup, Studio compares size and modification time; it hashes new or changed files in the background, and only when the workbench is free. "Check now" recomputes all checksums (~20 s for 48 GB). A "checksum differs" finding persists even after a restart until the file matches again or you accept it. If you replaced a model on purpose, "Accept the current state …" accepts the new state. Models installed through the model manager are recorded there right away.

At runtime nothing goes to the internet except downloads you start on the Models page: Studio sets `HF_HUB_OFFLINE=1` and `TRANSFORMERS_OFFLINE=1` before a model is loaded, starts the image engine only with `--local --offline --no-download-missing` and `llama-server` only with `--offline`. A command with `--remote…`, `--cloud…` or `--api-key` is never even started.

## Chat

- **Base instruction (system prompt):** Before every chat, Qwen gets a fixed instruction from `data/system-prompt.md`: date and time, the interface language, local and offline, two sentences about Cloudfree Studio. You can change it in the file or under ⋯ › "Personas and notes …" › "Base instruction"; empty means the default version. "Insert default" only puts Studio's version into the field; yours is replaced only when you click "Save". If you close the dialog with unsaved changes, Studio asks whether to discard them.
- **Answer length:** up to 8k tokens, 16k with thinking. If an answer ends at the limit, "Answer cut short" appears below it; "Continue" lets Qwen keep writing from that point.
- **Answer style:** "Precise · Normal · Creative" in the chip below the input field. Normal with thinking is Qwen's recommendation, plus a penalty against repetition loops.
- **Regenerate and edit:** The circular arrow below the last answer replaces it. The pencil on one of your own messages changes it; everything after it is answered again (no branches). "Send again" on a question without an answer answers it in place.
- **Short AI titles:** After the first answer, the small helper model (Qwen3.5 4B, ~3.4 GB, its own process) writes a title of 3–5 words in the interface language, but only if no image job is waiting and plenty of memory is free. If Qwen3.6 is loaded anyway, it writes the title itself as soon as it has finished the answer; the small model then does not load in addition. It never overwrites a title you set yourself. After 2 minutes without a task, it shuts down.
- **Export:** ⋯ in the header: "Download as Markdown", "Download as HTML", "Copy whole chat", "Print or save as PDF …" (only the conversation, without the sidebar). The HTML file is one self-contained page: styles and images inside, formulas and code as static HTML, no scripts and nothing loaded from the network; it follows the light or dark setting of the computer that opens it. The Mac app asks where to save it.
- **Personas:** Profiles such as writing aid, code or taxes, each with its own instruction, thinking preset and answer style (`data/personas.json`). Choose one in the "Default" chip below the input field; each chat remembers its persona. A persona sets thinking and answer style (the menu says to what); "Default" restores your previous setting.
- **"Remember that …":** If you write "Remember that …" ("Merk dir, dass …" in German), Studio asks "Remember as a note?" below the answer. The bookmark on one of your own messages does the same. Only what you confirm is saved (`data/notes.json`); the notes go to Qwen with every answer and can be changed or deleted in the dialog (deleting asks briefly first). When the sentence cannot be rewritten safely, Studio does not rearrange anything but leaves it for you to check.
- **Context and speed (chat meter):** The header shows for example "12k of 64k" with a small bar ("~" in front: estimated until the next answer). The chevron next to it (or a click on the meter) shows the exact count, the speed (tokens per second) and time of the last answer, the time to the first token, and the total answer time of the chat. From 48k on the meter turns amber with a warning sign and Studio suggests "Summarize and continue in a new chat": Qwen summarizes the chat, and it continues in a new chat with that summary. At 64k (or the model's smaller context) the chat is full and the meter turns red.
- **Search and pin:** The search field at the top of the sidebar searches titles, all messages and attached documents (case and accents don't matter, ß = ss; multiple words must all appear). Clicking a hit opens the chat at that spot and briefly highlights the words; a hit in a document opens the page directly. Esc clears the field. "Pin" in a chat's ⋯ menu (sidebar or header) puts it under "Pinned" at the very top.
- **Documents:** The paperclip in the input field (or dragging anywhere onto the chat) attaches PDF, TXT or Markdown. A file dropped next to the chat does not replace Studio in the tab. Studio extracts the text right away and stores only the text, not the file. Qwen gets the pages with numbers and cites them as "(p. 3)" ("(S. 3)" in German); clicking that shows the page. With several PDFs, the page view shows at the top which documents have that page, and you choose. Studio aborts a PDF that the reader spends more than 60 s on, and clears away unsent attachments after 24 h. Limits: 25 MB per file, about 19k tokens per document (longer PDFs: only the first pages, which is then noted on the attachment), 5 documents per message. Scanned PDFs without text don't work (no text recognition). Long documents cost prefill time, on the M5 about 25–70 s for 19k tokens.
- **Code and formulas:** Code blocks get syntax colors and collapse from 30 lines on; formulas are typeset (KaTeX). Both load only when an answer needs them. HTML blocks have "Preview": sandboxed, without JavaScript and without network.
- **Images in chat:** The paperclip also takes photos (PNG, JPEG, WebP, HEIC), as does dragging onto the chat or pasting with ⌘V (for example a screenshot). Qwen3.6 sees them with its built-in image understanding: checking the math on receipts, reading signs, describing photos. Studio stores only a downscaled copy (1024 px) without location data and other metadata in `data/chat-images/`. At most 4 images per message; in the history, Qwen sees the latest 6. The first image makes Qwen reload once "with image understanding" (a few seconds); after that, Qwen also answers short text questions in this mode. If you then continue a longer chat without images, Qwen reloads once into the fast text mode with prompt cache (5–15 s), instead of rereading the whole history with every message. Clicking the thumbnail on your message shows the image the way Qwen saw it. Sent images stay as long as a chat shows them (including in the chat trash, `data/chats/trash/`). If you permanently delete a chat there, Studio removes its images within an hour. If a message cannot start (for example context full), its images stay in the input field and can be removed again with ×. A GGUF chat model can see images only if its vision projector (`mmproj`) is installed next to it.
- **Dictation:** The microphone next to the paperclip (and in image mode next to the style presets) records through the computer's microphone. Click again: Whisper transcribes the text locally (fractions of a second) and inserts it at the cursor. It listens for the interface language. Esc discards the recording; after 2 minutes it stops by itself. The recording is not saved anywhere. The first time, the browser asks whether localhost may use the microphone. If there was only silence, Studio inserts nothing. Dictation needs a Mac (Whisper on MLX).
- **Knowledge from your folders:** Under Settings › "Knowledge" you share folders ("Add folder …", only inside your home folder; quick picks for Documents, Desktop, Downloads and iCloud Drive). Studio reads PDF (with text), TXT and Markdown in them, including subfolders, but only when idle and on power, with a small local embedding model (Qwen3 Embedding 0.6B on llama.cpp, ~1.5 GB while indexing). If the "Knowledge" chip is on in the chat, Studio looks up the relevant passages for your question and passes them to Qwen; meanwhile "Searching your folders …" appears below the question. Above the question you then see "3 sources from your folders"; Qwen cites them as W1, W2 …, and a click shows the excerpt with its path. If nothing matches, that is shown above the question. "Try a question" in the settings shows what Qwen would get. Removing a shared folder only deletes Studio's index, never your files. Studio lists unreadable files (for example scans without text) there. Studio never downloads files that only exist in iCloud ("Optimize Mac Storage"): they appear in the list as "only in iCloud, not downloaded" and get their turn as soon as you download them in Finder. If Studio is interrupted during a large file, it later resumes at the same point. The first time it reads Documents or Desktop, macOS may ask whether Terminal (or Python) may access them. Knowledge works on a Mac, Windows and Linux (embeddings on llama.cpp). After the update from 2.1.0 a Mac embeds its folders once more by itself (the old MLX model is no longer used; the Models page lists it as "No longer used" so you can move it to the Trash).
- **Prompt cache:** Qwen keeps the computed state of the most recently used chat. The next message in the same chat is just appended, so in long chats the first word comes almost immediately (lab: 39–45× faster). After editing, regenerating, switching the chat, the persona or the notes, and after unloading, Qwen recomputes everything once.

## Images (16 Dec 2026)

- **Descriptions and search:** When idle, the helper model (Qwen3.5 4B with image understanding) writes a short description and keywords for every image, in the interface language. They appear in the image viewer below the prompt, and the gallery search finds images through them ("park bench pigeons"). "Have it rewritten" discards a description. It only computes when nothing else is running and the Mac is on power, and stops after the next word as soon as you start something. After an image job it waits out the cool-down pause, and after every minute of computing it pauses for 30 s so the fanless Air doesn't run hot for hours. If the image model doesn't start, Studio tries three times with increasing pauses and then shows "The image model could not be started" (to try again: turn the switch off and on again, or restart Studio). To pause: Settings › "Knowledge" › "Describe images".
- **Discuss and review in chat:** In the image viewer, "Discuss" opens a new chat with the image in the input field. "Get a review" sends the image straight to Qwen3.6: Is the lettering right, does the image match the prompt, are there flaws in hands or faces? At the end there is a better prompt; "Use in Image mode" puts it into the input field for the next draft.

Measured and justified in the lab notes of 16 Dec 2026 (`~/Projekte/studio/medien/labor-2026-12-16/LABOR.md` in the owner's data folder, not part of the repo).

- **Final as refinement:** "Refine as final" in the viewer takes the draft as the source image (img2img with the base model, same size, same seed): composition and lettering stay, the detail gets finer, in about 70 s instead of a good 4 minutes. The arrow next to it opens a slider from "Close to the draft" to "Free" (0.35–0.75, default 0.55; from 0.7 on it gets slightly grainy) and "Rather render from scratch" (40 steps, a different image). In the gallery the final sits on top of its draft (small edge below it, stack icon); in the viewer, "Compare" or the V key shows both images with a slider.
- **No negative prompt:** With these models (CFG 1) it has no effect. The field is gone; older images keep showing their stored negative prompt.
- **Variants ×4:** The "×4" chip in the composer starts four drafts with seeds s, s+1, s+2, s+3. They sit side by side in the gallery, labeled "1/4" to "4/4". In the viewer, "Variants ×4" makes four new ones from a draft (not on edited images). If the composer is set to "Final", "×4" switches it to "Draft", because variants only exist as drafts. Around 3 minutes of full load; the final that follows runs warmer and slower.
- **Formats:** landscape, portrait, square, wide and story, plus 4:5, 3:2, 2:3, 21:9 and phone wallpaper. There is deliberately no 2-megapixel tier (8.7 min, and the lettering gets worse).
- **Upscale:** in the viewer 2× (~15 s) or 4×, without a new image (ESRGAN). Needs Real-ESRGAN in `models/drawthings/` (install it on the Models page if it is missing); if the file is missing, Studio says so.
- **"Change …":** in the viewer, an instruction ("Change the sign so it reads …"), computed with Turbo in ~70 s. With "Only in one area" you paint over the spot in the image; outside it, the original stays pixel for pixel. Good for lettering and objects, weak for light and time of day. Always edit from the original; every round makes the image a little grainier. While painting, "Back" (or ⌘Z, or ⌫) removes the last stroke, "Clear" removes all of them. Marking only works with a mouse or trackpad. Esc only closes the change form; the viewer stays open; F, V and ⌫ don't act on the image there. For an edited image, "Use prompt" and "Refine as final" take the original's scene, not the instruction.
- **Your own photo:** the image icon in the composer (or dragging onto the input field) takes PNG, JPEG, WebP and HEIC. Studio stores only a cleaned copy without EXIF and location data in `data/templates/` and clears it away after 24 h once nothing needs it any more. "Starting image" with a strength setting (low = close to the photo) or "Reference" (a model for person, clothing, mood). If you drag something other than an image onto the input field (PDF, ZIP), Studio says so; a file dropped next to the input field does not replace Studio in the tab. Studio rejects photos over 100 megapixels.
- **Characters:** "@" in the composer inserts a character or opens "Characters". A character has a name, a description (in English) and a photo. "@Mia" in the prompt becomes the description, and the photo goes along as a reference. This makes characters similar, not identical; at most two per image. "@Name" lands at the cursor position. Variants, final, "Use prompt" and "Again" keep "@Mia" so the photo goes along again.
- **Favorites, stars, search:** Star in the viewer (F key) and 1–5 stars under "Rating". The search field at the top in image mode searches prompts, sheet numbers, instructions and characters across the entire gallery; accents don't matter. The server filters the gallery views ("All images", "Drafts", "Finals", "Favorites"), so the counts are right even with a thousand images. "All images" counts tiles: a draft under its final doesn't count separately. After a search, VoiceOver says how many images were found.
- **Trash:** "Move to Trash" (or ⌫ in the viewer) does not ask, but offers "Undo" in the notice. The "Trash" view shows all images in it with "Restore" (focus then jumps to the next image). Studio never deletes permanently unless you set a retention period in the settings; otherwise that can only be done in Finder (`media/trash/`).
- **Download:** with a descriptive name (`B-0012_final_watchmaker-workshop.png`) and prompt, seed and model in the PNG. "PNG without metadata" for sharing; older JPEG images come out as PNG without EXIF and location data.
- **Again:** On a failed job, "Again" starts exactly the same job again: same kind (refine, edit, retouch, upscale, photo), same instruction, same photo, same characters. If the source image is now in the trash, Studio says so. If a job's source image is missing when it starts, it fails immediately, without unloading Qwen for it.
- **Running final:** The engine doesn't provide a live preview. When refining, the tile therefore shows the draft dimmed under the progress. A light veil covers the part still to come and recedes to the right with each step. When the final is done, the tile crossfades from the draft to the final in one second.
- **Style presets:** The palette icon in the composer appends an English addition to the prompt, for example "35mm film" (`shot on 35mm film, natural film grain, soft contrast`), "Product photo", "Portrait", "Golden hour" or "Watercolor". The text is visible in the field and can be edited. A check mark shows which presets are already in; choosing one again takes it back out. The menu stays open, so you can choose several in a row (Esc closes it). Costs no memory.
- **Prompt history:** The up arrow in the empty prompt field (or with the cursor at the very start) brings back earlier prompts, the down arrow goes forward again, Esc restores your own text. Above the field it says "Earlier prompt 2 of 14". The history lives only in this browser (`localStorage`, the last 50); the prompts of the loaded gallery are added, edited images excluded.
- **English prompts:** The image models work best with English prompts. If Studio detects an English prompt (for example after "Improve with Qwen"), the field gets `lang="en"` and the browser's spell check treats it as English. This also applies to "Change …" and the character description (which is always English).

## Images from chat and storyboards (16 Dec 2026)

- **Order an image in chat:** In the chat, write for example "Paint me the workshop at night". Qwen orders a draft by itself; below the answer a card appears with the sheet number, the progress and then the image. "View" opens it large, "Refine as final" renders a final from it (only when you click), "Cancel" stops the job. Qwen is unloaded for the render; with your next message it reloads (a few seconds) and knows that the image is done. Qwen cannot see the image; for that there is "Discuss" in the image viewer. To turn it off: Settings › "Chat" › "Images in the chat".
  - If a document is attached in the chat or passages from "Knowledge" are added, Qwen doesn't order by itself: the card is dashed and labeled "Suggestion". With "Order draft" Studio renders it, "Drop" discards it. This way, text from a file cannot trigger images.
  - Studio orders at most 4 drafts per answer. If Qwen wanted more, a note below the cards says how many were dropped.
  - Afterwards the card shows "Final queued", so that no second one is created. If you decline the battery prompt, nothing else happens.
- **Storyboard:** In image mode, on the left, "New storyboard". Type the story, choose the number of shots (2–12), the format and optionally an English style, then "Plan the shot list". Qwen plans all shots in one run (you can leave the page); titles and descriptions come in the interface language, the image prompts in English. In the shot list you change title, description and prompt, reorder with the arrows, delete or add shots; everything saves immediately. A new shot is saved as soon as it has a prompt; if you leave the prompt field empty, Studio marks it red. "Render all" first saves your latest changes, then queues all shots as drafts, and the contact sheet shows them in order. On an image: "Re-roll" (new seed; the old image stays in the gallery, but no longer in the contact sheet) and "Refine as final". With "Random seed" each shot gets its own seed, even if a character with a fixed seed appears in it. The menu at the top right plans again or deletes the storyboard; the images stay in the gallery.
- **Characters stay consistent:** Every character has a fixed seed (characters dialog via "@"). As long as you don't set your own seed in the input field, every image with `@Name` is rendered with that seed; description and reference photo go along as before. Turning off "Same seed for every image" makes the images random again.

## Projects and night shift (16 Dec 2026)

- **Projects:** At the top of the sidebar, below the "Chat | Image" switch, there is "All projects". That's where you create a project ("New project …"): a name, what Qwen should know about it (for example deadlines, colors, people involved) and optionally an English image style. When a project is selected, the sidebar shows only its chats and the gallery only its images. New chats and new images belong to it automatically: Qwen gets the context in every chat of the project, and the style is appended to every image prompt (including finals and the prompt helper). You move existing chats via ⋯ › "Move to project …", and images via the selection (⌘-click) › "Add to project …". "All projects" shows everything again; in an empty project, "Show all projects" takes you there. If there is no project yet, you create one directly in that dialog ("New project …"), and it is selected right away. With a mixed selection you choose the target yourself, including "No project". If you close the project dialog with changes (Esc, clicking outside, "Cancel"), Studio asks "Discard changes?". Deleting a project leaves its chats and images in place.
- **Night shift:** In image mode, on the left, "Plan a night shift". Type one or more English prompts, the number of drafts for each prompt (up to 48 per night), the format, how many finals there should be in the morning, and the start (from 10 PM, or "Now"). The drafts then sit in the queue as "Render later": they only run on power, after your own jobs, with a cool-down pause in between. When all are done, Qwen looks at every draft and gives it points with a one-sentence reason; the best ones (5 points or more, spread across your prompts) become finals via refinement. Before Qwen is loaded for rating (about 23 GB), Studio checks free memory; if other apps take up too much, it shows "Waiting for memory, then Qwen rates" and retries every 30 seconds. In the morning Studio reports "Night shift finished"; the overview shows the finals and all drafts sorted by points. The points are Qwen's estimate, not a measurement. "Start now" doesn't wait for the night, "Stop the night shift …" takes everything still waiting out of the queue; finished work stays in the gallery. Don't close the Air's lid at night.
- **Custom LoRA:** not available. The image engine (draw-things-cli v26.1128.0) cannot train LoRAs for Qwen Image 2.1 ("Unsupported LoRA trainer model version").

## Controls (16 Dec 2026)

- **Command palette ⌘K** (or the ⌘ icon next to "Cloudfree Studio"): type and press ↵. Finds chats (title and content), images (prompt, sheet number), your earlier prompts and actions such as "Unload Qwen", "Refine a final from the current draft", "Show favorites", "Models" or "Operations". "B-0012", "b12" or just "12" jumps straight to that image; if it is in the trash, the palette says so. If an action isn't available right now, the reason is shown next to it. ⌘K again or Esc closes it.
- **New chat** is ⌘⇧O.
- **? shows all keyboard shortcuts.** Single-key shortcuts have no effect while you are typing in a field.
- **Viewer:** E renders the final (like "Refine as final"; if one already exists, E opens it), P takes over the prompt, F, V and ⌫ work as before. Z or a double-click shows the image at original size (100 %); doing it again fits it back in. On the trackpad, spreading two fingers zooms up to 400 %, dragging or scrolling pans, and `+`, `−` and `0` work too. While zoomed in, swiping and the arrow keys don't page to the next image (the arrows pan instead); Esc first fits the image and closes on the second press.
- **Tidying up the gallery:** Right-clicking an image opens a menu ("Refine as final", "Variants ×4", "Use prompt", favorite, "Move to Trash"). ⌘-click selects images, ⇧-click selects everything up to that image, ⌘A selects all loaded images (more than 200 are sent to the server in several batches). A bar appears at the bottom with favorite, "Not a favorite" and "Move to Trash"; ⌫ does the same, Esc clears the selection. The trash takes them all at once, and "Undo" brings them all back.

## Status, queue and settings (16 Dec 2026)

- **When will it be done?** A long job shows the clock time ("done around 2:32 PM"), the queue shows "all done around 2:51 PM". The estimate knows about the fanless Air: it slows down after about a minute of full load, and Studio learns from your long runs by how much (`data/waerme.json`, the same name in both layouts). Runs that start right after another render (chip already warm) don't count. If the steps get noticeably slower, the tile quietly shows "Chip warm · 6.8 s/step".
- **Controlling the queue:** Drag rows by the handle on the left (or focus the handle and use ↑/↓). The up arrow puts a job next in line, even one scheduled for later. "Pause" (above the queue, in the sidebar or in ⌘K) holds everything; the running job finishes, and the pause survives a restart. A job that is currently waiting for free memory then won't start either. If a job starts while you're dragging, the others still get reordered. "Resume" continues.
- **Model pill:** says for example "Qwen ready · unloads in 12 min". The popover takes real measurements: what the chat model (with "with image understanding" in image mode), the image model, the helper model, Whisper (only shortly after a dictation) and other apps currently occupy, what is free, plus memory pressure and swap. "Unload now" frees the chat model's memory. "Manage models …" opens the Models page.
- **Prompt helper during an image:** Qwen3.6 and the image model never compute at the same time. So the prompt is usually written by the small helper model (Qwen3.5 4B, ~3.4 GB): immediately, even while an image is rendering (the documented exception "small may run in parallel"; lab: no swapping, but both get somewhat slower, and a draft then takes ~10–15 s longer). Above the input field it says who is writing ("Qwen3.5 4B is writing the prompt · next to the image job, both a little slower …"). If Qwen3.6 is already loaded and free, Qwen3.6 writes it. Only if the helper model is missing or too little memory is free does the reason appear above the input field, and "Improve afterwards" queues Qwen3.6 directly behind the running image. If a render needs the space, Studio first unloads an idle helper or dictation model (likewise the models of the idle-time work, shown in the popover as "Idle work · …"). Before Qwen3.6 loads, all idle small models leave memory; and if there isn't room for dictation, the prompt helper or the search in your folders, the idle-time work gives way first.
- **Done notification:** The tab shows the progress ("62 % · B-0004"). You turn on notifications in the settings; the browser asks for permission once. They only arrive when Studio isn't in front, and only name the sheet number, never your prompt (macOS keeps notifications in Notification Center). In image mode, a notice with "View" appears if the finished image isn't visible.
- **Settings** (⌘, or the gear next to ⌘): language, models, when Qwen unloads, default format for new images, notifications and tab title, when "night" begins and how long the cool-down pause lasts, a retention period for the trash (default: never; with a period set, Studio permanently deletes older images and asks first), base instruction and personas, knowledge. The image engine stays fixed; the page only shows what it uses. Stored in `data/settings.json`.

## About and updates (2.1)

Settings › "About & updates" shows the version and how Studio was installed. Studio never looks for updates by itself: only the button "Check for updates" asks GitHub once (`api.github.com`, the latest release of `jkaem33/cloudfree-studio`; nothing about you is sent). A failed check says so and is never shown as "up to date". If a newer version exists, you see its notes as plain text and a link to the release page.

- **Git install on a release tag with no changed files:** "Download and install …" asks first, then runs the same steps as `./setup.sh --update` (Windows: `.\setup.ps1 -Update`): fetch the tags, switch to the new release, update the Python and interface packages, build the interface. Progress and the last lines of output appear below; chats, images, settings and models are not touched. Then "Restart now …" asks again: the Mac and desktop apps start the new version themselves; started from a terminal, start Studio again with `./start.sh`. From the start of the update until the restart, Studio starts no new answers, image jobs, downloads or background work (its files on disk already belong to the new version); such requests are refused with a note to restart first. The same holds after a failed update that already switched the release: follow `logs/update.log` (it names the command to go back) before restarting.
- **Anything else** (a development checkout, changed files, a download without Git): Studio says why it cannot update itself and links to the release page.
- **Mac app and desktop app:** they do not update themselves. Download the new version from the release page and compare it with `SHA256SUMS.txt`.

## Local API (2.1)

Settings › "Local API" turns on an OpenAI-compatible interface at `http://127.0.0.1:<port>/v1` (off by default): `/v1/models` and `/v1/chat/completions` (with streaming). Programs on this computer use it with the token shown there ("Show", "Copy token"; "New token …" makes the old one invalid at once). Browsers and other computers are refused. It answers with the active chat model and follows the same rules as a chat: it waits while an image renders and loads or unloads Qwen as usual. The settings show the address, a curl example, the limits and how many requests came in. Examples for Python and editors are in `docs/LOCAL-API.md`.

## Operations (battery, memory, log file, diagnostics, export)

The "Operations" line at the bottom of the sidebar shows power and free disk space and opens the diagnostics: status, measurements (time to first token, seconds per step), versions, the most recent errors and the export. Prompts and chat texts never appear there. The time to the first token "with loading" counts from sending to the first word, including the time the chat model needs to load.

- **Keeping the Mac awake:** While an image renders or Qwen is answering, `caffeinate -i` runs. With the lid closed on battery, the MacBook still goes to sleep.
- **Battery:** Before a final on battery, Studio asks first ("Start now anyway" or "Render later"). Below 20 % on battery, no new job starts; on power or from 25 % on, it continues. If this pause is already active, the button is called "Queue": the final then waits in the queue until things continue.
- **Render later:** A final marked this way (moon button in the queue) only starts on power when nothing else is waiting, with a 3-minute cool-down pause after the last run.
- **Memory guard and disk space:** Before the engine starts, 10 GB (draft) or 11 GB (final) of memory must be free; otherwise the job visibly waits, for at most 10 minutes. "Cancel" and the moon button ("Render later") also work during this wait. Below 2 GB of free disk space no render starts; Studio checks this before it unloads Qwen, so your chat stays loaded.
- **Log file:** `data/logs/studio.log` (1 MB × 5, the rotated files also readable only by you), in English, without prompts and without secrets.
- **Interrupted answers:** An answer in progress is saved every 3 s. After a crash it appears in the chat as "Interrupted" with "Regenerate".
- **Broken chat files** (unreadable JSON or messages without role/text) are copied to `data/broken/chats/` and reported in the sidebar; the original stays in place.
- **Image worker:** If it crashes, Studio restarts it and requeues stuck jobs.
- **Chat backend crash:** If `llama-server` stops unexpectedly, the model counts as unloaded and the next message loads it again.
- **Export:** "Download archive" delivers a ZIP with chats (JSON and Markdown) and images with their metadata, without trash, logs, models and credentials. The file names inside follow the interface language (`README.txt` and `images/`, or `LIESMICH.txt` and `bilder/` in German). If an image disappears during the export (for example into the trash), only that one is missing; the README lists it under "Skipped".
- **Answer cuts off:** If the Mac wakes up or the tab reloads, Studio fetches the missing parts of the running answer and keeps writing live, with no gap and no duplicate text.

### Pre-commit checks

Set up once:

```sh
cd web && npm install && npm run lint:setup && cd ..
scripts/install-hooks.sh
```

After that, every commit checks what it changes: `server/` with ruff and pytest, `web/` with tsc, ESLint and Vitest (about 25 s together). By hand: `scripts/pre-commit.sh --all`, in the web folder `npm run check`. In an emergency, without checks: `git commit --no-verify`. To remove: `scripts/install-hooks.sh --remove`.

### New version of the image engine

1. Put the program at `STUDIO_HOME/engine/<version>/draw-things-cli`.
2. Unload Qwen and don't let any image jobs run.
3. `scripts/verify-engine.sh <version>` renders the draft with seed 42 and compares it pixel for pixel with `engine/referenz/entwurf-s42.png` (`--final` additionally checks the final, ~4 min).
4. `scripts/verify-engine.sh <version> --release` records the checksum in `engine/freigaben.json` and repoints `engine/current` (`engine/aktuell` in older installs), but only if the image is bit-identical or within the noise. Then restart `./start.sh`. Rolling back works the same way with the old version.

During the check, `engine/.pruefung.lock` exists. Studio then starts no image job (sidebar: "Paused · engine check") and doesn't load Qwen; a chat reports that the image engine is being checked and can be repeated afterwards with "Regenerate". If Studio doesn't answer unambiguously (error page, timeout), the script would rather abort (exit 3) than compute alongside Studio. The lock is checked again before every image. `--make-reference` together with `--release` only works for the version that is already released: a new version is always checked against the old reference first. The script's output follows the language stored in that `STUDIO_HOME`; the older German flags (`--freigeben`, `--referenz-anlegen`) and the old script name `scripts/engine-pruefen.sh` still work.

The version number of the built-in, verified build lives only in `server/src/studio_server/engine.py` (`ENGINE_VERSION`, `ENGINE_SHA256`). For this version the built-in checksum always applies; an entry in `engine/freigaben.json` cannot override it.

## Image engine

The image engine runs as a separate process for each image job. When the image is done (or cancelled), the process ends and all of the image model's memory is free again. Before every image job, Studio unloads the chat model, because the two don't fit into 32 GB at the same time. Every image records in its metadata which engine rendered it; Studio measures the times per preset and image size.

**The times are shown live in Studio** (sidebar footer › "Image engine"). For each preset it shows either "n runs" (the average of real runs in Studio) or "Guide value" (no run at 1216 × 896 yet). Timing uses Studio's clock from the start of the process to the finished image, so it includes program start, loading and saving. That is the time you actually wait. Failed runs (including gray or single-color images) don't count.

Without runs of your own, Studio shows the measurement taken in Terminal on 16 Dec 2026 as the guide value: draft 45 s (measured 41–54 s), final 257 s. The last run in Studio on the same day (1216 × 896, fanless MacBook Air M5) took 44 s for the draft and 214 s for the final, at a ~15.5 GB system peak; engine and models take up 24.4 GB on disk.

The image engine sits behind an interface (`image_engines.py`), so another engine (for example for Linux or Windows) can be added later. Today the Draw Things Engine is the only one, and it needs macOS on Apple silicon.

### Decision of 16 Dec 2026

Until 16 Dec 2026, Studio could switch between the Draw Things Engine and MLX (mflux). On that day the owner decided on the Draw Things Engine (1.7× faster for drafts, 2× for finals, lettering in the image correct in 4 of 4 test images, 24.4 GB instead of 37.5 GB). The mflux code and the engine choice have been removed. Older images created with mflux still show "Engine: MLX (mflux)" in the viewer.

### Draw Things Engine

For every image job, Studio starts the program `draw-things-cli` (version v26.1128.0) as a separate process, always with `--local --offline --no-download-missing`: no network, no cloud, no downloads. When the image is done, the process ends and the image model's memory is free again. The Draw Things app does not need to be running for this.

Required files (installed by `setup.sh` or on the Models page as "Qwen Image 2.1" and "Draw Things engine"):

- Program: `engine/current/draw-things-cli` (link to `engine/v26.1128.0/`, executable)
- Models in `models/drawthings/`:
  - `qwen_image_2.1_turbo_i8x.ckpt` (draft, "Qwen Image 2.1 Turbo")
  - `qwen_image_2.1_i8x.ckpt` (final, "Qwen Image 2.1")
  - `qwen_3_vl_8b_instruct_i8x.ckpt` (text encoder, for both)
  - `qwen_image_2.1_vae_f16.ckpt` (VAE, for both)

Studio creates a `custom.json` in this folder (or adds to it) so that the engine finds the two Qwen Image models even without a network.

Settings (measured, please don't change): draft 8 steps, shift 6.5; final 40 steps, shift 1 with resolution-dependent shift. Both: CFG 1, sampler "DDIM Trailing", seed mode "Scale Alike", no hires fix. Final as refinement: base model, 24 steps, strength 0.55 with the draft as `--image`. Upscaler only for "Upscale" (optional, `realesrgan_x2plus_f16.ckpt` and `realesrgan_x4plus_f16.ckpt` in the same folder, ~34 MB each).

## Troubleshooting: image engine

If Studio shows "Image engine not ready", image jobs wait until everything is in place. Studio checks the engine again every 10 seconds; chat keeps working.

- **"Image engine missing" / "… is not executable":** Check the path (`STUDIO_ENGINE_BIN`); if necessary, run `chmod +x` on the file, or install the engine on the Models page.
- **"… is missing" / "… is incomplete":** A model file is missing or is still being copied. Studio compares the file size with the expected size. "Check files" on the Models page shows which file.
- **"… is not readable":** Check the access permissions. Never put the model folder inside the Draw Things app's container (`~/Library/Containers/…`): the engine cannot read it there and then only produces gray noise. Studio therefore refuses that folder.
- **"The image engine returned only gray noise":** The engine could not read the weights even though the files are there. Studio discards such images.
- **"The image engine returned an empty, single-color image":** The engine saved a single-color area (for example completely black) and still reported success. Studio discards such images; the job ends with an error and doesn't count toward the timings. Check the model folder's access permissions and try again with a different seed.

More notes:

- **Chat waits:** While an image is being created, the chat model is unloaded, because both models don't fit into 32 GB at the same time. The chat starts automatically afterwards.
- **Freeing memory from the chat model:** When loaded, Qwen3.6 takes up ~20 GB. Studio frees it in four ways: automatically after 15 minutes without use (configurable in the settings or with `STUDIO_LLM_IDLE_MINUTES`), immediately with "Unload now" in the model pill at the top right (only while Qwen isn't answering or loading), before every image job, and when Studio quits. The next chat message loads it again (~4–6 s). The pill's popover shows when it will unload ("Unloads automatically in ~12 min") and why it was last unloaded.
- **Progress:** Step and phase come directly from the engine ("loading model", "Step 3 of 8", "saving"). Once two steps are done, the remaining time is calculated from the real step duration; before that, from previous run times (`data/timing.json`; without a run of your own, from the guide value).
- **Cancel:** Waiting and running jobs can be cancelled. A running job is ended immediately (SIGTERM to the process group); no half-written file is left behind.
- **Heat:** The fanless Air slows down on long runs (final: steps go from ~4 to ~7 s). The remaining time therefore follows the most recent steps, not the first ones.
- **Side effect:** On every run the engine creates an empty folder `~/Documents/Models`. Studio removes it afterwards if it didn't exist before and is empty.
- **Server killed hard:** If an engine (or `llama-server`) keeps running after a server crash, Studio terminates it on the next start.
