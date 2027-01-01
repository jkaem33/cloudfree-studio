# Changelog

Format based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions follow [SemVer](https://semver.org/).

## [Unreleased]

### Added
- **Change an earlier question without losing anything:** the old question stays with everything after it, one arrow away. Earlier answers stand in the place of the answer, as "1 of 2".
- **"Edit as a document"** shows an answer as it will look, and you write in it like in a word processor, with buttons for headings, bold, italic, lists and tables, and with undo. "Plain text" shows the same text with its signs.
- **Long documents are used as a whole.** For every question Studio picks the parts that fit, says which pages they were, and shares the room between several long documents.
- **More files can be read:** LibreOffice files, old Word files (.doc) and RTF in the chat and in folders, tables (CSV) and scanned PDFs in folders. For other formats Studio says what to save the file as.
- **Folders on a second disk, an external disk or a stick** can be shared with Knowledge, schedules and the agent for a folder. System folders, other people's folders, whole drives and network drives stay closed. If a drive is unplugged, Studio keeps what it has read, names the missing drive and goes on by itself when it is back.
- **The file behind a source** from your folders opens beside the chat, at the page or the lines of the passage.
- **The agent for a folder** reads and searches Word, Excel, PowerPoint and PDF files. Before the start it says how many files it can change, only read or not read, and at the end how many it opened. "Change several files" takes Word and PDF files too and saves all results at once.
- **Notes that contradict each other:** Studio shows the older ones and asks whether to replace them or keep all. A replaced note can be brought back. The model learns the day of each note, and the newer one counts.
- **Schedules can be changed** in all their details, and they can read one file or a whole folder anew at every run, for example for an overview of your open points every Monday. Every run knows the date, and the result says which files were read.
- **Results in the workspace lead on:** Copy, Save (as a Word document or as plain text) and "Go on in the chat" stand under every text. The last results of the workflow tools and of the comparison are still there after a reload.
- **Learn** remembers your last score and what was hard, and offers to practice only that. You can change or take out a wrong question or card, and save a set as a sheet to print.
- **Image editor:** cropping with a frame you drag with the mouse, a finger or the arrow keys, with ready-made shapes. "Earlier pictures" keeps the one before with all its layers, also the work of another window. A picture that is larger than the canvas can get the room it needs.
- **The right model for a change:** if your image model cannot make a change but another installed one can, Studio uses that one and says so. If none is installed, it offers the matching model right there.
- **Gallery:** several pictures can be saved together as a ZIP, the stars you give stand on the pictures and filter them, and the trash can be emptied. Studio asks first and says how many pictures and how much space it is; the files go to the Trash or Recycle Bin of your computer. "Cancel all" empties the queue after one question, and every cancel can be undone.
- **A storyboard as a book:** print it or save it as a PDF, with a cover and one page for each scene.
- **Videos** can be searched, selected together, renamed and cut together. A clip and the one it goes on from become one video with "Join into one video". The timeline takes your own videos, both ends of a clip can be dragged, and music or speech made in the workspace goes into a film from pictures.
- **A skill for one question** is chosen from the "+" menu or with "Use now". **Saved texts** can have a name, can be searched and changed.
- **Continue** also goes on with an answer you stopped or that broke off. A question in a new chat waits in line while another chat is answered.
- **Word and PowerPoint files** contain the pictures of the chat, and the file of a single answer lists its sources. **The archive** also takes your videos and the files you sent in chats, and says what is not included.
- **A package with many entries** is settled with one click. Afterwards Studio lists by name what is new, replaced, switched off and left out.
- **If your version is two months old** and you have not looked for a new one, Studio reminds you. It does not go online by itself for this.
- **The Windows and Linux app** says where a file was saved and opens the folder with one click. **On a Mac**, a document or picture opened with Studio or dropped on its icon in the Dock is attached to a new chat; Studio has to be open for this.
- **More MLX chat models can be added** from the model search, for example Nemotron Cascade: some models name Python files of their maker in their settings, although Studio has everything they need. Studio takes these models now and never runs such files.

### Changed
- **A new Studio starts in the language of your computer**, says so, and changes it with one click. Existing installations keep their language.
- **"Search and commands"** (⌘K, Ctrl+K) finds every page, tool, setting and every function of the open chat by its name and by everyday words such as "backup", "print" or "dark". The search in the settings puts the best match first.
- **While you wait, the chat says what happens:** which chat or picture comes first, that the model loads, or how much of your message it has read. Answers that failed offer "Try again" and "Try another model", and look the same after a reload.
- **What a persona sets**, such as thinking or "Precise", counts only in the chat with that persona.
- **"Copy answer"** pastes formatted into Word and mail and as clean text elsewhere. The text with its signs of formatting is in the menu of the answer.
- **Questions with buttons** no longer come under every answer. If you pass over one, the next answers bring none unless you ask for them.
- **Plain words:** each thing has one name on every page, amounts are in percent, pages and words instead of tokens, sources are plain numbers, and about 70 error messages say what happened and what to do next. Windows and Linux no longer read of the Mac, the MacBook or the Finder.
- **On a computer without a graphics card** the Models page marks the best choice instead of warning at every model.
- **Pictures of every size can be changed**, also cropped, enlarged and edited ones; with a marked area only that part is made anew. "Keep the outline" asks what should stay: pose, lines or depth. Your own photo brings its shape along.
- **On Windows, Linux and Macs with an Intel processor**, a picture that goes by the photo of a character is made by an installed model that can use the photo. If there is none, Studio says so and offers one. Until now the photo was left out without a word.
- **Failed pictures** say which ones they are and why. Several that failed for the same reason share one card and one notice.
- **Storyboards:** the sidebar can show all of them, not only the newest, and a scene whose text was changed after its picture was made is marked.
- **A film from the timeline is written in the background** as an MP4. You can hide or close the window. In the Enterprise mode with the highest profile, where no media work is allowed, such a film can no longer be made.
- **The video page says how long a clip takes**, roughly even before the first one. From one hour on it warns and names what is faster.
- **Answers are read aloud with the voice you installed.** Without a voice or a speech model, the buttons stay and lead to one.
- **Workflows with branches** are saved under a name, the map shows what each step does, and a condition is a sentence instead of a code. A template can take the result of any earlier step.
- **A tool in its own window** stays open when you close the workspace. New files in a watched folder run directly one after the other.
- **In a browser**, the workspace and every section of the settings have their own address, so Back, a reload and a bookmark work.
- **A folder you just shared** is read right away. Studio shows how far it is, and "Read now" also works on battery.
- **If a file is damaged**, Studio keeps a copy, goes on with what can still be read and says in plain words what is missing. This now also covers settings, the image queue, storyboards, pictures and videos.
- **The one-line installers** check first whether Node.js is there and change nothing if it is missing. In a ready-made app, the update page names the right file for your computer and explains the steps.
- **"Simpler" keeps conditions:** words like "if", "provided that" or "unless" must not become a duty for everyone, and no sentence of their own either ("This is only if …"). The chat model now puts such places together again, compares what both versions say rule by rule, and corrects single sentences. Until now, in an English text, one mistake was often enough to throw the whole suggestion away. Above the suggestion Studio says when a condition may be gone or belong to the wrong sentence, when a limit such as "in writing" is gone, and when "may" may have become "must". In a test with 32 tricky texts, 3 suggestions changed the meaning clearly, before it was 8. A suggestion now takes about 13 seconds instead of 4.
- **Clips in parts keep what is finished.** If you stop a clip of 4 seconds or more, **Try again** goes on after the last finished part. After a restart or a crash it goes on by itself. Until now everything began again. If a part fails, the finished ones still become a shorter clip, and **Make the missing parts** now makes the rest.
- **Continue this video** puts the words and the format of that video into the field, and chooses a model that takes a picture. **Change and make again** also brings the start number back.

### Fixed
- **The ready-made app for Windows did not start Studio:** its window opened, but the program behind it ended at once. The installed apps for Windows and Linux are now opened once with their real server before every release.
- **The chat no longer jumps to the end** while you read, when the suggested questions arrive. A long text of your own is folded so that the answer is in view.
- **A chat model that hangs** no longer blocks Studio: it is ended and started again, the answer comes by itself where possible, and Stop always works. On a Mac, where the model cannot be ended, the chat says what helps.
- **When the disk is full**, a finished answer stays in the chat and is saved by itself once there is space again.
- **With a photo in the chat**, the model can still make pictures, suggest notes and use skills and connections.
- **Thinking about a photo on a Mac** ended with an error ("'int' object is not iterable") instead of an answer. The next question about the same photo is answered at once, because the photo is no longer read again.
- **The next answer begins sooner** in long chats: on Windows and Linux the model read the whole chat again when a minute had passed, on a Mac this happened in chats with a photo.
- **Typing in a very long chat** is as quick as in a new one, and such a chat shows its end at once.
- **If Studio itself stops during an answer**, the chat says so within a second and says what is saved.
- **Without an image model**, a picture you ask for in the chat no longer waits for ever, a paused queue can be resumed there, and "Try again" brings the new picture into the same card.
- **Word, Excel and PowerPoint files:** formulas are real formulas in Word, amounts and percentages in Excel are numbers you can add up, wide tables lose no columns, and footnotes stand at the end.
- **A chat saved as Markdown** can be brought back in, also from files saved with earlier versions.
- **Comparing two PDFs** marks only the words that really changed.
- **Printed pages:** checklists show their ticks, a long answer no longer leaves the first page almost empty, and wide tables fit.
- **Searching the chats** with several words shows the message that has all of them first and opens it there. A second chat beside the first shows its pictures.
- **Answers keep what they say:** the stars in words such as "Bürger*innen", the numbers of dates and the dollar signs in code stay, also in copies and exports.
- **A started change of a picture** keeps its text and painted area until you send it, and every stroke can be taken back. "More like this" keeps your photo, the project and the shape.
- **The timeline:** shortening or removing a clip leaves no black gap, a long song no longer adds minutes of black picture, and the film keeps the size of its videos.
- **Sorting, removing duplicates and templates** in the workspace keep every line and sign of your own text. Until now "14. May" below "3. May" became the 4th. "Use as input" can be undone.
- **The model you choose under "More settings"** is now used in workflows with branches, in schedules and in "Change several files".
- **Text files of older Windows programs** keep their umlauts in every tool.
- **Notes:** a correction such as "I no longer work there" is suggested instead of being dropped because a similar note exists.
- **A new project** is open as soon as you have made it, and the question before deleting shows the right number of chats and pictures.
- **An update that stopped halfway** no longer counts as finished: the next start completes it or goes back to the version before. On Windows, an installation from source can be updated while Studio is open.
- **The question before closing** names every video, tool, download and answer that is still running, and says that waiting pictures go on at the next start.
- **On a Mac**, the title bar, the start screen and the recovery screen are dark when Studio is.
- **Smaller ones:** menus open whole at every width, a file copied in its folder can be pasted into the message field, Stop works while Studio is still looking through your folders, Delete and Backspace move selected pictures to the trash again, notices fit on a phone, and the focus stays in place when a button disappears.
- **Clips on slower Macs** were stopped after 30 minutes for each part, so longer or larger ones could never be finished. The limit is now 6 hours for each part.
- **Going on from a 4K video** or a very detailed picture failed each time, without a reason.
- **The time left of a clip** is right more often: the first part takes longer on a Mac than the others, waiting does not count, and on Windows and Linux your own clips count instead of a guess. While a clip waits between two parts, the page says why. Near the end the time no longer counts up.
- **Longer clips on a Mac** jumped where two parts meet, because the model draws the picture it begins with anew. The new details now come bit by bit, and a clip from your picture begins with exactly that picture. Fine stripes that got stronger from part to part are taken out.
- **Closing the app on Windows or Linux** while a video is being made now asks first, as on a Mac.
- **A full disk** no longer ends the list of videos or keeps Studio from quitting. The computer stays awake while a film from pictures is made.
- **Dictating and writing down recordings on Windows and Linux**, and with Whisper Tiny on a Mac, left out the end of short or fast sentences without a word about it. Whisper Tiny also skipped whole sentences when somebody spoke fast; Studio notices that now and reads the place again.
- **Who is speaking:** when two people spoke at once, the words were written twice, and one person's talk fell into many short lines. The first word after a change of speakers stood with the person before. A quiet person was left out if the model for speakers was not installed. The first person is always Voice 1 now, and with several recordings each one begins with its file name.
- **A dictation in the workspace** was lost when a tool started or the window was closed. A long dictation in a hidden browser tab could lose words, and so could one that ended while **Improve** was writing into the same field.
- **Reading aloud** with a voice of the computer stopped after two minutes. Lists are read with a pause after each point, paragraphs with a longer one, and a question at the end of a paragraph sounds like one. The last recording no longer plays by itself when you open the workspace again.
- **German Piper voices** read "am 14. Juni" as two sentences, "18:30 Uhr" as "achtzehn Uhr dreißig Uhr", the line of a list as "minus" and "Nr." or "Dr." letter by letter. Dates, times, results, amounts and short forms are now read in full, and each point of a list ends with a pause.
- **Writing the same recording down again**, for example after an error, put its text there a second time.
- **Separated songs** began with a loud click.
- **Captions** for a film of up to ten minutes are complete. Until now only the first 100 were kept.
- **The model search** no longer offers large Whisper models that could not start, and the test after an installation notices a Whisper model that does not work.

### Security
- Updated package in the app for Linux: zbus 5.19.3 (RUSTSEC-2026-0752, a service could stop answering).

## [4.0.1] – 2026-12-31

### Fixed
- **If the model stops in the middle of its thinking**, it now writes its answer all the same. Until now the chat only said that no answer came and offered **Regenerate**.
- **With GGUF models**, thoughts that only mention the sign `</think>` no longer end up in the answer. This already worked with MLX models.
- **"Simpler" keeps the meaning more often:** the chat model now compares its suggestion with your text and corrects it before you see it. In a test with 24 tricky texts, 3 suggestions changed the meaning, before it was 11. It takes a few seconds longer. If the comparison comes to nothing, Studio says so.
- **"Shorter" and "Simpler":** above the suggestion, Studio now also says when a number is gone, or when a "not" is missing or new.
- **Agent for a folder, going back:** files over 20 MB that took each other's names get their own names back. Until now one of them could land in the Trash. If you leave out a file, the ones that depend on it stay where they are, and Studio names them.
- **Films from old camcorders** (two half pictures in one) are no longer mistaken for an old clip of Wan 2.2 and changed when you use them in a video tool.

### Security
- **Agent for a folder on a Mac:** if a folder gives other accounts the right to read its new files, they could open a new file while it was still empty and later read what the agent wrote into it, even if they may not read that file. This is no longer possible.

## [4.0.0] – 2026-12-30

### Added
- **Video, a mode of its own** beside Chat and Image (⌘3). Describe a short scene, or let one of your pictures come alive. The clip is made in the background while you go on working or close the page; longer clips are made in parts. You see the time left, can stop it, try again, continue a finished clip, change it and make it again, cut it or add sound. Favorites, a trash with undo, your own videos in the same list, and a note when a video is ready. Videos are part of the backup. A clip needs a video model; without one, the page offers the one that suits your computer.
- **Film from pictures:** up to 60 pictures with slow camera movement, soft transitions and your song, without any model. Each picture stays from 1.5 seconds on.
- **Start page:** a new chat shows what Studio can do beside chatting, and your last chats.
- **Write the next message while an answer is running.** Several can wait; **Send now** puts one first. **Side questions** do not become part of the chat. A question with buttons appears when the model needs a decision.
- **Long chats go on:** Studio shows what fills a chat and summarizes the older part by itself before it is full. You keep every message and can correct or undo the short version.
- **Find your way in a chat:** search in the open chat (⌘F), a list of your questions, bookmarks, an archive, two chats side by side, three views, a dot and a notification for answers you have not seen. ↑ in the empty field brings back earlier questions. **Undo** after deleting a chat brings it back with what you had not sent.
- **More from an answer:** next questions, "What am I missing?", another model for one answer, quote or ask about a marked passage, own answer styles, a sentence about where you left off.
- **@ brings in a file or an earlier chat.** **Research thoroughly** searches your folders in several rounds and shows its sources. The chat model can suggest a note, and you decide. You see the whole note before you save it. Projects can have their own folders and notes.
- **PowerPoint:** Studio reads and searches presentations and makes them from an answer, with real charts and speaker notes.
- **Skills as files:** import and export `SKILL.md` and .zip, ten templates, a skill from a chat, how often each one is used. Skills from a file are saved switched off unless you tick the box, and Studio remembers what came from a file.
- **Chats from ChatGPT, Claude, JSON and Markdown** can be brought in. You choose which ones. Bringing in a newer export of a chat never loses messages: if the new file lacks some, the earlier state is under "Deleted chats".
- **An agent for a folder** reads the files you allow, makes a plan and proposes changes file by file. You choose whether it may only read, propose or write. You accept exactly the version you saw. It keeps a copy before each change and you can go back. On macOS and Linux, a changed file and one that comes back keep their rights, tags and creation date.
- **Code area:** the model changes only the places it has to, in files of up to 300,000 characters. An HTML page can run in a sealed frame without internet and without access to Studio; endless loops are stopped.
- **Schedules:** chosen weekdays, once, or for each new file in a folder; run now, a notification, the result as a file. A schedule that is due waits at most about 15 minutes behind a long row of pictures or clips. Describe a workflow, and the chat model drafts the steps.
- **Local API:** tools for programs that use it, the form Claude Code speaks, and `./studio "question"` in the terminal. Off by default, as before.
- **Connections (MCP):** programs whose tools the chat model may ask for. Off by default; you see every call before it runs, with everything that goes to the program. Before you confirm a new or changed tool, you see every text of it that the model gets. "Without asking" ends when the program changes the tool, and pauses while text of others is in the chat: a skill, a package, a quote, another program. Read [SECURITY.md](SECURITY.md) first: a connected program has your rights and may use the network.
- **Talk with the chat model:** Studio listens, answers aloud and listens again. A dictation can be 10 minutes long.
- **Help:** a short tour, "Check Studio", an overview of what you made, own keyboard shortcuts, colors that are easier to tell apart, and packages (`.cfspack`) to pass on personas, skills and settings.

### Changed
- **Fewer buttons, plain words.** The chat shows what you need often and puts the rest into short menus. The bar for images has words instead of icons, and every picture has a ⋯ menu. Storyboards and the night shift explain themselves. Settings have a search and six groups. Models are sorted by what you want to do.
- **Workspace:** it starts with an overview of all tools and shows one tool at a time. Rare settings are folded and say what you changed. Every tool is also in the command palette.
- **Welcome screen:** it says when you can write your first message. A small chat model answers while the large one is still loading.
- **Studio's own folder is off limits** for knowledge folders, folders of schedules and the agent. A folder you had shared inside it is left out from the next start; move it to another place and add it again.
- **Editing a marked area of a picture** leaves everything outside it untouched, and the new part takes on the brightness and color of its surroundings, so the edge hardly shows.
- **The buttons for rewriting** ("Shorter", "Simpler", "More formal", "Correct mistakes") tell the chat model exactly what may change and to add no facts. The greeting and the closing of a letter stay. If numbers turn up in a suggestion that are not in your text, Studio names them.
- **Your own answer styles** have more weight, and the status names the model that is really answering.
- Word, Excel and PowerPoint files from Studio use Arial, so that they look right without Microsoft Office too.
- The image editor takes pictures of up to 200 megapixels.
- If you start Studio with `sudo` or in another account than your browser, start it in your own account from now on (see Security).

### Fixed
- Notices no longer cover the message field, and menus are no longer see-through or cut off.
- The card "Remember as a note?" appeared below the visible part of the chat.
- The song tool is offered only if its model is installed, and a saved layout of the workspace opens with its tool again.
- A summary that gets ready no longer takes you out of the chat you opened meanwhile.
- An idea you gave to **Improve description** in the chat comes back if the helper fails.
- With 200 % zoom, the message field and **Stop** stay visible, and the start page fits small phones.
- **Clips made with Wan 2.2 on a Mac** no longer have frayed edges, and clips that begin with a picture or go on from another clip keep their brightness, colors and contrast. The page says what a first picture can do on a Mac, and "Freedom" appears only where it has an effect.
- **Films from the timeline** are saved as MP4 only with AAC sound, which QuickTime and televisions can play, otherwise as WebM. In Chrome they no longer get too much contrast.
- **Dictation** no longer writes "Vielen Dank." or "Thank you." when it only heard noise, and keeps these words when you say them. Sentences such as "Vielen Dank fürs Zuschauen und bis morgen" no longer disappear.
- **Reading aloud** leaves out source marks such as [W1] and formatting everywhere. It reads dates, years and list numbers at the start of a line ("14. März 2027"), and rows of numbers such as [1, 2, 3].
- **Night shift:** the rating now also starts on a Mac with 32 GB. If too little memory is free for ten minutes, the night shift ends without the rating, says why and keeps your pictures. The note about waiting for memory goes away when the wait is over.
- Picture descriptions no longer contain "none" or names such as "Style" or "Colors" as keywords.
- **Signs such as `<think>` or `<tool_call>` in code and texts** come back unchanged, and an answer that explains them no longer loses a part of its text. If the model thinks about such a sign, its thoughts no longer end up in the answer.
- Very large presentations, comparisons, tables and pasted texts no longer freeze the window. Above a limit, Studio shows them as plain text and says so.
- **Stop** also works while a model prepares your message.
- If the model stops thinking without writing an answer, the chat says so and offers **Regenerate**.

### Security
- **Other accounts on the same computer no longer get an answer from Studio:** no pages, chats, files or local API. Before Studio sends a key, a token or a question to another program on this computer, it checks whose program is at the other end. If the computer cannot say whose program asks, backups, the search in your folders, the list of connections and updates stay closed. On Windows, the new folders for chats and pictures outside your user folder are closed to other accounts if you installed Studio from source. Studio does not start while another program holds its port on the address `::1`, and names that address.
- **Text in documents, web pages and tool results** can no longer pass itself off as a new message to the chat model: marks such as `<|im_end|>` reach it as ordinary text. Invisible signs and signs that turn the text direction are written out wherever you decide about a text, and long rows of blanks are counted.
- **Files from outside** (chat exports, PDF, Office, pictures, sound) can no longer fill the memory. Shared folders are read without following links, files that are only in OneDrive are not downloaded, and one odd file name no longer stops the index.
- **A damaged file or a restored backup with unexpected content** no longer keeps Studio from starting: Studio leaves out only the damaged entry and keeps the file. Chats from a backup that this Studio did not make itself count as text of others, and restored schedules stay off until you switch them on.
- **MLX models:** Studio checks the real length of a chat before the model reads it. It loads a model from the search only if it knows every kind of rule in its tokenizer, whose work runs in a process of its own. Models without the file `tokenizer.json` are no longer offered or loaded.
- **Texts made to freeze the window** (Markdown files, imported answers, reading aloud) no longer do: only the extreme part is shown without formatting.
- **Check Studio** tells you on Windows when other accounts can read your data folder, and its copied result holds no full paths.

## [3.6.0] – 2026-12-29

### Added
- **Tables, data and code in the chat:** you can attach CSV, TSV, JSON, XML, YAML, INI, TOML, HTML, CSS, log files, subtitles (SRT, VTT) and code files, with the same limits as a TXT file. The document panel shows them as plain text, an HTML page as its source. Knowledge folders take in the same kinds of files as before.
- **Read scanned PDFs in the chat:** the note about a PDF without text now has the button **Read the text now**. Studio recognizes the text of the file you already chose, attaches it with page numbers and keeps the PDF. You can stop it at any time. The limits are 25 pages and 20 MB. On Windows and Linux, the button names the size of the text recognition if it is missing, and downloads it after your click. There it has not been tried on a real PC yet.
- **Welcome screen:** it shows the time left for the whole download. The chat model now loads first, and as soon as it is ready, **Start chatting** opens the chat while the rest loads in the background.
- **Diagnostics name the graphics card** with its memory and driver, and the installed builds of llama.cpp and stable-diffusion.cpp.

### Changed
- **Chat models larger than the graphics card (Windows and Linux):** llama.cpp now puts as much of the model on the card as its free memory holds and computes the rest on the processor, which is slower. Before, Studio asked for the whole model on the card, and a model that did not fit could fail to load. The knowledge model works the same way. llama.cpp keeps about 1 GB of the card free, so a model that only just fitted before can now run partly on the processor and answer more slowly. `STUDIO_LLAMA_GPU_LAYERS=all` brings the old behavior back. Not yet tested on a real graphics card.
- If a model does not start because the graphics memory is full, Studio says so in plain words and what helps.
- **Welcome screen:** each set says what it really contains, and if your computer gets no image model, one sentence says why. Without a graphics card, **Recommended** stays selected, and the screen says that the chat answers slowly. **Without extras** is hidden where it is the same as **Minimal**.
- On Windows and Linux, Studio looks at the graphics card right after the start, so that the first estimate for a picture is right.
- **Text recognition on a Mac** stops when you stop it or leave the page, instead of working on in the background.
- TXT and Markdown files in the chat are refused if they contain binary data anywhere, not only at the beginning. Knowledge folders read them as before.
- Updated packages: FastAPI 0.168.5, sse-starlette 4.0.2, KaTeX 0.19.2, Lucide 1.96.0, Vite 8.4.6, and in the app for Windows and Linux zbus 5.19.2 (RUSTSEC-2026-0724).

### Fixed
- **Built-in graphics (Intel UHD and Iris, AMD Radeon Graphics) no longer count as a graphics card.** On an ordinary laptop, Studio recommended a chat model that is far too slow there. Below 3 GB of graphics memory, it now recommends models and judges their fit as for a computer without a card. Graphics cards from 3 GB count as before, and so does AMD Strix Halo if the BIOS gives it at least 3 GB of its own memory.
- **Intel Arc cards on Windows:** Windows reports only about 2 GB for them. Studio now also reads the real size, so it recommends models that fit the card. Not yet tested on a real card.
- **Picture times on PCs without a graphics card:** Studio named the time of a graphics card (about 30 seconds) until the image engine was installed, and with built-in graphics always. It now names the time of the processor (about 9 minutes), and the time limit for a picture fits that. Intel graphics cards on Linux get the time of the processor too, because Studio cannot read their memory there.
- **Start in the terminal:** after the one-line installation, `./start.sh` and `./setup.sh` did not find `uv`, although the installer had just installed it.
- **Setup on Windows** ended with the advice to set `STUDIO_HOME`, although the folder was the default one.
- **Computers without IPv6:** Studio did not start and blamed the port.
- **Welcome screen:** the set, the total and the button showed different sizes, because some of them included the room for unpacking. After a restart in the middle of a download, it could show the recommended set instead of yours, and **Resume** would have loaded that one. **Resume** also appeared only after all other downloads had finished.
- The model display above the chat showed a stuck percentage during a download, and nothing at all while no chat model was installed.
- **Tables with many numbers** need up to three times as many tokens as Studio showed. It now counts them, shows the real size, and takes fewer rows if the table would not fit into a chat. Before, such a file could end with the message that the chat is too long.
- **Diagnostics** showed `{version}` instead of a value where no image engine is installed, and the memory view named macOS on Windows and Linux.
- **Text files in UTF-16**, such as "Unicode text" from Excel, were refused. They are read now.
- **Text recognition, cut-outs and poses on a Mac** that took longer than the time limit asked for a different file. The message now names the time limit.

## [3.5.1] – 2026-12-27

### Changed
- Updated package: Shiki 4.8.2, which colors the code in answers. Nothing looks or works differently.

## [3.5.0] – 2026-12-26

### Added
- **Macs with an Intel processor:** chat, knowledge, dictation, voices and the workspace run there now, installed from source. Pictures and video need macOS 26. Everything runs on the processor: small chat models are usable, one picture takes minutes, a clip hours.
- **Pictures and video on Windows 11 with an arm64 processor.** There is no build of the image engine for it, so Windows translates the x64 one. That is very slow. Windows 10 on arm64 stays without pictures, and the app says why.
- **Pictures and video on Linux with an arm64 processor.** The image engine has no official build for it, so Studio builds it in GitHub Actions from the unchanged source and downloads it from its own GitHub page. It needs Ubuntu 24.04, Debian 13 or newer.
- All three are tested only in GitHub Actions, with tiny models: chat, one small picture and enlarging it. Video has not run there yet. The ready-made apps are still for Macs with Apple silicon and x64 PCs.

### Fixed
- **Mac app from source:** `./mac-app/build.sh` stopped with an error with the newer Swift compiler on macOS 26.
- **Windows:** the temporary folder of text recognition, cut-outs and poses could stay behind when their program ended.

## [3.4.1] – 2026-12-26

### Security
- **Offline and Enterprise on a Mac:** a program inside the lock could attach a disk image or a RAM disk, and macOS then mounted it under `/Volumes`. The documentation said that mounting was closed. Nothing left the Mac this way, and no protected folder could be covered. The lock now refuses the system services and drivers that attach an image. Ejecting a volume stays possible.

### Changed
- Updated packages: sherpa-onnx 2.0.4 (Piper voices, transcription, speaker turns, separation of vocals). It no longer contains eSpeak NG, which tells the Piper voices how words are pronounced. Studio now brings it as a package of its own. All voices stay, those already downloaded too, and they pronounce texts as before.

### Fixed
- **NVIDIA cards on Linux:** the CUDA builds of llama.cpp now come with NVIDIA's CUDA libraries, as on Windows (0.4–0.6 GB more to download). Without them, the chat silently ran on the processor. If you already have such an engine, move llama.cpp to the Trash on the Models page and download it again. Not yet tested with a real NVIDIA card.
- **Linux:** if the chat runs on the processor although the engine is made for a graphics card, the model display and Settings say so and name the cause: missing CUDA libraries, a missing NVIDIA driver or no usable card.
- **Chat with llama.cpp (Windows, Linux and GGUF models on a Mac):** a piece of an answer was lost without a message if it contained one of three rare characters that some programs take for the end of a line (U+0085, U+2028, U+2029). They now arrive like any other character.

## [3.4.0] – 2026-12-25

### Added
- **See documents as they are:** a click on an attached PDF, Word, Excel, text or Markdown file opens it in a panel beside the chat, with its pages, tables and pictures. A page number in an answer opens the PDF at that page. **Text for the model** still shows what the model got. Word files look close to Word, not identical. Charts, pictures and conditional formatting in Excel files are not shown, and the panel says so. An extremely large Word file is attached as text only.
- **Created files too:** Word, Excel and HTML in the chat menu open in the same panel before you save them, and **Open as document** shows a single answer as a Word or Excel file, without names and dates.
- **Short thinking:** the **Think** chip now offers Off, Short and Full. Short ends the thinking after 1,024 tokens, and the answer begins. Hard questions can need Full. The line above an answer says when the thinking was kept short, or when a model can only think in full. Existing chats, personas and the local API keep on (now Full) and off.

### Changed
- Studio now keeps the documents you attach as files with the chat, also in backups. Before, it kept only their text, so documents from earlier versions still open as text. Deleting the last chat that shows a document for good removes its file.
- **The chat model loads while you type** or as soon as a file is attached, so less of the loading is left when you send. Only on power, with enough free memory and while no image job runs or is about to start. On a Mac it then also reads the open chat, so that after sending only your question is left to read; chats with pictures and models from the search are left out. Measured on a MacBook Air M5 with 32 GB and Qwen3.6 35B, model not loaded, 12 seconds of typing: the first word of an answer in an older chat of 3,400 tokens came after 0.3 instead of 9.2 seconds, in a new chat after 0.4 instead of 7.1 seconds. If you send nothing, it leaves the memory after 3 minutes.
- **Long chats** stay smooth while an answer is written: the earlier answers are no longer built again with every word.
- **Regenerate** and a changed last question no longer read the whole chat again on a Mac, only the question, as long as the model stays loaded and you wrote in no other chat in between. In a chat of 10,300 tokens the first word came after 0.2 instead of 11.8 seconds (same Mac). This also holds after Stop, until you start to write a new question, and for the next question after a summary. Chats with pictures and models from the search still read everything.
- **Stop** on a Mac now also works while the model is still reading a long question or document, except in chats with pictures.
- Deleting a chat on a Mac also removes it from the memory of the loaded chat model.
- Updated packages: FastAPI 0.168.4, pypdf 7.4.2 (a lower memory limit for one kind of compressed data in PDFs), mlx-vlm 0.8.6, Shiki 4.8.1, Lucide 1.95.0, libc 0.2.192.

### Fixed
- A question sent at the very moment the chat model is changed now waits for the new model instead of ending with an error.

## [3.3.1] – 2026-12-25

A security release. A full audit of the code found 15 defects and 11 open questions. The first four entries are the most serious ones.

### Security
- **Backup (Windows):** a crafted backup could write files outside Studio's folder while it was being restored. Studio now refuses a backup whose list points to another drive.
- **HTML preview:** an answer could make the sealed preview connect to a computer that the answer names. Elements that load or refer to something by themselves are now inert, and links are not looked up before a click.
- **Offline and Enterprise on a Mac:** another program on the same Mac could get hold of the session key after the server had ended. Every server start now has a new key and a new page, and the app sends the key only to a server that signs a fresh random value with it. The app for Windows and Linux asks for the same proof.
- **Offline and Enterprise on a Mac:** a program inside the lock could have macOS start another program outside it. The lock now denies this, together with name resolution, Apple events, new background jobs, and writing to start items, the app itself and Studio's list of approved engines. Studio tries these rules at every start and does not run without them.
- **Chat:** after a picture, a document or a passage of your knowledge, the model can only suggest images and you confirm each one. This now also holds with an earlier answer brought back and after a change of the model.
- **Temporary and deleted chats:** backups no longer contain their pictures, the pictures of a temporary chat are deleted when you quit Studio, and the browser keeps no copies of chat pictures. Deleting a chat for good also removes copies of its damaged file.
- **Exports:** a message with special characters can no longer make its export grow without end, and many open brackets no longer take minutes.
- **Windows:** a web page can no longer make Studio look for a file on another computer.
- **Enterprise:** copying, dragging and the context menu are off in the HTML preview too. macOS keeps no picture of the windows for restoring them.
- **Diagnostics** no longer contain text from the image engine. The job itself still shows it.
- **Links** open the browser only after a click on them. In Offline and Enterprise the app for Windows and Linux always uses the server that came with it.
- **Shared folders** from a restored backup must follow the same rules as newly added ones.
- **Files:** clips that grow beyond the size limit at their end, and Word or Excel files with extreme nesting, are refused.
- **Updates and installation:** they always take the release tag, `start.sh` installs exactly the locked packages, and two update requests start only one update.
- **Releases** are built without caches, and each check compares the locked packages with the published advisories.
- **Engines:** Studio checks llama.cpp and stable-diffusion.cpp before every start and refuses an engine that was changed after the install.
- **Models from the search:** Stop now also works when the chat template of such a model never ends. Voice archives cannot unpack more than the allowed size.
- **Pictures (Windows and Linux):** the picture tools no longer pass PostScript files to other programs.
- **Enterprise:** styles and clips start only with approved image models. Leaving Enterprise after a crash and restoring a backup over a damaged workspace need an administrator, as everywhere else. A backup with unfinished changes is refused on Windows.
- **Linux:** in Offline and Enterprise, the start files of your account are read-only for Studio. On Windows, crash reports of the server and the models are off in these modes.

### Changed
- **Show Logs** says where the logs are in Offline on a Mac, instead of opening the Finder.

### Fixed
- A damaged entry in the image queue no longer keeps Studio from starting. The other jobs stay, and a copy is kept. If the file cannot be read at all, Studio keeps it and starts with the queue paused.
- A damaged projects file is set aside instead of being replaced.
- One file that cannot be indexed no longer holds up the rest of your knowledge folders.
- Damaged picture details no longer break the gallery.
- A schedule that you paused or removed no longer runs once more, and the night shift waits after a restore.
- A very large JSON schema in a request to the local API can no longer hold up Studio, and refused requests no longer flood the security log.
- After a crash, Studio removes the leftover settings file of the image engine from the temporary folder at the next start.
- Linux: a mounted folder with an unusual name no longer keeps Studio from recognizing the workspace.

## [3.3.0] – 2026-12-25

### Added
- **Deleted chats:** the end of the chat list opens what you deleted. Read a chat, restore it, or delete it for good together with its images. Before, that was possible only by hand in the data folder.
- **Temporary chat:** never written to the disk, gone when you delete it or quit Studio. "Keep this chat" saves it after all.
- **Charts and diagrams in answers:** bars, lines, areas and pies from the numbers of the answer, flowcharts and sequences from Mermaid code. Each has its table and its code. Exports contain the numbers as a table.
- **Edit an answer as a document:** mark a passage and have only that one rewritten. You see the difference before anything changes, and the version before stays.
- **Earlier chats as knowledge:** ask "What had we decided about …?", and Studio gives the model fitting passages from your other chats, with a link to each. It needs no extra model.
- **Skills:** saved instructions that the chat model fetches by itself when a question calls for one, or that you choose with "/". They are part of the backup.
- **Learn:** a new area of the workspace makes a quiz, flash cards or a summary to listen to from your own documents.

### Changed
- The workspace has seven areas, Alt+1 to Alt+7. They stand in one bar, and a mark with a soft light slides to the one you choose.
- Glass: chats and images run under the header and the composer, which blur them, as menus do. Settings › Appearance › "Reduce transparency" makes everything solid again.

### Fixed
- **Windows:** installing an engine no longer fails when the virus scanner is still reading the new program. Studio waits up to 15 seconds for it.
- Comparing two texts in a narrow window: the new line stands under the old one instead of being cut off at the edge.

## [3.2.0] – 2026-12-24

### Added
- **Automatic backup:** Settings › Backup makes a backup by itself every day or every week, when Studio is idle. It is off until you choose a folder. Files that did not change take no extra space, except on exFAT drives. After a successful backup, automatic backups beyond the number you keep are deleted for good; backups you made yourself stay. Not in Enterprise.
- **Mac app:** the Dock icon shows the progress of the running image.
- CI opens the real pages in Chromium, Firefox and WebKit: errors, accessibility, sideways scrolling, gallery rows and focus.

### Changed
- **Gallery with thousands of images:** only the rows near the visible part are drawn. With 5,000 loaded images, 95 % of the frames while scrolling in WebKit, the engine of the Mac app, now take at most 18 ms (MacBook Air M5). Before, one in twenty took more than 480 ms, with a third of these images loaded.
- **Chat list:** 200 chats are drawn first, more when the end comes near. Opening a chat with 1,000 in the list takes about a third less time.
- **Smaller on a Mac:** pandas, pyarrow and datasets are gone, about 170 MB on the disk. mlx-lm needs them only for training.

## 3.1.0 – 2026-12-24

Not published on its own; part of 3.2.0.

### Added
- **Commands in the message field:** "/" at the start lists attaching, thinking, answer style, persona, a new chat and your saved prompts. Letters filter, the arrow keys choose, Enter runs.
- **Workspace:** the overview starts with a card and a drawing for each area. A handle between the columns sets their widths, with the mouse or the arrow keys.
- **Models:** a bar in each row shows how much of this computer's memory a model needs.
- **Settings:** a list of the sections beside the page in wide windows.
- Two more examples in an empty chat: shorten a text, turn notes into a table.

### Changed
- **Message field:** one "+" holds attaching a file, the prompt library and the prompt helper. Three buttons fewer in the bar.
- **Models:** until a chat model is installed, the page starts with the models recommended for this computer. The filters wait behind one button.
- **Sidebar:** image engine, power and security share one status line. A row comes back by itself when it has something to say; Offline and Enterprise always stay visible.
- Disclosures open softly where the browser supports it, and at once with reduced motion.

## 3.0.2 – 2026-12-24

Not published on its own; part of 3.2.0.

### Added
- **Notice before the Trash deletes images:** with a deadline set in Settings, Studio now announces a day ahead how many images it will delete for good, and "Keep" starts the deadline over. Images that became overdue while Studio was closed get this day too; before, they were gone at the next start.
- Right click on a chat in the sidebar opens its menu.

### Changed
- **Chat search needs far less memory.** With 1,000 chats, the server used 148 MB instead of 580 MB after a search, and the first search took 0.3 s instead of 0.9 s (MacBook Air M5).
- The chat list reads only chats that changed: 12 ms instead of 66 ms with 1,000 chats.

### Fixed
- Narrow windows: the spoken name of the model button now begins with the text it shows.
- Screen readers: wide code blocks and tables no longer appear as landmarks of the page.

## [3.0.1] – 2026-12-24

### Fixed
- **Mac app from the release page:** 3.0.0 could end right after the start, when the page asked macOS whether notifications are allowed. Seen on macOS 27. The callback for Touch ID had the same weakness and is corrected too.

### Changed
- The start test of the release now watches the Mac app for 20 seconds after its server answers. The one for 3.0.0 stopped earlier and missed the error.
- Updated packages: FastAPI 0.168.3, pypdf 7.4.1, Lucide 1.94.0.

## [3.0.0] – 2026-12-23

A workspace for texts, pictures, video, sound and workflows, security modes in the packaged apps, a backup inside the app, and models from Hugging Face. New models are optional; none is downloaded by itself. The packages were tested on a MacBook Air M5 with 32 GB and in GitHub Actions; [docs/HARDWARE.md](docs/HARDWARE.md) says what was not tried on real hardware.

### Added
- **Workspace** with six areas: Overview, Texts and code, Image and video, Audio and music, Timeline, Workflows. Panels can float or open in a window of their own; layouts can be saved.
- **Texts and code:** compare two texts without a model, edit up to 12 files and accept or reject the model's proposal for each, text recognition for images and scanned PDFs.
- **Workflows:** steps one after another or a graph with branches, own tools, a team review with several roles, a planner with a fixed list of tools, schedules that run while Studio is open and idle.
- **Pictures:** an editor with up to 12 layers (masks, curves, brush, clone stamp, text), comparison of two models, up to four seeds, expert settings for steps, guidance, detail and noise, borders added around a picture. On a Mac also FLUX.1 Schnell, FLUX.2 Klein and Z-Image Turbo, LoRA styles for Qwen Image 2.1, and editing with up to three reference pictures.
- **Video on a Mac:** Wan 2.1 and 2.2, clips changed frame by frame with ControlNet or FLUX.2 Klein, SeedVR2 for detail, Real-ESRGAN for size, Wav2Lip for lips, MiniMax H3 for Macs with 64 GB of free memory. Interrupted clips can go on from saved frames.
- **Video, guided pictures and LoRA styles on Windows and Linux (x64):** Wan 2.1 and 2.2, ControlNet Canny, Depth and OpenPose, editing clips with FLUX.2 klein, enlarging clips, comparing image models, and styles from `.safetensors` files, all with stable-diffusion.cpp. Not yet tested with the real models or on real PC hardware.
- **Timeline:** up to 12 clips, sound mix, keyframes, transitions, captions (SRT, WebVTT), export as video, project files with the source media.
- **Windows and Linux: dictation, chat titles, prompt helper and image descriptions.** They run on the processor, so that the graphics card stays free for chat and images. Dictation needs Whisper Small or Whisper Turbo; the rest uses Qwen3.5 4B (GGUF) if it is installed, titles and prompts also Qwen3.5 2B. Not yet tested on real PC hardware.
- **Windows and Linux: text recognition, cut-outs, poses, depth maps and lip sync.** They use optional models on the processor (PP-OCRv6, BiRefNet lite, DWPose, Depth Anything V2 Small, YuNet); a Mac keeps Apple Vision. Tried with the real models on the processor of a Mac, not yet on a real PC.
- **Sound:** Piper voices in seven languages, transcription with Whisper on the processor, speaker turns, separation of vocals and accompaniment, a note editor, singing with Piper or DiffSinger, hands-free conversation.
- **Models from Hugging Face:** search or paste a link, see what this computer can use, accept the license, download with a checksum. Files you already have can be imported. The Models page shows after a check whether a model works here.
- **Chat:** Word and Excel files, earlier answers of a question, branches, saved prompts, export as Word or Excel, choice of folders for a question.
- **Security modes in the packaged apps** for macOS, Windows and Linux: Standard, Offline and Enterprise ([docs/MODES.md](docs/MODES.md)). On Windows and Linux they were not tried on a real PC yet.
- **Backup in Settings:** back up, check and restore while Studio runs; the replaced content is kept. Also as `python -m studio_server.backup`.
- **Packages with their own Python:** the release app for the Mac and the installers for Windows and Linux contain the server. They need no Git, uv or Node.js.
- **Dark appearance:** light, dark or like the system.
- **Local API:** `response_format` with `json_object` and `json_schema`; the answer is checked before it is sent ([docs/LOCAL-API.md](docs/LOCAL-API.md)).
- `STUDIO_MODELS_DIR` puts the models on another drive. If the drive is missing, Studio says so and goes on when it is back.

### Changed
- **One way to make an image.** The choice between Draft and Final, "Refine as final" and the draft/final compare are gone. Every picture is made with the fast model (on the Mac Qwen Image 2.1 Turbo), which gives better results than the former Final. The base model is no longer downloaded (7.2 GB less) and can be removed on the Models page. Older finals stay in the gallery. A night shift picks the best images instead of rendering them again. `POST /api/jobs/{id}/final` answers 410; `preset: "final"` in older scripts means the same as `entwurf`.
- The Models page shows the folder and the files of every installed model.
- New logo, a cactus with a coral dot. The interface uses green for what is selected or can be used and orange for running work, instead of blue.
- The Models page has five groups: chat, image, video, extras, engines.
- On battery the chat model leaves memory after 3 minutes without use at the latest, and sooner when memory is critically short.
- Choosing a model for workflow steps no longer changes the chat model.
- Workflows, prompts, layouts and favorites are stored with your Studio data, not only in the browser.
- The interface says "the chat model" instead of "Qwen" and shows the name of the model where it helps. Each answer keeps the name of the model that wrote it; exports name only that model, never the one that is active now.
- The Models page shows installed and recommended models first and the rest behind one line per group.
- File, download and disk sizes count like the Finder and Hugging Face (1 GB = 1000³ bytes). The same download no longer has two sizes in setup and in the app.
- Without an image model, Image mode says so and leads to the Models page instead of showing file paths.
- Files are chosen in one kind of field everywhere, also by dropping them on it.
- Text you have not sent or saved yet survives a reload, a quit and a change of the mode, separately for each chat.
- Dictation stops when you leave the page, and the text goes where you started it.
- Studio asks before a new result replaces unsaved image layers.
- One broken workspace tool no longer takes the others down.
- An error in a page no longer leaves an empty window: it says what happened and offers **Reload** and **Open settings**.
- A chat open in two windows stays in step. A window that missed newer messages can no longer replace them by a changed question or a new answer.
- Attachments, error messages and a question you are changing stay with their chat when you open another one.
- **Compare two texts** also opens Word and Excel files.
- The workspace says when a run is done and leads to the result, takes several dropped files at once and names those it cannot take, and has a button to the Models page wherever a model is missing.
- A waiting schedule notices a connected power adapter at once.
- Files of Hugging Face models whose entry was lost can be moved to the Trash. The search says what to do when it fails, and downloads say when the drive is the problem.
- The local API refuses `logprobs`, `top_logprobs`, `logit_bias` and audio output instead of ignoring them.
- `setup.sh` and `setup.ps1` check the version of uv, before an update changes anything.
- The packaged Mac app starts a crashed server again once; after a second crash it shows the log.

### Fixed
- The network self-test no longer reports the first moment of a model download as unexpected traffic.
- A finished video is no longer lost when the connection breaks while it is handed over.
- Timeline export: sound and picture stay within 40 ms, also in Chrome (up to 110 ms before).
- Attachments of an unsent message, the reason of a failed answer, the layers of the image editor and the fields of an image style that is being imported survive a reload and a quit.
- **Stop** works at once with many browser windows: all windows share one connection for live events.
- A Piper voice is unpacked once, not for every text.
- MiniMax H3 with a motion reference no longer works across cuts. Cuts are found with a shaking camera too.
- New clips start at 832 × 512. At 640 × 384 Wan 2.2 gave washed-out colors and blocks; the small sizes are now marked as rough.
- Wan 2.2 changes clips at 832 pixels on the long edge. At 512 pixels the result had a dot pattern; that size stays as a quick, rough look.
- Pictures of any size from the image editor can be upscaled.
- An unpacked engine no longer offers a check that compared nothing.
- The size shown for clips with non-square pixels is right in the Mac app as well.
- The licenses are listed completely: [docs/LICENSES.md](docs/LICENSES.md) has a row for every catalog entry, and a test compares it with the catalog. [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) names the GPL libraries inside the PyAV, pillow-heif and sherpa-onnx packages (x264, x265, eSpeak NG).
- **License of the packages:** because of these libraries, each release package as a whole is passed on under the GPL-3.0, with the source code in the same release. Studio's own code stays under the Apache License 2.0. Nothing changes for using it.

### Security
- KaTeX 0.19.1 for every web package (GHSA-238p-pmpm-9mq7).
- The pattern that finds sheet numbers no longer slows down on long input (CodeQL `py/polynomial-redos`).
- Documents are read in a separate process that cannot load other code.
- Offline and Enterprise: the context menu and the Services menu of macOS no longer lead to the web or to other apps.
- Enterprise on the Mac: after a lock, a file that another program keeps open holds the volume for about 15 seconds at most.

## [2.2.0] – 2026-12-18

Knowledge search without GPL: on the Mac it runs on llama.cpp like on Windows and Linux, and mlx-embeddings (GPL-3.0) is gone.

### Changed
- **Knowledge on the Mac now runs on llama.cpp**, like on Windows and Linux: Qwen3-Embedding 0.6B (GGUF Q8_0) in its own `llama-server --embedding` with the Metal build (`llama.cpp-macos-arm64`). Chat, dictation and the helper model stay on MLX. On a Mac `recommended` now contains `qwen3-embedding-0.6b-gguf` and `llama.cpp-macos-arm64` instead of `qwen3-embedding-0.6b-mlx` (still ~49 GB on 32 GB). After the update, install both on the Models page (or `./setup.sh --models qwen3-embedding-0.6b-gguf`); until then knowledge reports the model as missing.
- **One-time re-index:** the existing knowledge index on a Mac was built with the MLX model. Studio notices the other model name and embeds every shared file once more by itself during idle time; until a file is done, the search does not find it. Nothing needs to be deleted.
- `STUDIO_EMBED_BACKEND` accepts `auto` and `llamacpp`; the old value `mlx` counts as `auto` and logs a warning.
- The local API names the embedding model `Qwen3 Embedding 0.6B (GGUF)` on the Mac too.
- The model catalog can mark an entry `retired`: never recommended or downloaded again, listed on the Models page only while it is on disk ("No longer used"), with "Move to Trash" as the only action. `setup.sh --list` marks it with `-`.

### Removed
- **The `mlx-embeddings` dependency (GPL-3.0)** and the MLX embedding worker (`embedding_worker.py`). No Python package in the server environment is GPL-licensed now (*correction, December 2026:* this is not quite right: the published pillow-heif wheel contains the GPL library x265, see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)); the remaining MLX packages (mlx, mlx-lm, mlx-vlm, mlx-audio, mlx-whisper) are MIT.
- The MLX embedding model `qwen3-embedding-0.6b-mlx` (`models/Qwen3-Embedding-0.6B-8bit`, 0.6 GB) is retired: Studio no longer uses or offers it. An existing copy shows up on the Models page as "No longer used" and can be moved to the Trash there.

## [2.1.0] – 2026-12-18

Update check on click, recovery screen, chat meter, chat as one HTML file, a local OpenAI-compatible API, and repository polish. The Mac keeps working as before.

### Added
- **Update check only on click** (Settings › About & updates): one request to the GitHub releases API (`api.github.com/repos/jkaem33/cloudfree-studio/releases/latest`), never at start, on a timer or on focus. Shows the installed and the latest version with the release notes; a failed check shows the error, never "up to date". Git installs sitting exactly on a release tag with a clean tree can update in the app (two confirmations: install, then restart); other installs get the release page. The Mac and desktop apps are not updated in place (release page, `SHA256SUMS.txt`).
- **`./setup.sh --update` / `.\setup.ps1 -Update`** (`--tag vX.Y.Z`, `--yes`): updates a git install on a release tag to the latest (or a given) release: `git fetch --tags`, checkout, `uv sync --frozen`, `npm ci` and the interface build; never touches data or models. Marker lines and fixed exit codes for the app.
- **Restart after an update:** the server exits with code 75 after `POST /api/update/restart`; the Mac app and the desktop app start it again.
- **Recovery screen** in the Mac app and the desktop app when the server does not start: last log lines, Try Again, Open Log Folder, Run Diagnostics (the server's diagnosis if it answers, else local checks), Copy Details. English and German.
- **Chat meter** in the chat header: context fill ("12k of 64k") with a bar, tokens per second, time of the last answer, time to first token and total time; warns near and at the limit with icon and words. Accessible (`role="meter"`, keyboard popover). The server sends `context` and `meter` with the chat and the `done` event (MLX and llama.cpp).
- **Chat as one offline HTML file:** "Download as HTML" in the chat menu and `GET /api/chats/{id}/export.html`: inline style (light and dark), images as data URIs, Markdown, code and math (MathML for a TeX subset) rendered as static HTML, no scripts and no remote resources.
- **Local OpenAI-compatible API** (Settings › Local API, off by default): `/v1/models`, `/v1/chat/completions` (streaming and not) and `/v1/embeddings` when an embedding model is installed, with a Bearer token (show, copy, regenerate). Uses the active chat model through the normal queue; loopback only, browser requests are refused, rate and size limits. See [docs/LOCAL-API.md](docs/LOCAL-API.md).
- **Repository:** README with logo for light and dark, badges, demo animation and screenshots; German README (`README.de.md`); `CODE_OF_CONDUCT.md` (Contributor Covenant 2.1), `SUPPORT.md`, `THIRD_PARTY_NOTICES.md`, [docs/CI.md](docs/CI.md).
- **CI:** Dependabot for uv, npm, Cargo and GitHub Actions (weekly, grouped); an npm audit gate in the web job (moderate and above fail unless accepted with a reason and an expiry date); a smoke test of `setup.sh --update` in the install.sh (Linux) job.

### Changed
- From the start of an update until the restart Studio starts no new work: changing `/api` requests get 409 `update.locked`, `/v1` answers 503 `update_pending`, image jobs and the night shift wait. The setup child runs in its own process group.
- The log filter hides local API tokens and Bearer values.
- `install.sh` / `install.ps1` check the release tag GitHub returns and point to `setup --update`.
- Every GitHub Action is pinned to a full commit SHA.
- docs/LICENSES.md: mlx-embeddings is GPL-3.0 (was listed as MIT).
- The version is 2.1.0.

## [2.0.0] – 2026-12-18

"Compatibility for all devices": Cloudfree Studio runs on Windows 10/11 and Linux PCs (x64 with NVIDIA, AMD or Intel graphics, or only the processor) with chat, images, upscaling and knowledge. The Mac keeps working exactly as before. The PC path is tested with fakes and in GitHub Actions (without a graphics card), not yet on real PC hardware.

### Added
- **One-line install:** `install.sh` (`curl … | sh`, Mac and Linux) and `install.ps1` (`irm … | iex`, Windows) install uv if missing, get the latest release into `STUDIO_HOME/website` and install the runtime; the app's welcome screen then recommends the models. Running it again updates a git install.
- **Gated releases:** a version tag runs every check and builds every file (Mac zip, Windows and Linux installers, `SHA256SUMS.txt`) on exactly that commit; the release is published only if all of it succeeded ([docs/RELEASING.md](docs/RELEASING.md)).
- **Windows support:** `setup.ps1` and `start.ps1` (Windows PowerShell 5.1 or later, no admin rights) with the same options as `setup.sh` (`-Models recommended|minimal|none|all|<ids>`, `-NoExtras`, `-AcceptLicenses`, `-List`, `-Verify`, `-Help`; the `setup.sh` spelling works too). They check Windows, memory, graphics card and tools (and print the `winget` commands for missing ones instead of installing them), install the runtime and download through the same catalog code as `setup.sh` and the app.
- **Images on Windows and Linux** through [stable-diffusion.cpp](https://github.com/leejet/stable-diffusion.cpp) (official release builds, `sd-cli`, MIT), behind the existing image-engine interface: drafts, finals as a refinement, variants, edit and retouch where the model can do it, references, upscaling with Real-ESRGAN ×4 (×2 by scaling down). One process per job, offline (network options are refused), prompts in private files, results checked like on the Mac. Models in the catalog: Z-Image Turbo (Apache-2.0, the PC default), FLUX.2 klein 4B (Apache-2.0, can edit) and Qwen Image 2.1 in 4-bit and 8-bit (Qwen Research License, needs consent). The Models page can choose the active image model.
- **Knowledge on Windows and Linux:** embeddings through llama.cpp (`llama-server --embedding`) with Qwen3-Embedding 0.6B GGUF; an index built with another backend is embedded again automatically.
- **Engine builds per graphics card:** setup and the app pick the official llama.cpp and stable-diffusion.cpp build for the GPU (CUDA with a recent NVIDIA driver, Vulkan for AMD, Intel and older NVIDIA drivers, CPU otherwise); the CUDA runtime comes along on Windows. See [docs/HARDWARE.md](docs/HARDWARE.md).
- **Desktop app for Windows and Linux** (`desktop/`, Tauri 2): starts the server, shows Studio in its own window, tray with status, "Unload Chat Model", "Open in Browser" and "Show Logs", stops the server cleanly on quit, follows the Studio language. Built only in GitHub Actions; installers (`.exe`, `.msi`, `.AppImage`, `.deb`) and `SHA256SUMS.txt` are attached to the GitHub release. Not code-signed yet.
- **`/api/status` → `features`:** what runs on this computer (chat, images, upscaling, knowledge, dictation, helper, image descriptions) and, if not, why (`platform`, `engine_missing`, `model_missing`, …); the interface explains missing features instead of hiding them.
- **`POST /api/app/shutdown`** for the desktop app, protected by a token only the app knows (`STUDIO_SHUTDOWN_TOKEN`); without a token the route does not exist.
- **Platform layer** (`platform_support.py`): process groups and stopping on Windows (Job objects, `taskkill`), keep-awake (Windows, `systemd-inhibit`), power and memory readings, Trash on Linux and the Recycle Bin on Windows (only where it cannot delete for good), single-instance lock, exclusive listen sockets on Windows.
- **New environment variables:** `STUDIO_IMAGE_ENGINE`, `STUDIO_SDCPP_BIN`, `STUDIO_SDCPP_ARGS`, `STUDIO_EMBED_BACKEND`, `STUDIO_EMBED_GPU_LAYERS`.
- **Docs:** [docs/HARDWARE.md](docs/HARDWARE.md) (what runs where, memory tables, builds per graphics card, what is tested), install guide per system, [AGENTS.md](AGENTS.md) for an AI agent install on macOS, Windows and Linux.
- **CI:** the server on Linux and Windows, the real llama.cpp and stable-diffusion.cpp builds with small pinned models, knowledge embeddings against a real `llama-server`, and the desktop installers.

### Changed
- **Default data folder per system:** Windows `%LOCALAPPDATA%\CloudfreeStudio`; Linux `~/.local/share/cloudfree-studio` (or `$XDG_DATA_HOME/cloudfree-studio`) for new installs, while an existing 1.0 install in `~/Projekte/studio` keeps being used. macOS is unchanged (`~/Projekte/studio`).
- Setup on Windows and Linux writes `STUDIO_HOME/desktop.json`, so the desktop app finds the repo.
- MLX packages are installed only on Macs with Apple silicon; numpy is a direct dependency of the server.
- The Linux llama.cpp builds get the CUDA runtime folders on their library path when they are next to the build.
- The server version is 2.0.0.
- Engine builds of one release (CPU, Vulkan, CUDA) share a folder; a `.variant` file in it names the installed one, so installing another build (for example CUDA after a driver update) really replaces it. The old build goes to the Trash.
- On Windows, a model moved into a `.trash` folder (too big for the Recycle Bin) is named on the Models page: delete that folder to free the space. Studio never deletes it.

### Not in 2.0
- Dictation (Whisper) and the helper model (prompt helper, image descriptions while idle) still need a Mac with Apple silicon; the interface says so on other computers.
- No stable-diffusion.cpp build for arm64 PCs: Windows and Linux on arm64 get chat and knowledge only.
- The Linux stable-diffusion.cpp builds need glibc 2.38 or newer (Ubuntu 24.04, Debian 13, Fedora 40); the Linux llama.cpp CUDA builds need the CUDA runtime from the system.

## [1.0.0] – 2026-12-17

First release, for Macs with Apple silicon. Cloudfree Studio is now licensed under the Apache License 2.0.

### Added
- **Two languages:** the interface, server messages and the Mac app are English by default; German can be chosen in Settings › Language / Sprache and applies at once. Texts Studio writes for you (chat titles, image descriptions, storyboard plans, night-shift ratings, export file names) follow the language; your own chats and prompts are never translated.
- **Model manager:** a Models page (Settings › Models, ⌘K, model pill) with the catalog, size, license, hardware fit and checked state; downloads with progress, pause, resume, cancel and sha256 verification, a disk-space check, "Use for chat" and "Move to Trash". Licenses with conditions (Qwen Research License) are shown and accepted before the download.
- **First-run welcome screen:** recommends a set of models for this computer (Recommended, Without extras, Minimal) and downloads it in one go.
- **llama.cpp chat backend:** GGUF models run through the official `llama-server` (local child process, offline). MLX stays the backend on Apple silicon. Groundwork for Linux and Windows; on Linux the chat works through `setup.sh`, images, dictation and knowledge still need a Mac.
- **Hardware detection:** chip, memory and graphics card decide which models are recommended and how well each fits (`/api/hardware`).
- **One model catalog** (`server/src/studio_server/catalog.json`) shared by `setup.sh` and the app, with GGUF models (Qwen3.5 2B/4B/9B, Qwen3.6 35B-A3B) and llama.cpp builds per platform and graphics card.
- **One-step setup:** `./setup.sh` installs the runtime and the recommended models for the detected hardware; new options `--models recommended|minimal|none|all|<ids>`, `--accept-licenses`, `--list`. [AGENTS.md](AGENTS.md) lets an AI agent do the whole install after one round of questions.
- **CI:** an integration test of the llama.cpp backend against the real `llama-server` with a small GGUF model on Linux.
- **Mac app "Cloudfree"** (`mac-app/`): its own window, starts and stops the server, menu bar status with "Unload Chat Model", macOS notifications, downloads, file pickers and microphone access for dictation.
- **Name and brand:** Cloudfree Studio with the "Two windows" logo (one window for chat, one for images, their blue overlap is the studio); colors graphite, white and signal blue.
- **Accessibility:** menus show full names and stay inside the window, focus stays usable in menus and dialogs, toasts with "undo" are visible and announced; axe-core reports no violations.
- **Knowledge:** a helper model writes prompts in parallel to rendering, images in chat, dictation with Whisper, image descriptions while idle, answers from your own folders with sources, image critique.
- **Bigger features:** order images straight from the chat, storyboards, fixed character seeds, projects, night shift.
- **Usability:** command palette ⌘K, keyboard shortcuts, viewer zoom, multi-select, remaining time with a thermal model, honest memory display, reorderable and pausable queue, settings page.
- **Images:** final as a refinement of the draft (~70 s instead of ~4 min), variants ×4, formats, upscaling with Real-ESRGAN, PNG metadata, favorites, search, trash with undo, photos and characters, edit and retouch, style blocks, prompt history.
- **Chat:** base instruction, response style, personas, notes, AI titles, prompt cache (first token up to 45× faster), search, pinning, code and math, documents.
- **Operation:** only on this Mac (localhost), integrity checks for engine and models, keep-awake during jobs, battery, memory and disk logic, "render later", engine update with verification, export, diagnostics, resuming interrupted answers.
- **Setup:** `setup.sh` downloads the engine and models with pinned revisions and sha256 verification; guides for people ([docs/INSTALL.md](docs/INSTALL.md)) and AI agents ([AGENTS.md](AGENTS.md)).

### Changed
- **English folder layout for new installs:** `data/`, `media/`, `models/`, `engine/current`. Existing installs keep `daten/`, `medien/`, `modelle/`, `engine/aktuell`; Studio detects the layout and moves nothing.
- **Existing installs start in English** after this update (the setting has no language yet). Switch back under Settings › Language / Sprache; an unchanged default base instruction and the built-in personas follow the language, edited ones stay as they are.
- **Network:** Studio stays offline except for downloads you start in the model manager or with `setup.sh`; the network self-test does not count those as findings.
- **English file names in the repo:** server modules, tests, web components and scripts were renamed (for example `wissen.py` → `knowledge.py`, `Einstellungen.tsx` → `Settings.tsx`, `scripts/engine-pruefen.sh` → `scripts/verify-engine.sh` with English flags such as `--release`). The old script name and the German flags still work. Restart Studio after updating, because the worker module paths changed.
- **Docs and code comments** are English throughout.
- Qwen unloads automatically after 15 minutes of idle time and can be unloaded by hand.
- Image engine: only the Draw Things engine remains (mflux removed after a comparison: 1.7× faster drafts, 2× faster finals).

### Fixed
- Ctrl+C stops the server without a traceback.
- The model pill no longer stays stuck at its old width in background windows.
- `./start.sh` reads the folder layout from the server (`config --shell`): new installs and Linux no longer show "model file missing" notes for `modelle/drawthings`, and the image engine is checked only on a Mac where it is installed. It now syncs with `uv sync --frozen`.
- `./setup.sh --verify` without `--models` checks only what is installed, so it passes after `--models minimal`/`none` or a declined license.

## Beginning (16 Dec 2026)

- Local chat with Qwen3.6 35B-A3B (MLX) and image generation with Qwen Image 2.1 via `draw-things-cli`.

[Unreleased]: https://github.com/jkaem33/cloudfree-studio/compare/v4.0.1...HEAD
[4.0.1]: https://github.com/jkaem33/cloudfree-studio/compare/v4.0.0...v4.0.1
[4.0.0]: https://github.com/jkaem33/cloudfree-studio/compare/v3.6.0...v4.0.0
[3.6.0]: https://github.com/jkaem33/cloudfree-studio/compare/v3.5.1...v3.6.0
[3.5.1]: https://github.com/jkaem33/cloudfree-studio/compare/v3.5.0...v3.5.1
[3.5.0]: https://github.com/jkaem33/cloudfree-studio/compare/v3.4.1...v3.5.0
[3.4.1]: https://github.com/jkaem33/cloudfree-studio/compare/v3.4.0...v3.4.1
[3.4.0]: https://github.com/jkaem33/cloudfree-studio/compare/v3.3.1...v3.4.0
[3.3.1]: https://github.com/jkaem33/cloudfree-studio/compare/v3.3.0...v3.3.1
[3.3.0]: https://github.com/jkaem33/cloudfree-studio/compare/v3.2.0...v3.3.0
[3.2.0]: https://github.com/jkaem33/cloudfree-studio/compare/v3.0.1...v3.2.0
[3.0.1]: https://github.com/jkaem33/cloudfree-studio/compare/v3.0.0...v3.0.1
[3.0.0]: https://github.com/jkaem33/cloudfree-studio/compare/v2.2.0...v3.0.0
[2.2.0]: https://github.com/jkaem33/cloudfree-studio/releases/tag/v2.2.0
[2.1.0]: https://github.com/jkaem33/cloudfree-studio/releases/tag/v2.1.0
[2.0.0]: https://github.com/jkaem33/cloudfree-studio/releases/tag/v2.0.0
[1.0.0]: https://github.com/jkaem33/cloudfree-studio/releases/tag/v1.0.0
