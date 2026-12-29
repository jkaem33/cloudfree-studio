# Cloudfree Studio – Manual

How to use every part of Studio. Installation is in [INSTALL.md](INSTALL.md). Which feature runs on which computer is in [HARDWARE.md](HARDWARE.md#features-per-system).

**⌘** is the key on a Mac; on Windows and Linux use **Ctrl**.

**Contents:** [First steps](#first-steps) · [Chat](#chat) · [Knowledge](#knowledge-from-your-folders) · [Images](#images) · [Storyboards](#storyboards) · [Projects](#projects) · [Night shift](#night-shift) · [Workspace](#workspace) · [Workflows](#workflows-schedules-and-the-agent) · [Image editor](#image-editor) · [Video](#video-and-guided-pictures) · [Timeline](#timeline) · [Audio and music](#audio-and-music) · [Models](#models) · [Settings](#settings) · [Backup](#backup) · [Security](#security-and-network) · [Operations](#operations) · [Troubleshooting](#troubleshooting-image-engine) · [For developers](#for-developers)

## First steps

1. **Start.** Open the app, or run `./start.sh` (Windows: `start.ps1`) and open `http://localhost:8790`. There is no login: only this computer can reach Studio.
2. **Get a model.** Without a chat model, a welcome screen opens. It shows your hardware and up to three sets with what they contain and how much they download: *Recommended*, *Without extras* and *Minimal*. If a model has a license with conditions, the download stays blocked until you accept it. The chat model loads first: as soon as it is there, **Start chatting** takes you to the chat while the rest loads in the background. The Models page and the model display above the chat show the progress. "Later" closes the screen.
3. **Chat.** Write in the field at the bottom and press Enter. The first answer takes longer, because the model has to load. On power, and if enough memory is free, Studio starts loading while you type; on a Mac it then also reads the chat so far.
4. **Make an image.** Switch to **Image** at the top of the sidebar, describe an idea in any language, click **Improve prompt** if you like, then **Generate**.

⌘K opens the command palette: it finds chats, images, earlier prompts and actions, and also opens the workspace, switches light and dark and shows the security modes. `?` shows all keyboard shortcuts.

**Stop:** quit the app with ⌘Q, or press Ctrl+C in the terminal. A running image is cancelled. Only one Studio can use a data folder at a time.

## Chat

- **Answers:** **Think** lets the model think first; that is slower and often more thorough. **Short** ends the thinking after about 1,000 tokens (word pieces), which can cost quality on hard questions; **Full** takes as long as it needs. A few models can only think in full; the line above the answer then says so. The chip next to it sets the answer style: Precise, Normal or Creative. An answer has room for 8,192 tokens, with thinking for more: 9,241 (**Short**) or 16,384 (**Full**), thinking included. If it ends early, **Continue** goes on from there.
- **Two windows:** a chat that is open twice stays in step. If one window missed newer messages, a changed question or **Regenerate** is refused there first; your text stays and the missing messages appear. If a chat is deleted in one window, the other one says so.
- **Another answer:** **Regenerate** below the last answer writes a new one, with the thinking and the answer style of the question, not those the chips show now; to change them, edit the question. Up to ten earlier answers stay under **Previous answers**; **Use this answer** brings one back, but not while the current answer shows images.
- **Change a question:** the pencil on your message. Everything after it is replaced. If the new answer breaks off, the old messages come back, and your changed question with the start of its answer waits above them to be used or discarded. A change you have started stays open when you look at another chat. To keep the old version, use **Branch from here** first: it copies the chat up to that message into a new one.
- **Long chats:** the meter in the header shows how full the context is, for example "12k of 64k". Click it for speed and time. From 75 % on, Studio suggests **Summarize and continue in a new chat**. A full chat takes no more messages.
- **Find and sort:** the search field in the sidebar searches titles, messages and attached documents. The ⋯ menu of a chat pins, renames, moves or deletes it. **Deleted chats** at the end of the list shows what you deleted: read it, restore it, or delete it for good together with its images and documents.
- **Save and print:** ⋯ in the header offers Markdown, Word (.docx), Excel (.xlsx), HTML, copy, and print or PDF. Word, Excel and HTML open beside the chat first; the arrow at the top saves the file. The page symbol **Open as document** under an answer does the same with this one answer, as Word or Excel. That file holds only the answer itself, without names and dates; it is named after the heading the answer starts with, or else after the chat. In Excel, a table starts in the first column. The HTML file is one page without scripts.
- **Temporary chat:** the dashed bubble at the top of a new chat starts one that is never written to the disk; only pictures and documents you attach are there meanwhile. All of it is gone when you delete the chat or quit Studio; **Keep this chat** saves it after all. It does not look into earlier chats by itself.
- **Edit an answer as a document:** the page with a pencil under an answer opens it as text. Mark a passage and say what should change, and the chat model rewrites only that passage. You see the difference first and decide. The version before stays under the question.
- **Charts and diagrams:** ask for a chart, or let the model decide. Studio draws bars, lines, areas and pies from the numbers of the answer, and flowcharts and sequences from Mermaid code. **Table** and **Code** show what is behind it. Check the numbers: they come from the model. Exports contain the table instead of the picture; other Mermaid diagrams stay code.
- **Prompt library:** save a message you use often and insert it later.
- **Titles:** with the helper model, Studio writes a short title after the first answer. It never replaces a title you chose.

### Documents and images

Attach files with **+** › **Attach document** or drag them onto the chat. Type `/` at the start of a message for commands and your saved prompts.

| | Formats | Limits |
| --- | --- | --- |
| Documents | PDF, Word (.docx), Excel (.xlsx), text (TXT, Markdown, LOG, subtitles), tables (CSV, TSV), data (JSON, XML, YAML, INI, TOML) and code (such as Python, JavaScript, Java, C#, SQL, HTML) | 25 MB per file, 5 per message; about 60,000 characters of each document are used (fewer of a table of numbers, at least 40,000), 90,000 per message |
| Images | PNG, JPEG, WebP, HEIC, also pasted | 40 MB per file, 4 per message; the model sees the latest 6 of a chat |

- **See a document as it is:** click it, before or after sending. It opens beside the chat, or over it if the window is small. Drag the edge to change the width; Esc closes it. **Text for the model** shows what the model got from it.
- The model gives page numbers such as "(p. 3)"; click one to see that page of the PDF. If a document was too long, a note on it says which part was used.
- Word files look close to Word, but not identical: lines and pages can break elsewhere, and pictures in formats only Office knows (EMF, WMF, TIFF) or far too large are missing. Text boxes lose their background color. Excel files show values, formats, table styles and merged cells, but no charts, pictures or conditional formatting, and very large ones only in part. Very large pictures in a PDF (over 75 million pixels) are left out. The panel says when something is missing; download the file to see everything.
- A Word file that unpacks to more than 120 MB, or is extremely long, is attached as text only. Studio does not keep the file then, so keep your own copy. A Word file with more than about 1,600 full pages is kept, but shows only its text.
- Studio keeps the file with the chat and removes it once the last chat that shows it is deleted for good. Documents you attached before Studio kept files open only as text.
- **Scanned PDFs** have no text at first. Click **Read the text now** in the red box: Studio recognizes the text page by page, attaches it with its page numbers and keeps the PDF itself. You can stop at any time. This works for up to 25 pages and 20 MB. On Windows and Linux it needs the model **PP-OCRv6**; if it is missing, the button names its size and downloads it first, after any download that is already running. Check important numbers against the PDF, because the recognition can misread. On Windows and Linux it has not been tried on a real PC yet.
- Tables, data and code are attached as the plain text of the file. An HTML page shows its source, not the page.
- Images need a chat model that understands them; the Models page marks these. Studio stores a copy of 1024 pixels without location data.

### Personas, notes, skills and the base instruction

Open them with ⋯ › **Personas, notes and skills …** or in Settings › Chat.

- A **persona** has its own instruction, thinking and answer style. Each chat remembers its persona.
- **Notes** go to the model with every answer. If you write "Remember that …", Studio asks before it saves the note.
- A **skill** is a saved instruction for one kind of task, such as minutes of a meeting. The model sees only its name and when it applies, and fetches the instruction when your question calls for it; the answer then names the skill. Type `/` to choose one yourself. Up to 30 skills. How reliably a model fetches the right one depends on the model.
- The **base instruction** comes before every chat. **Insert default** puts Studio's version in the field; nothing changes until you save.

### Dictation and reading aloud

The microphone next to the **+** records up to 2 minutes. Click it again to insert the text, or press Esc to discard it. A recording also stops when you go to another page or open a window over it. What you said is still written, into the text where you started. The recording is not stored. This needs a Whisper model from the Models page: on a PC, Whisper Small, or Whisper Turbo for a strong processor. Dictation on a PC is not yet tested on real hardware. The speaker symbol reads new answers aloud with a voice of your system.

### Images from the chat

Ask for a picture, for example "Paint me the workshop at night". The model orders the image, and a card shows the job and then the picture. At most 4 images per answer are ordered. If the answer uses a document or your folders, the card is only a suggestion until you click **Order image**. Settings › Chat › **Images in the chat** turns this off.

## Knowledge from your folders

Studio can look up answers in folders you choose.

1. Install **Qwen3 Embedding** on the Models page.
2. Open Settings › **Knowledge** › **Add folder …**. Only folders inside your home folder are possible, not hidden ones and not Studio's own.
3. Wait. Studio reads the files only while nothing else runs and the computer is on power.
4. Turn on **Knowledge** below the chat field and ask. The answer names its sources as W1, W2 and so on; a click shows the passage. **Knowledge collection** limits the search to some folders.

It reads PDF, Word, Excel, TXT and Markdown. Limits: 20 folders with 5,000 files each, 25 MB per file (text files 5 MB). The settings show how many files were skipped or could not be read. **Try a question** shows what the model would get.

Studio never changes your files and never downloads files that are only in iCloud. An answer uses at most six passages, so knowledge suits questions about details, not "summarize the whole folder". In the Enterprise mode, folders cannot be shared.

### Earlier chats

Ask "What had we decided about the invoices?", and Studio looks through your other chats and gives the model up to five fitting passages. **+** › **Earlier chats** turns this on for every question in the chat. The passages stand above your question; a click opens the chat they come from. It needs no extra model. It finds words, not meanings: name the subject the way you wrote it then. Deleted and temporary chats are not searched.

## Images

### Make an image

- Describe the picture and choose **Generate**. The line below shows model, steps and expected time. There is no choice of quality: Studio 3.0 removed the former **Final**, because the fast model gives the better pictures. Your older finals stay in the gallery.
- **Improve prompt** turns your idea into an English prompt. The image models follow English best.
- **Size:** ten formats from square to 21:9.
- **Seed:** the starting number for randomness. Same seed, prompt, size and model give the same picture. Leave it empty for a new one each time.
- **Variants ×4** makes four images with consecutive seeds.
- **Style snippets** add an English phrase such as "35mm film" to the prompt.
- **Photo:** your own picture as a starting image or as a reference for people, clothing and mood. Up to 100 megapixels; Studio keeps a copy without location data and removes it later.
- **Characters:** type `@` to create one with a name, a description, a photo and a fixed seed. `@Mia` in a prompt brings them all along. Characters look similar, not identical. At most two per image.
- The up arrow in an empty prompt field brings back earlier prompts.

On a Mac you can also choose an installed FLUX.1 Schnell, FLUX.2 Klein or Z-Image Turbo for a prompt of up to 3,000 characters without a photo. With a photo attached, these models are not offered.

### Look at and change an image

Click an image to open the viewer.

| Action | What it does |
| --- | --- |
| Upscale | 2× or 4× larger, without new content |
| Change … | an instruction such as "Change the sign so it reads …". With **Only in one area** you paint the spot; the rest stays as it was |
| Change … › **Generate borders** | the picture shrinks to 75 % and the model fills the space around it |
| Image editor | layers, masks, text and more, see [below](#image-editor) |
| Discuss, Get a review | sends the image to a chat; needs a model that understands images |
| Download | PNG with prompt and seed, or without any metadata |

Change works well for lettering and single objects, poorly for light and time of day. Which changes a PC can make depends on the image model.

### Gallery

Search finds prompts, sheet numbers such as B-0012, characters and the descriptions Studio wrote. With the helper model, Studio describes images while idle (Settings › Knowledge › **Describe images**). On a PC the helper is the chat model Qwen3.5 4B (GGUF); it is not yet tested on real PC hardware.

⌘-click selects several images, ⇧-click a range. A deleted image goes to Studio's Trash with **Undo**. The Trash is emptied only if you set a deadline in the settings.

### Queue

Jobs run one after another. Drag them to change the order, or **Pause** the queue: the running job finishes. The moon symbol means **Render later**: on power, when nothing else waits, with a pause to cool down. While an image renders, the chat model is not loaded; your message waits and starts afterwards.

## Storyboards

In image mode choose **New storyboard**. Tell the story (up to 6,000 characters), choose 2 to 12 shots, a format and a style, then **Plan the shot list**. Change titles, descriptions, prompts and order. **Render all** makes an image of every shot and shows them as a contact sheet. **Re-roll** renders one shot again with a new seed.

## Projects

A project keeps chats, images and an image style together. Choose or create one at the top of the sidebar. What you write under **What the chat model should know** goes into every chat of the project; the style goes into every image prompt. Existing chats and images can be moved with their menus. If you delete a project, its chats and images stay.

## Night shift

Let Studio try out ideas overnight: choose **Plan a night shift** in image mode. Enter up to 8 prompts with 12 images each, at most 48 in all, and how many of the best you want to see first (up to 3). The images run on power, after your own jobs. If your chat model understands images, it then rates each one from 1 to 10 and picks the best. The points are the model's opinion, not a measurement.

Keep the computer on power. A MacBook with a closed lid goes to sleep.

## Workspace

**Workspace** in the sidebar opens seven areas. Switch them with Alt+1 to Alt+7 (⌥ on a Mac). F1 opens a short guide.

| Area | For |
| --- | --- |
| Overview | work on a text in steps; short entries lead to the other areas |
| Workflows | the same steps, and also graphs, schedules, several files at once, the agent |
| Audio and music | speech, transcription, music, singing |
| Image and video | compare settings, render with other models, change pictures and clips, image editor |
| Timeline | cut a film |
| Texts and code | compare texts, edit files with proposals from the model |
| Learn | a quiz, flash cards or a spoken summary from your own documents |

The text field keeps its text when you change the area, but its name says what the area does with it: **Text or code** in Overview and Workflows, **Text to read aloud, or a description of the music** in Audio and music, **Describe the image or clip** in Image and video. You can type or dictate there, or drop one or several files; Studio names each file it cannot take. The buttons above the field insert text files and turn recordings, pictures or PDFs into text; you see only those that fit the area.

Fields with a dashed frame take a file: use the button or drop the file on the field. The name of the chosen file stands beside the button, and **Remove** lets go of it.

Under **Layouts and keyboard** you save the area and column widths under a name. Some panels can be detached or opened in a window of their own.

Texts, compositions, workflows, prompts and layouts are saved with your Studio data. This includes text you have not sent or saved yet: the message in each chat, the text fields of the workspace, the song form, the story of a new storyboard and the prompts of a new night shift. Files attached to an unsent message, the reason why an answer failed and the layers of the image editor are kept too. **Pictures, sound and clips you make here are not, until you save them**, add them to the gallery or save a project; the same goes for layers on such a result. A finished video that did not reach the window is listed under **Image and video** the next time. A new result replaces the layers on the last one, and Studio asks first. The image editor of a result cannot be opened while something runs, and it closes when you move its tool to another window; the layers stay. The Mac app asks before it quits with unsaved work, an open form or an edit you have not saved.

After a run, the bar at the top says **Done.** and **Go to the result** leads to it. In a tool with a window of its own, Esc puts it back.

If one tool of the workspace breaks, it says so and offers **Start again**. The other tools go on.

### Texts and code

- **Compare two texts** shows added, removed and changed lines. It needs no model and takes up to 2 MB per text, also from a Word (.docx) or Excel (.xlsx) file. The model can explain the differences if you ask.
- **Code** opens up to 12 files with up to 60,000 characters each. Describe a change; the model proposes a new version of a file, and you accept or reject it. **Undo the last accepted proposal** works until you type in the file yourself. Only **Save file** writes to the disk. Files have to be UTF-8 text; line ends stay as they were. Studio does not run code.
- **Text from image or PDF** is a button in Overview and Workflows. It reads pictures and unlocked PDFs of up to 25 pages and 20 MB. On Windows and Linux it needs the model **PP-OCRv6** from Models and works on the processor, so many scanned pages take a while. That model writes German umlauts, but no low opening quotation mark („), and it can mix up the lines of pages with several columns.

### Learn

Choose documents (PDF, Word, Excel, text) or paste a text of up to 97,000 characters, then choose what the chat model makes of it:

- **Quiz:** up to ten questions with four answers each. After each answer you see the right one and the reason from the text. At the end you can practice the wrong ones again.
- **Flash cards:** up to twenty. A card you did not know comes back later in the same round.
- **Summary to listen to:** about 300 to 500 words. Listen with a voice of your system, or open the text in **Audio and music** to save it as an audio file.

The chat model writes all of it and can be wrong, so compare with your material. Studio keeps up to 40 of these with your data; the documents are not kept.

## Workflows, schedules and the agent

### Steps

Write one instruction per line, up to 12. Each step works with the result of the step before. **Run steps** starts them. If a result hits the length limit, **Continue the answer** goes on.

- `[if:word]` at the start of a line runs it only if the current text contains the word, `[unless:word]` only if it does not.
- **Model for steps and agent** chooses the model: the active one, automatic, fast or by quality. "Fast" uses your last measurements if at least two models have some, otherwise the smaller model. Your chat model stays the chosen one.
- **Compare** runs the same steps with several models and shows the results side by side.
- **Expert view** adds the answer style and **Search shared knowledge folders**.
- **Process files individually** runs one instruction on up to ten text files (500 KB together). The originals stay as they are.

### Visual workflow

A graph has up to 16 steps. A step can be a model instruction, a team review, a template, or a fixed operation: remove duplicate lines, sort lines, merge. Enter the numbers of the earlier steps it should read, or connect them on the map. A step without a connection reads the input. Templates know `{{input}}`, `{{source}}`, `{{iteration}}` and `{{1}}` for the result of step 1.

- **Team review** lets the model plan, write, check and revise. Each role can use another chat model.
- **Save as a tool** keeps a graph for later. You can also save it as JSON and import it again.
- A step can end in a proposal for narration, a video or an image. You confirm each one.

### Schedules

Under **Automations** a workflow runs every 15 minutes, every hour, day or week.

- Studio has to be open, idle and on power. If a run has to wait, the reason is shown.
- A schedule always uses the text and steps you approved, up to 50,000 characters. Later changes do not affect it.
- If a run fails because Studio was busy or was closed, it tries again after 1, 5 and 15 minutes.
- A schedule that waits because of the battery starts soon after you connect the power adapter.
- Up to 20 schedules, the last five results each, up to 40,000 characters per result. The last complete result stays, even if only failed or empty runs followed.
- A schedule can only work with text. It cannot order pictures, use a team review or save files.

### Agent

Give the **Local agent** a goal, for example "Find every line about delivery and summarize them". In up to five rounds it can count, search, calculate, check JSON, read a JSON field, remove duplicate lines and write, and search your shared folders if you allow it. It plans with the first 10,000 characters of the input; searching and writing use all of it. It has no access to other files or the terminal. Exports, images, narration and video are only proposals until you approve them.

## Image editor

Open it from the viewer, in **Workspace › Image and video** or from a result. You can use up to 12 layers; the first one sets the size.

- Move, scale, rotate and mirror layers; opacity, blend mode, brightness, contrast, saturation, warmth and tone curve.
- Brush, eraser, clone stamp, text, crop, soft masks as a rectangle or ellipse.
- Remove the background, or keep or erase a single object. On Windows and Linux this needs the model **BiRefNet lite** from Models. It finds one main subject; the numbers 1 to 8 then stand for its separate parts, the largest first. Objects that touch stay together.
- **Change layer with AI** sends the layer to an installed editing model such as FLUX.2 Klein. The result is a new layer.
- **Save PNG** makes one flat picture. **Save layers** keeps everything editable in a `.cloudfree` file.

A layer can have up to 18 megapixels, all layers together 64. A larger picture is reduced, and Studio says so.

## Video and guided pictures

Everything in this section needs an installed model and, except for [Match lips to speech](#match-lips-to-speech), a Mac with Apple silicon or an x64 PC with Windows or Linux. A Mac with an Intel processor (macOS 26), Windows 11 on arm64 and Linux on arm64 can do it too, but a clip takes hours there. On a PC this part is not yet tested with the real models or on a real PC; a graphics card is strongly recommended. Open **Workspace › Image and video**. The text under **Describe the image or clip** is the prompt.

**Clips take long.** Most models compute each picture of a clip on its own; a clip of ten seconds has several hundred. Always use **Test first frame** first, and keep the computer on power. On a low battery the job pauses and says so.

### Compare settings and render with other models

Open **Image comparison, video and image styles**.

- **Queue images** uses the normal queue. The expert view adds steps, guidance, detail and noise reduction, and up to four seeds.
- **Look for installed image and video models** lists what you have. Choose one, confirm its license and render. Two image models can be compared with the same prompt and seed.
- FLUX.2 Klein takes a source picture (up to 8 MB) and up to three references.
- **Image styles** (LoRA files) work with Qwen Image 2.1 on a Mac and with the image model in use on Windows and Linux. Up to four can be combined.

### Make a video

Choose **Wan 2.1** (text only) or **Wan 2.2** (text and an optional first picture). Clips have 17, 33 or 49 pictures in one of five sizes up to 832 × 512, so they last a few seconds at most. Prefer 832 × 512; smaller sizes can show blocks. In very short clips the small Wan 2.1 can add flecks in the last pictures: try another seed or cut the end. **Continue from this frame** uses a picture of the result as the start of the next clip.

### Change a picture or clip

Open **Rework an image or video**, choose a model and a file. Pictures can be PNG, JPEG or WebP, clips MP4, MOV or WebM with up to 250 MB, 10 minutes and 60 pictures a second.

| Model | What it does |
| --- | --- |
| ControlNet Canny, Tile, Depth, Instruct Pix2Pix | redraws with the outlines, texture or depth of the original, or follows an instruction. They can be combined |
| ControlNet Lineart, OpenPose | follows lines or a body pose. You can use a prepared guide picture. OpenPose needs a visible person |
| FLUX.2 Klein 4B (MLX) | follows an editing instruction and keeps the model loaded for the whole clip. Base is slower: 50 steps instead of 4 |
| SeedVR2 | restores detail |
| Real-ESRGAN | enlarges 2× or 4×, up to 4096 pixels |
| Wan 2.2 | animates short parts from a picture of the clip; movement can differ from the original. It changes colors, light and details gently, it does not build a new scene. 832 pixels is the normal size, 512 is faster but rough |
| MiniMax H3 | uses the movement or the voice of the clip. Needs 64 GB of **free** memory and a download of 58 GB. It has not been tested on real hardware |
| Wav2Lip | changes the lips to match speech, see below |

- **Redraw strength:** lower values stay closer to the original.
- **Follow movement** reduces flicker. Lower it if fast movement leaves trails.
- For a calm clip with ControlNet, start with a redraw strength of 40% and Follow movement at 90%. With higher strengths, patterns and small details change from frame to frame.
- **Long edge** sets the size. Studio warns if the result has fewer pixels than your file.
- **Save intermediate frames** lets you go on after a stop with the same file and settings. This can take many gigabytes; **Clear intermediate frames** removes them.
- The first sound track is kept. HDR clips are converted to normal colors, and Studio says so.
- On a low battery or a full disk a clip pauses and goes on by itself.

**On Windows and Linux** some things are different:

- Available are ControlNet Canny, Depth and OpenPose, FLUX.2 klein, Qwen Image 2.1 and Real-ESRGAN. Tile, Lineart, Instruct Pix2Pix, SeedVR2, MiniMax H3 and reworking a clip with Wan need a Mac.
- One ControlNet works at a time, from the first to the last step.
- Depth also needs **Depth Anything V2 Small** and OpenPose needs **DWPose** from the Models page, unless you use a finished guide picture.
- The model loads again for every frame. A clip can have at most 240 frames, or 600 for enlarging. Studio shows an estimate before the first frame is done.

Restored or generated detail is invented. It does not show what was really there.

### Match lips to speech

Use this only for people who agreed; you confirm it for each face. The license allows research, not commercial use. On Windows and Linux, also install **YuNet** under Models: it finds the faces.

1. Choose **Wav2Lip** and a clip with a face from the front.
2. Pause where the face is visible, click **Find faces at this moment** and choose the face. You can add more moments, for example after a cut.
3. Keep the original voice or choose a recording. A long one is cut, a short one is filled with silence.
4. **Check where the faces are found** shows it without changing anything. Then transform the video.

Studio stops following a face at a cut, when two similar people cross, when another person takes the place of the chosen one, or when the face is gone for more than a second. These parts and those without speech stay unchanged, and a list names them. Two people with the same hair and nearly the same skin can still be mixed up: look at the result before you use it.

### Your own video models and styles

**Image style (LoRA):** use **Import an image style (LoRA file)** under **Image comparison, video and image styles**. The file can have up to 1 GB. Enter its license and the SHA-256 its publisher states.

- **Mac:** a Draw Things file (`.ckpt`) for Qwen Image 2.1.
- **Windows and Linux:** a `.safetensors` file made for the same model family as the image model in use, for example Z-Image Turbo. Studio reads the family from the file and refuses a style that does not match.

**By hand (Mac):** put the file into the Draw Things model folder (`models/drawthings`, in older installs `modelle/drawthings`) and list it there in `studio-creative.json` (Enterprise ignores this list):

```json
[
  {
    "name": "My-style",
    "kind": "lora",
    "file": "my_style.ckpt",
    "sha256": "<64 hexadecimal characters>",
    "license": "<license>"
  }
]
```

`kind` is `lora` or `video`. A video entry works with Wan 2.2 TI2V 5B. The list can have 40 entries; a wrong one is left out, the others stay. Studio compares the file with the checksum, but cannot know whether the source is trustworthy.

## Timeline

Add clips and sound, or send results here with **Add to timeline**. Limits: 12 clips with 250 MB each, a film of up to 10 minutes.

- Set start, end, position, volume, fades and balance; split a clip at the playhead.
- Overlap two clips for a crossfade or wipe. Keyframes change position, size and opacity over time.
- **Play preview** plays the whole film. ⌘Z takes back the last change.
- A result you send here counts as saved once the timeline has taken it. If you remove its clip again, save the result first.
- **Generate captions** needs Whisper Tiny from the Models page. Long sound is divided at quiet places, not in the middle of a word. You can edit them, open and save SRT or WebVTT files, and show them in the film.
- **Export video** records the film in real time: a film of five minutes takes five minutes, and the window has to stay visible. The format is MP4 or WebM, depending on the browser. If the recording is shorter than the film, Studio says so instead of offering it.
- **Save project with source media** writes a `.cfcut` file. It contains the complete original files, also the parts you cut away and their captions. Share the exported video, not the project.

## Audio and music

Install the models you need under **Models › Extras**.

- **Speech:** Piper voices read up to 4,000 characters and save a WAV file. There are voices for German, English, French, Italian, Spanish, Dutch and Portuguese. A system voice can only read aloud.
- **Transcribe audio file:** up to 100 MB and 30 minutes. With the model for speaker changes, turns are marked Voice 1, Voice 2 and so on. Check them: short replies and people talking at the same time cause errors.
- **Dictation:** if a recording could not be turned into text, it is kept: **Try again** or **Discard**.
- **Hands-free mode:** speak, wait for the answer, speak again. It ends after 15 seconds of silence, ten answers, or if nothing was understood three times. It also ends when the window is hidden, and says so.
- **Separate vocals and accompaniment:** 1 second to 5 minutes, up to 100 MB. Expect small artifacts.

### Compose

Enter notes as MIDI numbers, for example `[60,64,67,0]`; 0 is a rest. **Create melody from input text** lets the chat model suggest some. Choose an instrument, tempo and rhythm. **Create preview and MIDI file** makes a WAV and a MIDI file. **Pitch and timing per note** sets the length of each note: 96 ticks are a quarter note. You can also insert and delete notes there and undo it. Studio saves your composition by itself; **Save composition** writes a `.cfscore` file, without the recordings.

**Vocals** sings your notes:

- With a **Piper voice** in the language of that voice. It is a speaking voice whose pitch is changed.
- With **Hinase Toki** in Japanese. Write simple syllables such as *sa ku ra*. The license does not allow commercial use.

Write one syllable per note, with spaces between them. `-` holds the vowel of the note before; it cannot follow a rest. A single syllable is repeated.

### Songs

Whole songs from a description (ACE-Step) are not offered. Tests with the real files on 22 December 2026 gave only silence or a hum: the model also needs a second language model that Studio does not have yet. You can still write a melody and have it sung (see above), and separate vocals from accompaniment.

## Models

**Models** in the sidebar lists what you can add, in five groups: chat models, image models, video, extras and engines. The top of the page shows your computer, the free space and the active chat model.

Each group starts with what is installed, downloading or recommended for your computer. The rest is behind one line below it, for example **12 more image models**; click it to see them. The search and the filters look through everything and show all matches at once.

**What the labels say**

- **Fit:** Fits, Tight fit (close other large apps), Partly on the graphics card (the rest runs on the processor, slower), Processor only (slow; also for built-in graphics), Too large, Not for this computer.
- **Compatibility:** *Tested here* means the model produced a result on this computer. *Compatible* means format and memory match. *Experimental* means it has not run here yet. *Limited* names something to solve, such as space. *Incompatible* cannot run here. None of them says how good the answers are.

**Actions**

- **Download** also gets the engine a model needs. A license with conditions has to be accepted first. **Pause** and go on later; after a restart a download waits until you resume it. **Cancel** removes only half-loaded files.
- **Use for chat** changes the chat model.
- **Check files** compares every file of a model with the catalog. Engines are not part of it.
- **Import existing files** copies files you already have. They must be exactly the right version.
- **Move to Trash** uses the Trash of your computer. Files of a Hugging Face model whose entry was lost are listed by themselves and can go to the Trash too.

After a download, Studio tests a chat, knowledge or audio model for a short moment when it is idle. Images and videos are never rendered as a test.

### Search Hugging Face

1. Click **Search Hugging Face**. Choose a format or leave **Auto-detect**, then enter a name or paste the link of a public model. This sends your search text to huggingface.co.
2. Choose a variant and **Add to catalog**. Nothing is downloaded yet.
3. Read the license and download.

Studio offers only packages with a license, checksums and a format it knows. The publisher chose the license; Studio does not check it. It also cannot say how good a model is. **Compare on Hugging Face** shows whether there is a newer version; it is added as a separate entry. **Remove from list** takes an entry away again.

For images in the chat, a GGUF model needs its vision file (`mmproj`): choose a package that includes it.

### Models on another drive

Set `STUDIO_MODELS_DIR` to an existing folder before you start Studio ([environment variables](INSTALL.md#environment-variables)). Studio does not move files. If the drive is missing, it says so and goes on once it is connected.

## Settings

⌘, opens them. The page has a search field.

| Section | What you set |
| --- | --- |
| Language | English or German, at once. Your own texts are never translated |
| Appearance | light, dark or like the system; "Reduce transparency" makes bars and menus solid instead of glass |
| Chat model | when it leaves memory; on battery after 3 minutes at the latest, and after 30 seconds without use when memory is critically low. If you only typed and sent nothing, it leaves after 3 minutes |
| Image, Render later, Trash | default format, start of the night, pause to cool down, deadline for the Trash |
| Chat | images from the chat, base instruction, personas |
| Notifications | when an image is done and Studio is not in front; they contain only the sheet number |
| Knowledge | shared folders, image descriptions |
| Backup | see [below](#backup) |
| Security & privacy | the [security mode](MODES.md) of the Mac app |
| Local API | lets programs on this computer use the chat model. Off by default, see [LOCAL-API.md](LOCAL-API.md) |
| About & updates | version and **Check for updates** |

Studio never looks for updates by itself. How to update each kind of installation is in [INSTALL.md](INSTALL.md#updating).

## Backup

Settings › **Backup**. You can keep working meanwhile.

- **Back up …** copies your content into a new folder, best on another drive, and compares the copy.
- **Automatic backup** makes the same backup by itself, every day or every week, when Studio is idle. It is off until you choose a folder. Studio has to be open. If the drive is not connected, the backup follows later. Files that did not change take no extra space, except on exFAT drives. Older automatic backups are deleted for good after a new one succeeded; you choose how many stay. Backups you made yourself are never deleted, and neither is an automatic one that you renamed.
- **Check …** reads a backup again and finds missing or changed files.
- **Restore …** checks the backup first and puts it in place at the next start. Your present content moves to a folder named `before-restore-<time>`; **Go back to this** brings it back. The Trash and the lists of your community models and own style files stay. Schedules are paused afterwards, and so is the queue if the backup has unfinished jobs or a night shift that was still running.

**In the backup:** chats, documents, images, videos, sound, projects, storyboards, workflows, prompts, settings, and the list of your knowledge folders.

**Not in it:** models and style files, the Trash with the pictures and documents of deleted chats, temporary chats with theirs, the files in your knowledge folders, the token of the local API, logs and measurements, files Studio set aside as damaged, and saved frames of unfinished clips. Studio builds the knowledge index and the previews again.

A backup is **not encrypted**. In the Enterprise mode this backup is off; [MODES.md](MODES.md#backup-and-restore) describes the encrypted one.

From the terminal, with Studio stopped, in the folder `server/`:

```sh
uv run python -m studio_server.backup create /Volumes/Backup/studio-copy
uv run python -m studio_server.backup verify /Volumes/Backup/studio-copy
uv run python -m studio_server.backup restore /Volumes/Backup/studio-copy /Volumes/Backup/restored-studio
```

`restore` writes only into a new folder. Start Studio with `STUDIO_HOME` set to it.

## Security and network

Models run on this computer; prompts, files and results are not sent anywhere. In the Standard mode Studio uses the network only when you search for a model, download one, or check for and install an update. [SECURITY.md](../SECURITY.md#network) lists every address.

The packaged apps also have the modes **Offline** and **Enterprise**; [MODES.md](MODES.md) explains them.

The **Image engine** line in the sidebar opens a window with the security state: whether only this computer can reach Studio, whether a connection to the outside was seen during the last answer or render, and whether engine and models match their checksums. The network check takes samples every few seconds. It is not a firewall.

If you replaced a model file on purpose, **Accept the current state …** there clears the finding.

## Operations

**Operations** under **Status** at the bottom of the sidebar shows power, memory, disk space, measurements and recent errors.

- **Battery:** below 20 % no new image job starts. It goes on when plugged in or from 25 %.
- **Disk space:** below 2 GB free, nothing is rendered. **Other** in the list is everything Studio does not name by itself. If the disk is full, Studio still starts and says what it could not save; free some space, then try again.
- **Memory:** a render waits up to 10 minutes until 10 to 11 GB are free. The model display at the top right shows what uses memory; **Unload now** frees the chat model.
- **Export:** a ZIP with chats and images to read elsewhere. To move or save Studio, use a [backup](#backup).
- **Log file:** `data/logs/studio.log`. It contains no prompts and no chat texts.
- **Damaged files:** if a file cannot be read, Studio keeps a copy in `data/broken/` and says so.

### Where your data is

Everything is in one folder: `~/Projekte/studio` on a Mac; for Windows and Linux see [INSTALL.md](INSTALL.md#4-choose-a-storage-location-optional).

| Folder | Older installs | Contents |
| --- | --- | --- |
| `data/` | `daten/` | chats, settings, notes, logs |
| `media/` | `medien/` | images and Studio's Trash |
| `models/` | `modelle/` | models |
| `engine/` | `engine/` | the programs that run the models |

[SPEC.md](../SPEC.md#layout) has the full list.

## Troubleshooting: image engine

If Studio shows "not ready", jobs wait and the chat keeps working. Studio looks again every few seconds.

- **Engine missing or not executable:** install it on the Models page.
- **A model file is missing or incomplete:** click **Check files** on the Models page, then download the model again.
- **A file is not readable:** check its permissions. The model folder must not lie inside the folder of the Draw Things app (`~/Library/Containers`); the engine cannot read it there.
- **Only gray noise, or one single color:** the engine could not read the weights. Studio discards such an image. Check the permissions and try another seed.
- **A job waits for memory:** close other large apps, or choose **Render later**.
- **It gets slower during long jobs:** a computer without a fan slows down when it is hot. Studio includes that in the remaining time.

If a page shows **This page stopped because of an error**, choose **Reload**. If it happens again, choose **Open settings**: from there you can open another chat or make a backup. **Details for a bug report** shows the message of the error.

Problems with installation and start are in [INSTALL.md](INSTALL.md#troubleshooting).

## For developers

Tests, code style and the pre-commit check are in [CONTRIBUTING.md](../CONTRIBUTING.md).

### Check a new version of the Draw Things engine

1. Put the program at `STUDIO_HOME/engine/<version>/draw-things-cli`. Unload the chat model and let no image job run.
2. `scripts/verify-engine.sh <version>` renders an image with seed 42 and compares it with the reference image.
3. `scripts/verify-engine.sh <version> --release` switches to the new version if the image matches. Then restart Studio. Going back works the same way with the old version.

While the check runs, Studio starts no image job. The built-in version and its checksum are in `server/src/studio_server/engine.py` (`ENGINE_VERSION`, `ENGINE_SHA256`).
