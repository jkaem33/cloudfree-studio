# Cloudfree Studio – Manual

How to use every part of Studio. Installation is in [INSTALL.md](INSTALL.md). Which feature runs on which computer is in [HARDWARE.md](HARDWARE.md#features-per-system).

**⌘** is the key on a Mac; on Windows and Linux use **Ctrl**.

**Contents:** [First steps](#first-steps) · [Chat](#chat) · [Knowledge](#knowledge-from-your-folders) · [Images](#images) · [Storyboards](#storyboards) · [Projects](#projects) · [Night shift](#night-shift) · [Videos](#videos) · [Workspace](#workspace) · [Workflows](#workflows-schedules-and-the-agent) · [Image editor](#image-editor) · [Guided pictures and clips](#video-and-guided-pictures) · [Timeline](#timeline) · [Audio and music](#audio-and-music) · [Models](#models) · [Settings](#settings) · [Backup](#backup) · [Security](#security-and-network) · [Operations](#operations) · [Troubleshooting](#troubleshooting-image-engine) · [For developers](#for-developers)

## First steps

1. **Start.** Open the app, or run `./start.sh` (Windows: `powershell -ExecutionPolicy Bypass -File .\start.ps1`) and open `http://localhost:8790`. There is no login: only this computer can reach Studio.
2. **Get a model.** Without a chat model, a welcome screen opens. It has up to three sets chosen for your computer, with what they are good for and how much they download: *Recommended*, *Without extras* and *Start small*. It also says about when you can write your first message. **See exactly what is loaded** lists every model. If a model has a license with conditions, the download stays blocked until you accept it. The chat comes first: when the set has a much smaller model that can chat, this one is loaded before the others and answers until the large one is there. **Start chatting** takes you to the chat while the rest loads in the background. The Models page and the model display above the chat show the progress. "Later" closes the screen.
3. **Chat.** Write in the field at the bottom and press Enter. The first answer takes longer, because the model has to load. On power, and if enough memory is free, Studio starts loading while you type; on a Mac it then also reads the chat so far.
   The start page of a new chat shows what else Studio can do: a picture, a video, a question about a document, talking, learning, a task in a folder, and more under **More options**. Below that you pick up your last chats.
4. **Make an image.** Switch to **Image** at the top of the sidebar, say in any language what you want to see and choose **Create image**. **Improve description** makes a more precise description out of your idea first, if you like.
5. **Make a video.** Switch to **Video**. Describe a short scene for a clip, or choose **Film from pictures**: that needs no model.

⌘K, or the magnifier at the top of the sidebar, opens the command search. It finds chats, images and earlier descriptions, and every function by its name or an everyday word: "backup", "translate", "dark", "night shift". While a chat is open, that includes everything in its menus: "rename", "pin", "think", "creative". Sections of the settings open right there. If nothing fits, it offers to look in the settings. `?` shows all keyboard shortcuts, and **Change shortcuts** there gives them other keys.

**Tour.** As long as Studio is empty, it offers once to show you around; the offer goes away when you start to write. The tour points at the real buttons in six steps: ask, attach, draw, note, workspace, settings. Do what the card says or choose **Next**; Esc ends it, and everything stays usable meanwhile. Start it again under Settings › **Help and overview**, in the list of shortcuts or with ⌘K.

**Stop:** quit the app with ⌘Q (on Windows and Linux, close its window), or press Ctrl+C in the terminal. If Studio is still working, the app asks first and says what becomes of it: images in the queue go on with the next start (one that was begun starts from the beginning), a video goes on after its last finished part, a download pauses. An answer, a tool of the workspace and a model file that is being copied stop for good. Only one Studio can use a data folder at a time.

## Chat

- **Answers:** **Think** lets the model think first; that is slower and often more thorough. **Short** ends the thinking after about 600 words, which can cost quality on hard questions; **Full** takes as long as it needs. A few models can only think in full; the line above the answer then says so. The chip next to it is the **Answer style**: Standard, Short, Explain or Learn, your own styles, and under **Precise or creative** how freely the model writes. An answer has room for about 16 pages of text, with thinking for more: 18 (**Short**) or 32 (**Full**), thinking included. If it ends early, or you pressed **Stop**, **Continue** goes on from there.
- **While you wait,** the line under your question says what happens: which picture or answer comes first, that the model loads, or how much of a long message it has read. If the model stops responding, Studio ends it, starts it again and answers by itself. If an answer breaks off or does not come, what is there stays, and below it stands why, with **Try again** or **Continue** and **Try another model**. If the disk is full, the answer stays on the page as **Not saved yet** and is saved as soon as there is space.
- **Two windows:** a chat that is open twice stays in step. If one window missed newer messages, a changed question or **Answer again** is refused there first; your text stays and the missing messages appear. If a chat is deleted in one window, the other one says so.
- **Another answer:** **Answer again** below the last answer writes a new one, with the thinking and the answer style of the question, not those the chips show now; to change them, edit the question. The answers before it are kept: the arrows below the answer (“2 of 2”) lead to up to ten of them, and **Use this answer** goes on with the one you see, but not while the current answer shows images. An answer with images or results of a program is kept whole: the arrows below the question lead back to it.
- **Change a question:** the pencil on your message. The chat goes on from there. The old question stays with everything that followed it: the arrows below the question (“2 of 2”) lead there and back, and you can go on writing in either. If the new answer breaks off, the old messages come back, and your changed question with the start of its answer waits above them to be used or discarded. A change you have started stays open when you look at another chat. To have both side by side, use **Branch from here**: it copies the chat up to that message into a new one.
- **Long chats:** ⋯ › **View** › **How full is this chat?** shows how much the model can still take in, for example "19% full, about 25 of 131 pages of text", what fills the chat (your messages, answers, documents, notes and more), and how fast the answers came. From three quarters on it stands in the header by itself. Before a chat is full, Studio summarizes its older part by itself: the chat model reads a short version from then on, and you keep every message. The card below that part shows the short version; correct it there or take it back with **Undo**. You can do it earlier with ⋯ › **Summarize** › **Summarize in this chat**, or for a part with **Summarize up to here** and **Summarize from here** in the ⋯ menu under an answer. **Go on in a new chat** in the same place starts a new one with the summary. If you open another chat meanwhile, you stay there and a note offers **Open**. Switch it off in Settings › **Small extras**; a full chat then takes no more messages, and you go on in a new one.
- **Write the next message already:** while an answer is running, Enter keeps your message for later. It goes out as soon as the answer is finished, and you can line up several, change or remove them. This works in a new chat too, while another chat is being answered. A message you are changing does not go out until you are done; Esc keeps the old text. **Send now** (⌘Enter, on Windows and Linux Ctrl+Enter) stops the running answer and sends yours at once. If you press Stop, the waiting messages wait too until you click **Go on sending**.
- **Ask something in between:** **+** › **Ask a side question …** or ⌘⇧Y. The model knows the chat, but question and answer are not kept in it. If a side question is still running in another chat, yours starts after it. From there you can go on in a chat of its own.
- **A long text of your own** is folded after you send it, so that you see the answer; **Show all** opens it.
- **Mark a passage** in the chat: **Quote** puts it into your message, **Ask about it** opens a side question, **Own chat** starts a new chat with it.
- **When the model needs a decision,** it can ask with buttons. A click answers; you can also write something else.
- **Let another model answer:** the round arrow under the last answer offers your other installed chat models, also after an error. It counts for this one answer.
- **Find and sort:** the search field in the sidebar searches titles, messages and attached documents; with several words it shows the places where they stand together first. The ⋯ menu of a chat pins, renames, moves, archives or deletes it; **Undo** brings a deleted one back at once, with the text you had not sent and the messages that were waiting. You also rename the open chat with a click on its title. A dot beside a title means an answer you have not seen yet. The ⋯ button next to the search field has **Bookmarks**, **Archived**, **Deleted chats** and **Bring in chats**. **Archived**, also at the end of the list, holds the chats you put away: nothing is deleted, the search still finds them, and a new message brings a chat back. **Archive older chats …** in there puts away everything nobody wrote in for 30 days to a year; it says how many first, leaves pinned chats alone and can be undone. **Deleted chats** shows what you deleted: read it, restore it, or delete it for good together with its images and documents.
- **Save and print:** ⋯ › **Export and share** in the header offers Word (.docx), Excel (.xlsx), PowerPoint (.pptx), copy, print or PDF, Markdown and HTML. Word, Excel, PowerPoint and HTML open beside the chat first; the arrow at the top saves the file. The page symbol **Open as document** under an answer does the same with this one answer, as Word, Excel or PowerPoint. That file holds only the answer itself, without names and dates, and below it the sources it names; it is named after the heading the answer starts with, or else after the chat. Word has real formulas and puts a table with many columns on a page of its own that lies on its side. In Excel, a table starts in the first column and amounts are numbers you can add up. Pictures are in Word, PowerPoint and HTML; Excel and Markdown only have their names. The HTML file is one page without scripts.
- **Make a presentation:** ask for one ("Make a presentation about our move, six slides"), then **Open as document** › **PowerPoint**. Each heading of the answer becomes a slide with its points, tables and charts; what you should say stands in the speaker notes. Text that does not fit goes on on the next slide. The slides are plain on purpose: choose a design in PowerPoint, Keynote or LibreOffice afterwards. Studio shows their text, not how they look.
- **Bring chats from other apps:** ⋯ next to the chat search › **Bring in chats**, or Settings › **Chats from other apps**. Ask ChatGPT or Claude for a copy of your data first (in their settings: *Export data*) and choose the .zip you get; chats saved as JSON or Markdown work too, also those you saved from Studio with **Export and share**. Studio lists every chat with its date, you choose, and only then they are saved. They keep their title and date, the search finds them, and you can write on. Pictures and files stay in the other app, only their names come along. The same file a second time doubles nothing; it only adds new messages to chats you have not continued here. If a later file lacks messages Studio already has, the earlier state goes to **Deleted chats**.
- **Temporary chat:** **Temporary** at the top of a new chat (on a phone in the ⋯ menu) starts one that is never written to the disk; only pictures and documents you attach are there meanwhile. All of it is gone when you delete the chat or quit Studio; **Keep this chat** saves it after all. It does not look into earlier chats by itself.
- **Edit an answer as a document:** ⋯ under an answer › **Edit as a document** opens it as it will look, and you write in it like in a word processor: heading, bold, italic, lists and tables have a button, and inside a table you add and delete rows and columns. **Plain text** shows the same text with its Markdown signs. Mark a passage and say what should change, and the chat model rewrites only that passage. You see the new version first, the differences on request, and decide. If numbers turn up that are not in your text, or a number or the only "not" of the passage is gone, Studio says so. The version before stays as an earlier answer.
- **Charts and diagrams:** ask for a chart, or let the model decide. Studio draws bars, lines, areas and pies from the numbers of the answer, and flowcharts and sequences from Mermaid code. **Table** and **Code** show what is behind it. Check the numbers: they come from the model. Exports contain the table instead of the picture; other Mermaid diagrams stay code.
- **Saved texts:** **+** › **Templates and skills** › **Saved texts** keeps a message you use often, with a short name if you like. Later a click puts it into the message field; from eight texts on there is a search, and the pencil beside a text changes it and its name. `/` and a few letters find one too.
- **Search in a chat:** ⌘F, or ⋯ › **Search in this chat**. Enter goes to the next hit, ⇧Enter back, Esc closes. Hits in closed parts such as the thinking are counted apart; **Open them** shows them.
- **From question to question:** ⌘⌥↑ and ⌘⌥↓ jump between your questions. The list symbol in the header shows all of them (⌘⇧G); a click goes there.
- **Bookmarks:** ⋯ under an answer › **Bookmark this answer** keeps it on the list **Bookmarks** (⋯ next to the chat search). A click there opens the chat at that answer.
- **Earlier questions:** ↑ in the empty message field brings back what you asked before, ↓ goes forward again. What you have started to write is never replaced.
- **Two chats side by side:** **Open beside** in the ⋯ menu of a chat in the sidebar, or ⋯ › **Open a chat beside this one …** in the header. The second chat follows along while it changes, and you can read and copy it. You always write on the left; **Switch sides** changes places, **Write here** brings the second one to the front. Esc closes it. In a small window it lies over the chat, on a phone it is not offered.
- **How much you see:** ⋯ › **View** in the header. **Answers only** leaves out thinking, sources and measurements, **All details** opens them, also what a research and connected programs did. ⌘⇧X goes from one to the next.
- **How to answer:** in the menu **Answer style**, **Short** gives the answer first, **Explain** says briefly why, and **Learn** asks you back and leaves a part to you. Each chat remembers its choice; Settings › **How the chat answers** has the one for new chats. **Own styles …** adds up to 20 of your own.
- **Next questions:** under the last answer Studio suggests up to three. A click puts one into the message field; you send it. They come only while nothing else is running, not on battery and not on a slow computer.
- **Where you left off:** if you open a chat with at least three questions after an hour or more, one sentence above the message field says where things stood. The × hides it until the next answer.
- **What am I missing?** in the ⋯ menu under an answer lets the chat model read question and answer again and name one important thing you may have overlooked, or say that nothing stands out. It is a hint, not a guarantee. The note is not part of the chat: the model does not see it later. In Settings › **Small extras** it can run after every longer answer; that takes time, so it is off.
- **Titles:** with the helper model, Studio writes a short title after the first answer. It never replaces a title you chose.

### Documents and images

Attach files with **+** › **Attach a file**, drag them onto the chat, or copy them in their folder and paste them into the message field. On a Mac you can also drop a file on Studio's icon in the Dock, or choose **Open With** › **Cloudfree Studio** in the Finder: it is attached to a new chat, and nothing is sent. Studio has to be open for this; Enterprise takes no files this way. Type `/` at the start of a message for commands and your saved texts.

Type `@` anywhere in a message to bring in a file from your [shared folders](#knowledge-from-your-folders) or an earlier chat. More letters search file names, paths and chat titles; arrow keys and Enter choose. A file is attached like any other document, also if Studio has not read the folder yet. An earlier chat goes along as a source for this one question (up to 3; of a long one, the parts that fit the question and the end). It stands above your question, and a click opens it. Temporary and deleted chats are not on the list.

| | Formats | Limits |
| --- | --- | --- |
| Documents | PDF, Word (.docx, .doc), Excel (.xlsx), PowerPoint (.pptx), LibreOffice (.odt, .ods, .odp), RTF, text (TXT, Markdown, LOG, subtitles), tables (CSV, TSV), data (JSON, XML, YAML, INI, TOML) and code (such as Python, JavaScript, Java, C#, SQL, HTML) | 25 MB per file, 5 per message. A document may be long: up to 500 pages or 2 million characters are searched for every question |
| Images | PNG, JPEG, WebP, HEIC | 40 MB per file, 4 per message; the model sees the latest 6 of a chat |

- **See a document as it is:** click it, before or after sending. It opens beside the chat, or over it if the window is small. Drag the edge to change the width; Esc closes it. **Text for the model** shows what the model got from it.
- The model gives page numbers such as "(p. 3)"; click one to see that page of the PDF, or that slide of a presentation.
- **Long documents:** the model cannot read more than about 60,000 characters (some 20 to 30 full pages) of a document at once, and 90,000 of all documents of a message. Of a longer one, Studio picks the parts that fit your question, from the whole document, and the card says which pages they were. Ask again about something else and Studio looks again: what it adds stands above that question. Name a page ("What does page 80 say?") and the model reads that one. "Summarize it" gives the model the beginning of every part, not every word; of a very long document, or of several at once, only of some pages, and the card says of how many. If you want each part read carefully, ask about one chapter after the other.
- Word files look close to Word, but not identical: lines and pages can break elsewhere, and pictures in formats only Office knows (EMF, WMF, TIFF) or far too large are missing. Text boxes lose their background color. Excel files show values, formats, table styles and merged cells, but no charts, pictures or conditional formatting, and very large ones only in part. Of a PowerPoint file you see the text of each slide with its tables, the numbers of its charts and the speaker notes, not the design and the pictures; the model gets the same. Tables and presentations of LibreOffice show in the same way; of a letter from LibreOffice, an old Word file (.doc) and an RTF file you see the text with its headings, lists and tables. Very large pictures in a PDF (over 75 million pixels) are left out. The panel says when something is missing; download the file to see everything.
- A Word file that unpacks to more than 120 MB, or is extremely long, is attached as text only. Studio does not keep the file then, so keep your own copy. A Word file with more than about 1,600 full pages is kept, but shows only its text.
- Studio keeps the file with the chat and removes it once the last chat that shows it is deleted for good. Documents you attached before Studio kept files open only as text.
- **Scanned PDFs** have no text at first. Click **Read the text now** in the red box: Studio recognizes the text page by page, attaches it with its page numbers and keeps the PDF itself. You can stop at any time. This works for up to 25 pages and 20 MB. On Windows and Linux it needs the model **PP-OCRv6**; if it is missing, the button names its size and downloads it first, after any download that is already running. Check important numbers against the PDF, because the recognition can misread. On Windows and Linux it has not been tried on a real PC yet.
- Tables, data and code are attached as the plain text of the file. An HTML page shows its source, not the page.
- Images need a chat model that understands them; the Models page marks these. Studio stores a copy of 1024 pixels without location data.

### Personas, notes, skills and the base instruction

Open them with ⋯ › **Personas, notes and skills** or in Settings.

- A **persona** has its own instruction, and says whether the model thinks first and how precise or creative it answers. All of that counts only in the chats with this persona; what you change there stays in that chat. Every other chat keeps your own settings.
- **Notes** go to the model with every answer. If you write "Remember that …", Studio asks before it saves the note. If another note says something else about the same thing, for example where you live, Studio shows it and asks: **Replace it** or **Keep both**. If there are several, tick the ones the new note replaces. A replaced note is not gone: the list of notes shows what stood there before, and **Bring back** returns it. The list also shows how old each note is; if two contradict each other, the model goes by the newer one, and in a project by the note of the project. When you say something lasting about yourself, the model may also suggest a note under its answer; it is saved only if you click **Remember**, and what you refuse does not come again in this chat. It suggests nothing once a document, passages from your folders or another chat is in the chat. Settings › **Small extras** › **Suggest notes** turns this off. A note can count in every chat or only in those of one [project](#projects); the list of notes shows which, and filters by project.
- A **skill** is a saved instruction for one kind of task, such as minutes of a meeting. The model sees only its name and when it applies, and fetches the instruction when your question calls for it; the answer then names the skill. To choose one yourself for your next message, open **+** › **Templates and skills** or type `/`, or click **Use now** beside it in the list; this works for one that is switched off too. Up to 30 skills. How reliably a model fetches the right one depends on the model.
  - **Templates** hold ten finished ones, such as answering an e-mail, checking a contract or comparing offers. **Add** puts one into your list, and you can change it there.
  - **From a file:** drop a `SKILL.md`, a text file or a .zip with several skills onto the field, or choose it. You read each one before you save it, and it waits switched off in the list unless you tick **Switch them on right away**; scripts and other files in the archive are not used. The arrow beside a skill writes a file with its name, **Save all as a file** one .zip, both in the same form, so other people and other AI apps can use them.
  - **From a chat:** ⋯ › **Make a skill from this chat**. The chat model writes down how you got to the result and what you corrected; you check the text and save it.
  - The list says how often each skill was used and when last, and marks what you have not used for 30 days. **Order** sorts by it. The counts stay on this computer and leave out temporary chats.
- The **base instruction** comes before every chat. **Insert default** puts Studio's version in the field; nothing changes until you save.

### Dictation and reading aloud

The microphone next to the **+** records up to 10 minutes and shows the time (⌘⇧E). If it is blocked, Studio names the place where you allow it: the settings of the browser, or in the ready-made apps those of the system. Click it again to insert the text, or press Esc to discard it. Studio writes a long recording down in parts, some of them while you still speak. If one part fails, the text before it is in the field and the rest stays for **Try again**. While you record, the paper plane next to the time turns on **Send right after dictating**: the message goes out as soon as it is written, if it has at least three words. The same switch is in Settings › **Small extras**. A recording also stops when you go to another page or open a window over it. What you said is still written, into the text where you started. The recording is not stored. Whisper sometimes writes "Thank you." when it hears only noise; Studio leaves that out if there is no voice in the recording. This needs a Whisper model from the Models page: on a PC, Whisper Small, or Whisper Turbo for a strong processor. Without one the microphone is there too, and a click offers to choose a model. Dictation on a PC is not yet tested on real hardware. The speaker symbol under an answer reads it aloud, without the numbers of its sources; **Read new answers aloud** in the menu **Answer style** does it with each new one. Studio takes the voice you installed on the Models page, the same one as in a spoken conversation, or else a voice of your system. If there is none, a click offers to get one.

### Talk with the chat model

The symbol with the sound waves next to the microphone starts a spoken conversation (⌘⇧L); it is also under **+** and among the commands (`/`), on a phone-sized window mostly only there. Speak, and pause when you are done: Studio writes down what you said, sends it as a normal message, reads the answer aloud sentence by sentence and listens again. The large display says what is happening: Listening, Understanding, Thinking or Speaking.

- **Interrupt:** just speak, press the space bar or use **Interrupt**. If Studio hears its own loudspeaker, it says so; then use the key, use headphones, or turn off **Interrupt by speaking** under **Voice**.
- **End:** **End conversation** or Esc. It also ends after half a minute of silence, when nothing was understood three times, when you open another chat or page, and when the window is no longer visible. The microphone is off then.
- **Answers are short** while you talk, because a list or a table is hard to listen to. Studio asks the model for that with each spoken message. Code and tables are in the chat, not read aloud.
- **What it needs:** a chat model, a Whisper model and a voice. Without a Piper voice from the Models page Studio uses a voice of your system. What is missing is named there, with a button to the Models page. Under **Voice** you choose voice and speed.

Everything you said and every answer is in the chat as usual, the sound is not stored. In a temporary chat nothing reaches the disk.

### Images from the chat

Ask for a picture, for example "Paint me the workshop at night". The model orders the image, and a card shows the job and then the picture. At most 4 images per answer are ordered. If there is no image model yet, the card says so and leads to the models; the image waits as a suggestion until you have one. If an image fails, **Try again** on the card makes it once more in the same place. If the queue is paused, **Resume** on the card lets it go on. If a photo, a document or something from your folders is in the chat, the card is only a suggestion until you click **Order image**. Settings › **How the chat answers** › **Images in the chat** turns this off.

## Knowledge from your folders

Studio can look up answers in folders you choose.

1. Install **Qwen3 Embedding** on the Models page.
2. Open Settings › **Knowledge** › **Add folder …**. You can choose folders in your home folder and on [another drive](#folders-on-another-drive), not hidden ones and nothing inside Studio's own folder.
3. Studio reads the folder right away and shows how far it is, for example "12 of 20 files read". An answer or an image goes first. Files that are added or changed later are read by themselves while nothing else runs and the computer is on power, or at once with **Read now**.
4. Turn on **Knowledge** below the chat field and ask. The answer names its sources with numbers in the text (1, 2 and so on); a click shows the passage, and **View document** opens the file beside the chat at that place. A copied answer and its files carry the same numbers and list the sources below. **Knowledge collection** limits the search to some folders. A [project](#projects) can have its own folders.

It reads PDF, Word, Excel, PowerPoint, LibreOffice, RTF, tables (CSV), TXT and Markdown. Old Excel and PowerPoint files (.xls, .ppt) and files from Pages, Numbers and Keynote it cannot read; the settings say how many of them lie in a folder and what to save them as. Limits: 20 folders with 5,000 files each, 25 MB per file (text files 5 MB), and one million sections in all, more than 100,000 ordinary notes. The settings show how many files were skipped or could not be read, and why. Scanned PDFs are read with the text recognition, up to 25 pages and 20 MB each; on Windows and Linux the settings offer its download once a scan lies in one of your folders. It can misread, so check important numbers. **Try a question** shows what the model would get.

Studio never changes your files and never downloads files that are only in the cloud, such as iCloud or OneDrive. An answer uses at most six passages, so knowledge suits questions about details, not "summarize the whole folder". For one particular file, type `@` instead (see [Documents and images](#documents-and-images)). In the Enterprise mode, folders cannot be shared.

### Folders on another drive

A folder may also lie on a second or an external drive or on a stick. If one is connected, the window for choosing a folder shows it beside **Home folder**. Open the drive and choose a folder on it. A whole drive cannot be shared, nor can system folders, the folders of other people, or a network drive (NAS): Studio only uses drives that are connected to the computer itself. The same goes for the folders of schedules and of the agent.

- **You unplug the drive:** the folder stays in the list and says which drive is missing. What Studio has already read can still be found; to open a file, connect the drive again. Studio goes on by itself then, also if Windows gives the drive another letter.
- **You moved or renamed the folder:** choose **Choose the new place …** at the folder. Studio keeps what it has read and only reads what is new.

### Research thoroughly

For a question that one search does not answer, choose **Research thoroughly**, on the start page of a new chat under **More options** or with **+** › **Bring in something of yours**. It counts for the next question:

1. The chat model plans up to four searches; your question itself is searched as well.
2. Studio searches the folders for each, and the model notes what they say and what is still open.
3. What is open is searched again, for at most three rounds. Then the model writes the answer from its notes and up to 16 passages, with the same numbered sources.

A card under your question shows each step. It takes several runs of the chat model, so count on minutes, on a slow computer on many. **Stop** works at any time; what was found stays, and **Write the report from this** goes on from there. Afterwards one line shows how much was searched; click it for the searches, the notes and what stayed open. Only your folders are searched, nothing on the internet.

### Earlier chats

Ask "What had we decided about the invoices?", and Studio looks through your other chats and gives the model up to five fitting passages. **+** › **Bring in something of yours** › **Search earlier chats** turns this on for every question in the chat. The passages stand above your question; a click opens the chat they come from. It needs no extra model. It finds words, not meanings: name the subject the way you wrote it then. Deleted and temporary chats are not searched. To bring in one particular chat, type `@` and choose it.

## Images

### Make an image

- Say what you want to see and choose **Create image**. The line below the field says which model draws and how long it takes. There is no choice of quality: Studio 3.0 removed the former **Final**, because the fast model gives the better pictures. Your older finals stay in the gallery.
- **Improve description** turns your idea into a more precise description in English, because image models understand that best. **Back to my own words** undoes it.
- **+** adds something of yours. **Photo:** your own picture as a starting image or as a reference for people, clothing and mood. Up to 100 megapixels; Studio keeps a copy without location data and removes it later. **Characters:** create one with a name, a description, a photo and a fixed start number. `@Mia` in a description brings them all along; you can also type `@` yourself. Characters look similar, not identical. At most two per image. On Windows, Linux and a Mac with an Intel processor, not every image model can go by a photo, Z-Image Turbo for example cannot: if another installed model can, it makes these pictures, and Studio says which one and how long it takes; otherwise Studio says that the photo is left out and names a model that can. A picture made without the photo says so in the viewer.
- **Format:** ten formats from square to 21:9.
- **Style:** how it should look, for example like a watercolor or on 35mm film. Studio adds the style in English to your description.
- **1 image** or **4 images:** four different pictures of the same description, to choose from.
- **More settings** has two things that few people need: which image model draws, and the **start number** (other programs call it seed). The same number, description, format and model give the same picture again. Leave it empty for a new one each time.
- The up arrow in an empty field brings back earlier descriptions.

On a Mac you can also choose an installed FLUX.1 Schnell, FLUX.2 Klein or Z-Image Turbo there, for a description of up to 3,000 characters without a photo. With a photo attached, these models are not offered.

### Look at and change an image

Click an image to open the viewer. The ⋯ button on a picture in the gallery has the same actions, without opening it.

| Action | What it does |
| --- | --- |
| **Change this picture** | an instruction such as "Change the sign so it reads …". With **Only in one area** you paint the spot; the rest stays as it was. **Show more around it** shrinks the picture to 75 % and paints the space around it. What you wrote and painted stays with the picture until you send it |
| More like this | four new pictures with the same description, project and own photo. Studio keeps its copy of a photo for about a day; after that they start from the picture |
| Make a video from it | opens a new video with the picture as its first image |
| Image editor | layers, masks, text and more, see [below](#image-editor) |
| Talk about it in the chat, Suggest a better description | sends the image to a chat; needs a model that understands images |
| Enlarge | 2× or 4× larger, without new content |
| Download | PNG with description and start number, or without any metadata. For several pictures at once see [Gallery](#gallery) |

Changing works well for lettering and single objects, poorly for light and time of day. Pictures of any size can be changed, also cut or enlarged ones: when only one area changes, the picture keeps its size; a large picture that changes as a whole or gets more around it becomes smaller, and you can enlarge it again. On a PC, an image model may only be able to change one area. If another installed model can change the whole picture, Studio uses it for this one change; otherwise the panel offers one to download. **All details** at the end has size, model, start number and time.

### Gallery

Search finds your descriptions, image numbers such as B-0012, characters and the descriptions Studio wrote. With the helper model, Studio describes images while idle (Settings › Knowledge › **Describe images**). On a PC the helper is the chat model Qwen3.5 4B (GGUF); it is not yet tested on real PC hardware.

⌘-click selects several images, ⇧-click a range, and ⌘A or **Select all** every image that the gallery shows at the moment: all of them, or what the search, the stars or the project leave. The bar that appears then moves them to a project or to the Trash, marks them as favorites, saves up to 2,000 of them together as a ZIP (**Download**), or opens a new film with them (**Make a film from them**).

Give a picture one to five **stars** in the viewer. They stand on the picture in the gallery, and the star beside the search shows only pictures with, for example, four stars or more.

A deleted image goes to Studio's **Trash** with **Undo**. There you restore it, or take it out of Studio: the trash button on a picture takes out this one, **Empty the trash** all of them. Studio asks first and says how many pictures and how much space it is. They then lie in the Trash of your Mac or computer or in the Recycle Bin of Windows, in a folder named "Images from Cloudfree Studio", and are deleted only when you empty that one too. If the drive has no Trash, Studio names the folder they are in instead. By themselves, images leave the Trash only if you set a deadline in the settings.

### Queue

Jobs run one after another. Drag them to change the order, or **Pause** the queue: the running job finishes. The × takes a waiting image out, **Cancel all** every waiting one after a question, and **Undo** puts them back in their places; a night shift then goes on, too. The times follow what the last pictures of the chosen image model really took. The moon symbol means **Create later**: on power, when nothing else waits, with a pause to cool down. Images that failed for the same reason share one card with their descriptions; **Try all again** makes all of them once more. While an image renders, the chat model is not loaded; your message waits and starts afterwards.

## Storyboards

A storyboard turns a story into a series of images: for a picture book, a comic, a set of instructions or as the plan for a film.

1. In image mode choose **New storyboard** and tell the story (up to 6,000 characters), or click an example. Choose how many images (2 to 12), a format and a style, then **Plan the scenes**.
2. The chat model splits the story into scenes. Read them and change titles, descriptions, captions and the order. Nothing is drawn yet.
3. **Make 6 images** draws every scene. **Images** shows them side by side; the round arrow under an image makes a new one of the same scene. If you change what a scene shows after its image was made, Studio marks it and offers to make the image again.
4. When all are done, **Make a film from them** opens a film with them in this order. **Print or save as PDF …** makes a book of them, with one image, its title and its caption on each page; in the window that opens, choose a printer or PDF.

**Keep the images similar to each other** under **More settings** starts all images from the same number, so they look like one series. The sidebar shows the newest 12 storyboards, **Show all** the older ones too, and ⌘K finds each by its title.

## Projects

A project keeps chats, images and an image style together. Choose or create one at the top of the sidebar. What you write under **What the chat model should know** goes into every chat of the project; the style, under **Image style and folders** in the same window, goes into every image prompt. Existing chats and images can be moved with their menus. If you delete a project, its chats and images stay.

- **Folders of this project**, also under **Image style and folders**: choose some of your shared folders, and a question with **Knowledge** in the chats of this project searches only these. The message field names them. **Knowledge is on from the start** switches it on in every chat of the project; you can still switch it off in a chat. A folder that is no longer shared is marked.
- **Notes of this project:** a note you save in one of its chats counts only there, unless you choose **In every chat** on the card. If you delete the project, Studio asks what happens to its notes: they count in every chat from then on, or they go too.

## Night shift

Your computer makes many images while you sleep, and in the morning you choose the best ones. Choose **Plan a night shift** in image mode, write down up to 8 ideas with up to 12 images each, at most 48 in all, then **Plan for tonight** or **Start now**. The images run on power, after your own jobs. If your chat model understands images, it can also rate each one from 1 to 10 and pick out up to three. The points are the model's opinion, not a measurement. If too little memory is free for the chat model for ten minutes, the night shift ends without the rating and says so; the images are there, and you choose yourself. The sidebar shows the newest five, **Show all** the older ones too, and ⌘K finds them.

Keep the computer on power. A MacBook with a closed lid goes to sleep.

## Videos

Switch to **Video** at the top of the sidebar (⌘3). Everything you make here is ordered and then made in the background: go on chatting or close the page, a note tells you when it is ready. Studio itself has to stay open.

**A short clip.** Describe what should move, or choose **First picture** and start from one of your pictures. **Improve** turns your words into a full description in English, which video models understand best; **Back to my words** undoes it. Choose the format and the length, then **Create video**. The line below says about how long it takes. Before your first clip that is a rough estimate, afterwards Studio goes by what your computer really needed. If a clip will take an hour or more, it says so and what makes it faster.

- A clip needs a video model. Without one, the page offers the one that suits your computer and its size. **Wan 2.2** takes a first picture, **Wan 2.1** only text.
- On a Mac the first picture is the template for the whole clip: it moves only a little, and colors can change slightly. A clip from text alone moves more. On other computers the clip begins with the picture itself.
- Clips of more than about two seconds are made in parts, each from the last picture of the one before. That takes longer, and movement can change at the joints. Studio keeps every finished part: if you stop such a clip, **Try again** goes on from there, and after a restart it goes on by itself. If a part fails, the finished ones become a shorter clip, and **Make the missing parts** makes the rest. On a Mac there is little movement after the first part: several short scenes look livelier. Join them in the [timeline](#timeline) and let them overlap for a soft transition.
- Clips take long: count in minutes on a fast computer and in hours without a graphics card. They wait for each other and for pictures. Keep the computer on power.
- **More settings** has the model, the **Freedom** from the first picture (on a Mac) and the start number. The same number with the same description gives the same clip.

**A film from pictures.** Choose up to 60 pictures from your gallery or this computer, put them in order by dragging or with the arrows, and choose how long each one stays. Studio adds slow camera movement, soft transitions and, if you like, a song that ends softly: from a file, or music and speech you made in the workspace, with **Use for a film from pictures**. No model is needed. A film of 20 seconds takes a minute or two, one of 10 minutes, the longest possible, about an hour on a slow computer.

**Your videos** stand by day. A click plays one. In the player and in the ⋯ menu of each video:

| Action | What it does |
| --- | --- |
| Continue this video | a second clip that begins with its last picture, with its description in the field to change |
| Join into one video | makes one video of a clip and the ones it goes on from |
| Change and make again | brings description, pictures and settings back into the field, also the start number |
| Another version | the same once more with another start number |
| Cut or add sound | opens it in the [timeline](#timeline) |
| Save as a file | an MP4 on your computer |
| Rename | also by a click on the name in the player |
| Select | choose several videos, to cut them together, add them to the favorites or delete them in one go; a click with ⌘ (Ctrl on Windows and Linux) does the same. ⌘A chooses all, ⌫ deletes them, Esc ends the choice |
| Delete | into the trash of the video area; **Undo** brings it back |

**Search videos** looks through names and descriptions, and so does ⌘K. **Stop** ends a running order. If one did not work, it says why, and **Try again** starts it once more. If the memory was not enough, **Try smaller** chooses a smaller format or a shorter length. One click removes everything that failed or was stopped. **Remove for good** and **Empty the trash** move the files to the Trash of your computer; the trash can also [empty itself](#settings). **Add your own video** takes an MP4 or WebM file with up to 1 GB into the list, so that you can go on from it or cut it.

The words of a new video are kept until you send them. The pictures and the song of a film are not, so the browser asks before they are lost. Videos are part of a [backup](#backup).

## Workspace

**Workspace** in the sidebar opens a window with everything you can do beside chat and pictures. It starts with **What would you like to do?**: each tool is one click away. ⌘K finds every tool by its name, too. Switch the areas with Alt+1 to Alt+7 (⌥ on a Mac). In a browser, the back button closes the workspace, and a reload or a bookmark opens it at the tool you were using.

| Area | Tools |
| --- | --- |
| Overview | all tools at a glance |
| Workflows | work through a text, reach a goal, change several files, run on a schedule, workflow with branches |
| Audio and music | read a text aloud, recording to text, talk with the model, compose music, separate voice and music |
| Image and video | new clip (leads to **Video**), edit a picture, rework a picture or clip, compare settings, other models and styles |
| Timeline | cut a film |
| Texts and code | agent for a folder, compare two texts, edit code |
| Learn | a quiz, flash cards or a summary to listen to from your own documents |

In an area you choose the tool on the left (above the form in a narrow window) and see only that one. **No model yet** in the list means that the tool first needs a download; its page has the button for it. What most people never need is folded under **More settings**; while it is closed, the line says what you changed there. The button at the end starts the tool. While it cannot start, the reason stands beside it.

The five workflow tools share one text; every other tool has its own. You can type or dictate a text, or bring in one or several files with **Insert files** or by dropping them on the field: text, Word, Excel, PowerPoint, LibreOffice and PDF files, pictures with text in them, recordings. Studio names each file it cannot take. Text files may be stored as UTF-8, as UTF-16 or like those of older Windows programs; Studio says when it had to guess. **Clear** can be undone.

Fields with a dashed frame take a file: use the button or drop the file on the field. The name of the chosen file stands beside the button, and **Remove** lets go of it.

**View** at the top right arranges the window: the text on the left, on the right or above, and the whole width of the screen; Studio remembers it. There you also save such a view with its tool under **My layouts**. The question mark or F1 opens the help beside the tool you are using. Some tools can be detached or opened in a window of their own (in the Mac app up to four; the app for Windows and Linux opens no further windows, there you detach them). A tool in its own window stays when you close the workspace, so it can stand beside the chat, and what runs there goes on. The button at its top brings it back into the workspace.

Texts, compositions, workflows, prompts and layouts are saved with your Studio data. This includes text you have not sent or saved yet: the message in each chat, the text fields of the workspace, the song form, the story of a new storyboard and the prompts of a new night shift. Files attached to an unsent or waiting message, the reason why an answer failed and the layers of the image editor are kept too, and so are the last results of **Work through a text**, **Reach a goal**, **Compare two texts** and **Workflow with branches**. **Pictures, sound and clips you make here are not, until you save them**, add them to the gallery or save a project; the same goes for layers on such a result. A finished video that did not reach the window is listed under **Image and video** the next time. **Keep in Videos** at a finished video puts it into your list of videos; a film of the timeline goes there by itself. A new result replaces the layers on the last one, and Studio asks first. The image editor of a result cannot be opened while something runs, and it closes when you move its tool to another window; the layers stay. The Mac app asks before it quits with unsaved work, an open form or an edit you have not saved.

While something runs, the bar at the top says what it does and has the button **Stop**. Afterwards **Go to the result** leads to it; a result stands at the tool that made it. In a tool with a window of its own, Esc puts it back.

Under every text the model wrote stand **Copy**, **Save** (as a Word document, or as text without the signs of formatting) and **Go on in the chat**: that opens a new chat with the result as a quote, and you write your question below it. **Use as input** puts it into the text field; what stood there can come back with **Undo**.

If one tool of the workspace breaks, it says so and offers **Start again**. The other tools go on.

### Texts and code

- **Agent for a folder** reads a folder of your computer and changes files there, see [below](#agent-for-a-folder).
- **Compare two texts** shows added, removed and changed lines, and within them the changed words (in very long changed passages only the lines). It needs no model and takes up to 2 MB per text, also from a PDF, a Word, Excel (.xlsx), PowerPoint (.pptx) or LibreOffice file or a picture. The text of a document comes in with one sentence per line, so a contract that only breaks its lines elsewhere shows no differences; the page numbers of a PDF are left out. The model can explain the differences if you ask.
- **Edit code** opens up to 12 files with up to 300,000 characters each. Describe a change; the model writes only the places that change, and you see the difference before anything happens. In a long file it works through one part after the other. **Undo the last accepted proposal** works until you type in the file yourself. Only **Save file** writes to the disk. Files have to be UTF-8 text; line ends stay as they were.
  - **Single places:** untick a change you do not want, then choose **Take the ticked changes**.
  - **Comments:** click a line of the difference (or go there with the arrow keys and press Enter) and write what should be different. **Send comments** lets the model change its proposal.
  - **Earlier states** lists every accepted change. Studio first shows what going back would change, and the state of now stays in the list too. The list is gone when you reload the page or quit.
  - **Preview** shows an .html file without its scripts. **Run** shows it with its scripts, with the .css and .js files that are open beside it. Not in Enterprise. See [Running a page](#running-a-page).
- **Text from pictures and scanned PDFs:** bring them into a text field like any other file. Studio reads pictures and unlocked PDFs of up to 25 pages and 20 MB. On Windows and Linux it needs the model **PP-OCRv6** from Models and works on the processor, so many scanned pages take a while. That model writes German umlauts, but no low opening quotation mark („), and it can mix up the lines of pages with several columns.

#### Agent for a folder

The agent lists, searches and reads the files of one folder and proposes changes. It reads texts, Word, Excel, PowerPoint, LibreOffice and PDF files; it can change and write only text files. You find it at the top of **Texts and code**, or with ⌘K and "agent". It is not available in Enterprise.

1. **Choose a folder** in your home folder or on another drive. The same rules apply as for a [knowledge folder](#folders-on-another-drive). The agent sees nothing outside it. Below the folder you see how many files it can change, how many it can only read, and which ones it cannot read.
2. Say **what the agent should do**. The buttons below the field are ideas to start with.
3. Choose **what it may do**:

| Choice | What happens |
| --- | --- |
| Only read | it reads and writes a report; no file changes |
| Ask me first | every change waits for your click (this is the default) |
| Change this folder | it writes at once, only in this folder; you can go back to every earlier state |

4. **Start.** The agent first only reads and shows a **plan**. You can change its text, start it or discard it. For a small task, switch off **Show me the plan first**.
5. While it works you see its list of **tasks** and what it does right now. You can stop it, or tell it something; it reads that with its next step, also while it checks the goal: then it goes on with what you said. In the end a task has a tick only if the agent worked on it or the check found it done; otherwise it says **Not checked separately**. It goes on when you close the workspace or reload the page, and Studio says when it is done.
6. Look at the **changes**. You accept or reject each file, single places or all at once, and you can comment lines, as in the code area. Deleting a file means moving it to the Trash. If the agent changes a proposal after you looked at it, Studio says so, and **Accept all** leaves it out until you open it again. Signs that nobody sees or that turn the direction of the text are written out, for example as `\u200b`.
7. At the end a **check with a fresh view** says whether the goal is reached, and why. If not, the agent goes on for as many **rounds** as you chose (up to 6). After 60 steps it stops in any case. Then it says what is missing, and you can let it **go on**.

Before it writes, Studio checks that the file is still the one the agent read. If you or another program changed it in the meantime, nothing is written and the proposal is out of date. The encoding and the line ends of a file stay as they are, and so do its rights, its tags and the date it was created.

**Word, Excel, PowerPoint, LibreOffice and PDF files** are only read, by their text. The agent can give them another name or move them to the Trash, but it never writes into one: a new version of a text goes into a new text file. To get changed letters back as Word files, use [Change several files](#change-several-files).

**Not read** are hidden files, files that look like passwords or keys (such as `.env`, `*.pem`, `id_rsa`), pictures, films and other files without text, scans, files with a password, text files larger than 2 MB and documents larger than 25 MB, links, files whose name cannot be read, and files that lie only in the cloud. The list under the run names them, and a search says how many files it could not look into. The agent has no terminal, starts no programs and has no network. A text in one of the files cannot change what it may do.

**Every step** shows what the agent did, what came out, how long it took and about how many words; you can save it as Markdown. The last 20 runs stay under **Earlier runs** until you delete them.

**Earlier states** keeps a copy of each file from before the change: up to 200 states and 300 MB, then the oldest go. A file over 20 MB has no copy; its old version goes to the Trash. Going back first shows the differences. A file that somebody else changed since stays as it is unless you tick it. Runs and copies are not in a backup of Studio, because they are about files outside of it.

A small chat model can lose the thread. Then give it a smaller task, or choose a larger model.

#### Running a page

An HTML block in the chat and an .html file in the code area can **run**. The page works with its buttons and scripts, but in a sealed frame: no internet, no access to Studio or your files, and nothing it stores is kept. Still, type no passwords into such a page. Pictures, scripts and fonts from the internet are missing; Studio says which. If the page reports an error, Studio shows it; in the code area **Ask the model to fix it** puts it into the task field. Some browsers, Safari and the Mac app among them, say only that there was an error, not which. Most endless loops are stopped after a few seconds; Studio keeps saying so until the page starts again. **Close** ends everything at once. If a page loads itself again, Studio starts it anew and says so. If the code changes while a page runs, the old page goes on until you click **Start again**. Only **Run** and **Start again** start scripts, because a model wrote them; the preview never does. Not in Enterprise.

### Learn

Choose documents (PDF, Word, Excel, PowerPoint, LibreOffice, text) or paste a text of up to 97,000 characters, then choose what the chat model makes of it:

- **Quiz:** up to ten questions with four answers each. After each answer you see the right one and the reason from the text. At the end you can practice the wrong ones again.
- **Flash cards:** up to twenty. A card you did not know comes back later in the same round.
- Studio remembers your last score and what you did not know. The next time you can practice **only the hard ones**; what you know at the first try is no longer hard.
- Is a question or card wrong? The pencil changes it, the bin takes it out (with **Undo**). If you leave with changes you have not saved, Studio asks first. **Save** below it gives you a sheet to print: first the questions, then the answers.
- **Summary to listen to:** about 300 to 500 words. Listen with a voice of your system, or open the text in **Audio and music** to save it as an audio file.

The chat model writes all of it and can be wrong, so compare with your material. Studio keeps up to 40 of these with your data; the documents are not kept.

## Workflows, schedules and the agent

### Work through a text

Say what should happen with the text, one instruction for each step, up to 12. The buttons below the list are ideas to begin with; pasted lines become steps of their own. Each step works with the result of the step before. **Run steps** starts them. If a result hits the length limit, **Continue the answer** goes on.

- **Save for next time** keeps the steps under a name.
- **Run only sometimes** in the menu of a step (three dots) gives it a condition: it runs only if the text contains a word, or only if it does not. Otherwise the step is skipped, and the next one works with the unchanged text.

Under **More settings**, also for the other workflow tools as far as they can use it:

- the **response style** and **Search shared knowledge folders**
- **Model for steps and agent:** the active one, automatic, fast or by quality. "Fast" uses your last measurements if at least two models have some, otherwise the smaller model. Your chat model stays the chosen one.
- **Let several models do it** runs the same steps with each of them and shows the results side by side.

### Change several files

One instruction for up to ten text, Word, LibreOffice or PDF files with up to 100,000 characters each. Choose the files, say what should happen, then start. The response style and the model are under **More settings**; the knowledge folders are not searched here. A file that cannot be read is named with the reason, the others go on.

Each result shows what changed, and you can edit it by hand. Save it alone, or all of them together as a ZIP. The new file is called after the old one, for example "Letter (changed).docx"; the originals stay as they are. From Word, LibreOffice and PDF Studio takes only the text, so the new Word file has no pictures, headers or layout of the old one. A text file stays the kind it was, with its line ends and its encoding, unless you choose another one under **Save as**.

### Workflow with branches

It has up to 16 steps. A step can be a model instruction, a team review, a template, or a fixed operation: remove duplicate lines, sort lines, merge. Each box on the map shows the beginning of its instruction, and the arrows show which way the text goes. Under **Connections and conditions** you tick the earlier steps it should read, or you connect them on the map. A step without a connection reads the text. There you also say when it runs, for example only if the text contains the word "invoice", and how often in a row. A template comes out as you write it: `{{input}}` stands for the text the step works with, `{{source}}` for your text from the beginning, `{{iteration}}` for the number of the round and `{{1}}` for the result of step 1. You can use the number of every earlier step, also of one that is not connected to the template.

- **Import steps** takes over the steps of **Work through a text**. A step with a condition gets a second one beside it, which hands the text on when the first is skipped.
- **Team review** lets the model plan, write, check and revise. Each role can use another chat model.
- **Save and open again** keeps it under a name in a list; the same name replaces the old one, and **Undo** brings that back. A click on a name shows the saved workflow in words, with **Open**. You can also save it as a file and open that again.
- Sorting follows the alphabet: "Äpfel" stands beside "Apfelsaft", capital or not. Merged texts get an empty line between them. What a fixed operation or a template makes of your own text keeps every line and sign as you typed it, on the page and in the file.
- A step can end in a proposal for narration, a video or an image. You confirm each one.
- **Describe what should happen** lets the chat model draft the steps. The draft only appears in the editor: check it, change it, then run it. The graph you had before can come back.

### Schedules

Under **Run on a schedule** a workflow runs at an interval (15 minutes to a week), at a time of day on the days you choose, once at a date and time, or for each new file in a folder. Say what it works with, enter the steps or take your workflow with branches, give it a name and a time, and choose **Schedule it**. The schedule then stands at the top of the page, with its results.

- **What it works with** is a fixed text, or **Files, read each time**: one file or all files of a folder, as they are when it runs. So you can have an overview of the open points in your notes every Monday. Of a folder it takes the newest files first, up to 50 files and 50,000 characters, and the result names what it read, what it could not read and how many did not fit. It does not look into subfolders. If it saves its results in the same folder, it leaves them out the next time, unless you changed one. Every run knows the date of the day.
- **Change** on a schedule opens all of its details: text, steps, workflow, files, time, model and folders. The results so far stay. If it is running, that run stops when you save. If the schedule was removed in another window meanwhile, what you typed stays, and you can save it as a new schedule.
- A schedule keeps the model that **More settings** showed when you saved it; otherwise it uses the one that is chosen in the chat then.

- Studio has to be open and on power. If it is busy, a run waits until it is free, but no longer than about 15 minutes: then it is next, after the answer, the picture or the part of a clip that is being made. Nothing is interrupted, and between two schedules at least one waiting picture or clip has its turn. If a run has to wait, the reason is shown.
- The time of your computer counts, also after the clocks change. If Studio was closed at that time, it makes up for the run once and says so. An entry for one time switches itself off afterwards.
- **Run now** starts a schedule by hand, also a paused one. Its regular time stays the same.
- **Notify me when a result is there** shows a system notification with the name of the workflow while Studio is not in front. A click opens the result. The app for Windows and Linux shows no notifications.
- **Save each result as a file** adds a new Markdown, text or Word file to a folder you choose, with the date in its name. Nothing is overwritten. If the folder is gone, its drive is not connected or full, the entry says so and the result stays in the list.
- **When a new file arrives**, Studio takes its text as the input. It looks about once a minute, waits until nobody writes to the file any more, and uses each file once. If several arrive together, they run one after the other, and the schedule says how many still wait. Files that were there before do not count, and neither do subfolders. Files that arrive while the schedule is paused run after you resume it. The file itself is never changed. The list keeps the last 20 results; save them as files if you need all of them.
- A schedule uses the text and steps you approved, up to 50,000 characters. What you change later in the fields of the page does not affect it; only **Change** does.
- If a run fails because Studio was busy or was closed, it tries again after 1, 5 and 15 minutes.
- A schedule that waits because of the battery starts soon after you connect the power adapter.
- Up to 20 schedules, the last five results each, up to 40,000 characters per result. The last complete result stays, even if only failed or empty runs followed.
- A schedule can only work with text. It cannot order pictures or use a team review. In Enterprise it reads and writes no folders.

### Reach a goal

Give the agent a goal, for example "Find every line about delivery and summarize them". It works with the text in the field: it can count, search, calculate, check JSON, read a JSON field, remove duplicate lines and write, and search your shared folders if you allow it. At the end a check with a fresh view says whether the goal is reached. If not, the agent goes on, for as many rounds as you chose (up to 5) and at most 12 steps in all; then it says what is missing. The answer stands first; **How it got there** below it shows the steps in words. It plans with the first 10,000 characters of the input; searching and writing use all of it. It has no access to other files or the terminal. Exports, images, narration and video are only proposals until you approve them.

For files, use the [agent for a folder](#agent-for-a-folder) under **Texts and code**.

## Image editor

Open it from the viewer, under **Workspace › Image and video › Edit a picture** or from a result. You can use up to 12 layers; the first one sets the size. If a picture you add is larger, Studio offers to enlarge the picture area or to fit the picture in.

In the workspace, **Start a new picture** opens another photo and **Add as a layer** puts one on the picture you are at. What you had started is not lost: it waits with all its layers under **Earlier pictures**, where you go on with it or delete it. If the editor is open in two windows, the work of the other window goes there too instead of being overwritten.

- Move, scale, rotate and mirror layers; opacity, blend mode, brightness, contrast, saturation, warmth and tone curve.
- **Crop** lays a frame over the picture. Drag it or its handles with the mouse or a finger, or move them with the arrow keys (hold Shift for 10 pixels). Fixed shapes: square, 4:3, 16:9 and a photo of 10 × 15, across or upright. The four fields take exact numbers.
- Brush, eraser, clone stamp, text, soft masks as a rectangle or ellipse.
- Remove the background, or keep or erase a single object. On Windows and Linux this needs the model **BiRefNet lite** (115 MB), which the editor offers right there, and about 11 GB of free memory for a moment. An idle chat model makes room by itself; on a computer with 16 GB, close other large apps first. It finds one main subject; the numbers 1 to 8 then stand for its separate parts, the largest first. Objects that touch stay together.
- **Change layer with AI** sends the layer to an installed editing model such as FLUX.2 Klein. The result is a new layer.
- **Save PNG** makes one flat picture. **Save layers** keeps everything editable in a `.cloudfree` file.

A layer can have up to 18 megapixels, all layers together 64. A larger picture, up to 200 megapixels, is reduced, and Studio says so.

## Video and guided pictures

Everything in this section needs an installed model and, except for [Match lips to speech](#match-lips-to-speech), a Mac with Apple silicon or an x64 PC with Windows or Linux. A Mac with an Intel processor (macOS 26), Windows 11 on arm64 and Linux on arm64 can do it too, but a clip takes hours there. On a PC this part is not yet tested with the real models or on a real PC; a graphics card is strongly recommended. Open **Workspace › Image and video**. The simple way to a new clip is the area **Video**; **New clip** leads there.

**Clips take long.** Most models compute each picture of a clip on its own; a clip of ten seconds has several hundred. Always use **Test first frame** first, and keep the computer on power. On a low battery the job pauses and says so.

### Compare settings

Describe a picture and change at least one setting: steps, guidance, detail or noise reduction. **Make both pictures** makes one as the model recommends and one with your settings, with the same start number, in the normal queue. A click on one of the pictures shows it large; close it and you are back at the comparison. Your settings can also make up to four pictures on their own.

### Other models and styles

- Choose an installed image or video model or a style, describe the picture or clip, confirm the license and start. Under **More settings** two image models can be compared with the same description and start number.
- FLUX.2 Klein takes a source picture (up to 8 MB) and up to three references.
- **Image styles** (LoRA files) work with Qwen Image 2.1 on a Mac and with the image model in use on Windows and Linux. Up to four can be combined.

### A clip with every setting

The simple way is the area [Videos](#videos). Here you set every detail yourself. Under **Other models and styles**, choose **Wan 2.1** (text only) or **Wan 2.2** (text and an optional first picture). Clips have 17, 33 or 49 pictures in one of five sizes up to 832 × 512, so they last a few seconds at most. Prefer 832 × 512; smaller sizes can show blocks. In very short clips the small Wan 2.1 can add flecks in the last pictures: try another start number or cut the end. **Continue from this frame** uses a picture of the result as the start of the next clip.

### Change a picture or clip

Open **Rework a picture or clip** and choose what should happen: **Enlarge**, **Change the look**, **Keep the outline** or **Match the lips**. With **Keep the outline** you also say what stays the same: the **pose** of the people, the **lines** or the **depth**. If a model is missing, Studio offers it right there, with its size and everything it needs besides. Then choose a file, or one of your own videos with **From your videos**; Studio takes a model that fits, and you can choose another one. Enlarging starts with a size above the one of your file. Pictures can be PNG, JPEG or WebP, clips MP4, MOV or WebM with up to 250 MB, 10 minutes and 60 pictures a second.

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

1. Under **Rework a picture or clip**, choose **Match the lips** and a clip with a face from the front.
2. Pause where the face is visible, click **Find faces at this moment** and choose the face. You can add more moments, for example after a cut.
3. Keep the original voice or choose a recording. A long one is cut, a short one is filled with silence.
4. **Check where the faces are found** shows it without changing anything. Then transform the video.

Studio stops following a face at a cut, when two similar people cross, when another person takes the place of the chosen one, or when the face is gone for more than a second. These parts and those without speech stay unchanged, and a list names them. Two people with the same hair and nearly the same skin can still be mixed up: look at the result before you use it.

### Your own video models and styles

**Image style (LoRA):** open **Add your own style** at the end of **Other models and styles** and choose **Import an image style (LoRA file)**. The file can have up to 1 GB. Enter its license and the SHA-256 its publisher states.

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

Add clips and sound from this computer, take videos you have in Studio with **From your videos**, or send results here with **Add to timeline**. Limits: 12 clips with 250 MB each, a film of up to 10 minutes.

- Set start, end, position, volume, fades and balance; split a clip at the playhead. You can also drag both ends of a clip's bar.
- If you shorten or remove a video, the ones behind it move up, so no black gap is left. The arrows at a clip swap it with its neighbor. Changing the position yourself moves only that clip.
- The film ends with the last picture. A longer song fades out there; **Until the sound ends** keeps it going over a black picture.
- Overlap two clips for a crossfade or wipe. Keyframes change position, size and opacity over time.
- **Play preview** plays the whole film. ⌘Z takes back the last change.
- A result you send here counts as saved once the timeline has taken it. If you remove its clip again, save the result first.
- **Generate captions** needs Whisper Tiny from the Models page. Long sound is divided at quiet places, not in the middle of a word. You can edit them, open and save SRT or WebVTT files, and show them in the film.
- **Create the film** writes an MP4 in the background. You can go on working or close the page; the finished film stands in the place of the preview and in your list of [videos](#videos). It is as large as your largest video, up to 4K; **More settings** offers smaller sizes. Without a name of your own it is called after its first clip.
- **Save the project** writes a `.cfcut` file. It contains the complete original files, also the parts you cut away and their captions. Share the exported video, not the project.

## Audio and music

Install the models you need under **Models › Extras**.

- **Read a text aloud:** Piper voices read up to 4,000 characters and save a WAV file. There are voices for German, English, French, Italian, Spanish, Dutch and Portuguese. A system voice can only read aloud. The German voices read dates, times, amounts and common short forms in full ("am 14. Juni um 18:30 Uhr", "z. B."), and every voice pauses after each point of a list.
- **Recording to text:** up to 100 MB and 30 minutes. **Work with this text** takes the result to the workflows. With the model for speaker changes, turns are marked Voice 1, Voice 2 and so on. Check them: short replies, similar voices and people talking at the same time cause errors. If you write the same recording down again, its new text takes the place of the old one as soon as it is complete, unless you have changed the old one. With several recordings, each one begins with its file name, because the voices are counted anew.
- **Dictation:** if a recording could not be turned into text, it is kept: **Try again** or **Discard**.
- **Talk with the model:** speak, wait for the answer, speak again, without a chat. To keep the conversation, [talk in the chat](#talk-with-the-chat-model). It ends after 15 seconds of silence, ten answers, or if nothing was understood three times. It also ends when the window is hidden, and says so.
- **Separate voice and music:** a song of 1 second to 5 minutes, up to 100 MB. Expect small artifacts.

### Compose music

Describe how the music should sound. **Compose the piece** lets the chat model write notes, tempo and instruments, **Only write the melody** just the notes. You can also enter them yourself as MIDI numbers, for example `[60,64,67,0]`; 0 is a rest. Choose an instrument, tempo and rhythm. **Create preview and MIDI file** makes a WAV and a MIDI file. **Pitch and timing per note** sets the length of each note: 96 ticks are a quarter note. You can also insert and delete notes there and undo it. Studio saves your composition by itself; **Save composition** writes a `.cfscore` file, without the recordings.

**Vocals** sings your notes:

- With a **Piper voice** in the language of that voice. It is a speaking voice whose pitch is changed.
- With **Hinase Toki** in Japanese. Write simple syllables such as *sa ku ra*. The license does not allow commercial use.

Write one syllable per note, with spaces between them. `-` holds the vowel of the note before; it cannot follow a rest. A single syllable is repeated.

### Songs

Whole songs from a description (ACE-Step) are not offered. Tests with the real files on 22 December 2026 gave only silence or a hum: the model also needs a second language model that Studio does not have yet. You can still write a melody and have it sung (see above), and separate vocals from accompaniment.

## Models

Models are what Studio works with: one for chatting, one for images, and so on. You download each once. **Models** in the sidebar starts with what you want to do: **Chat**, **Images**, **Videos**, **Voice and music**, **Knowledge**. Each says whether you have it already; a click goes to it. As long as there is no chat model, the set Studio picked for your computer can be downloaded at once below them.

Each part starts with what is installed, downloading or recommended for your computer. The rest is behind one line below it, for example **12 more image models**; click it to see them. The search and the filters look through everything and show all matches at once. You can type what a model is for, such as "read aloud", not only its name. **Details** on a model has its license, maker, memory and technical facts. At the end stand the programs behind the models; Studio downloads the right one along with a model.

**What the labels say**

- **On this computer:** *Runs well here*, *Runs, but it is tight* (close other large apps), *Runs more slowly here* (a part runs on the processor instead of the graphics card), *Runs slowly here* (processor only; also for built-in graphics), *Too large for this computer*, *Not for this computer*. Without a graphics card, a small chat model says *Runs here without a graphics card too*, and an image or video model says about how long one image or clip takes.
- **Recommended** marks what Studio picked for your computer. **Best choice here** marks the image and video model that suits it best, where Studio does not recommend one, for example without a graphics card.
- **Compatibility:** *Tested here* means the model produced a result on this computer. *Compatible* means format and memory match. *Experimental* means it has not run here yet. *Limited* names something to solve, such as space. *Incompatible* cannot run here. None of them says how good the answers are.

**Actions**

- **Download** also gets the engine a model needs. A license with conditions has to be accepted first. **Pause** and go on later; after a restart a download waits until you resume it. **Cancel** removes only half-loaded files.
- **Use for chat** changes the chat model.
- **Check files** compares every file of a model with the catalog. Engines are not part of it.
- **Import existing files** copies files you already have. They must be exactly the right version.
- **Move to Trash** uses the Trash of your computer. The chat or image model in use can go only after you chose another one, or if it is the only one you have. Files of a Hugging Face model whose entry was lost are listed by themselves and can go to the Trash too.

After a download, Studio tests a chat, knowledge or audio model for a short moment when it is idle. Images and videos are never rendered as a test.

### Search Hugging Face

1. Click **Find more**. Choose a format or leave **Auto-detect**, then enter a name or paste the link of a public model. This sends your search text to huggingface.co.
2. Choose a variant and **Add to catalog**. Nothing is downloaded yet.
3. Read the license and download.

Studio offers only packages with a license, checksums and a format it knows. The publisher chose the license; Studio does not check it. It also cannot say how good a model is. **Compare on Hugging Face** shows whether there is a newer version; it is added as a separate entry. **Remove from list** takes an entry away again.

For images in the chat, a GGUF model needs its vision file (`mmproj`): choose a package that includes it.

### Models on another drive

Set `STUDIO_MODELS_DIR` to an existing folder before you start Studio ([environment variables](INSTALL.md#environment-variables)). Studio does not move files. If the drive is missing, it says so and goes on once it is connected.

## Settings

⌘, opens them. Type in the search field at the top what you are looking for; other words such as "microphone" or "delete" find the right place too. The settings stand in six groups, the rare ones at the end under **For advanced users**.

| Section | What you set |
| --- | --- |
| **General** | |
| Language | English or German, at once. Your own texts are never translated |
| Appearance | light, dark or like the system; "Reduce transparency" makes bars and menus solid instead of glass. **Colors that are easier to tell apart** is for people who see red and green, or blue and yellow, alike: blue, yellow, dark red and purple, with patterns in charts and shapes for the status dots |
| Notifications | when an image is done and Studio is not in front; they contain only the image number. When an answer in the chat is ready and you do not have it in front of you; they name neither the chat nor its content. Both are off at first. The app for Windows and Linux shows no notifications; in a browser they work |
| Keyboard | your own keys for almost every shortcut, see [below](#your-own-shortcuts); switch off shortcuts with a single character |
| **Chat and knowledge** | |
| How the chat answers | how to answer in new chats, base instruction, personas, images from the chat |
| Small extras | next questions, where you left off, "What am I missing?", send right after dictating, suggested notes, voice |
| Knowledge | shared folders, image descriptions |
| **Models and images** | |
| Models | opens the [Models page](#models) |
| Images | the format for new images |
| **Your data** | |
| Security & privacy | the [security mode](MODES.md) of the ready-made apps for Mac, Windows and Linux |
| Backup | see [below](#backup) |
| Chats from other apps | bring in chats from ChatGPT, Claude or a file, see [Chat](#chat) |
| Trash | whether and when Studio's Trash empties itself: deleted images are then gone for good, deleted videos go to the Trash of your computer. Studio says so a day ahead |
| **Help and updates** | |
| Help and overview | the tour, [Check Studio](#check-studio), [Your Studio in numbers](#your-studio-in-numbers), [packages](#packages) |
| About & updates | version and **Check for updates**. Studio never looks by itself; if you have not looked for two months, it reminds you once |
| **For advanced users** | |
| Memory | when the chat model leaves memory; on battery after 3 minutes at the latest, and after 30 seconds without use when memory is critically low. If you only typed and sent nothing, it leaves after 3 minutes |
| Create later | start of the night, pause to cool down |
| Connections (MCP) | lets the chat model ask for tools of other programs. Off by default, see [below](#connections-to-other-programs-mcp) |
| Local API | lets programs on this computer use the chat model: your scripts, coding agents such as Claude Code, and questions from the terminal. The page has the commands ready to copy. Off by default, see [LOCAL-API.md](LOCAL-API.md) |
| Image engine | what makes the images on this computer |

Studio never looks for updates by itself. How to update each kind of installation is in [INSTALL.md](INSTALL.md#updating).

### Your own shortcuts

Settings › **Keyboard** › **Show and change**, or `?` and then **Change shortcuts**. Choose **Change** and press the new keys. If they already do something else, Studio names it and asks before it takes them away. Keys the browser keeps for itself, keys for editing text and keys such as Enter and Esc are refused with the reason. **No keys** switches one shortcut off, **Reset** brings back the original. The list, the hints on buttons and the palette always show your keys.

### Packages

A package passes on what you have set up: personas, skills, answer styles, saved texts, workflows, workflows with branches, layouts, shortcuts, the base instruction and harmless settings. It is one file (`.cfspack`) for another computer or another person.

- **Pass on:** nothing is ticked at first. **Show text** shows exactly what goes into the file. Studio marks an entry that seems to contain an address, a number or a key; that is a guess, so read what you pass on. Chats, notes, folders, images, projects, schedules, passwords and keys never go into a package.
- **Import:** Studio shows every entry first: new, already there, or different from yours. For a different one you choose **Keep mine**, **Replace mine** or **Keep both**; if there are several, **Keep all of mine** and **Replace all of mine** at the top settle them in one go. What does not fit (Studio holds 30 skills, for example) is named there too. Nothing changes before your click. The texts are instructions for your model, written by somebody else, so read them. Skills from a package are switched off unless you decide otherwise, also those that replace one of yours. Afterwards Studio lists by name what is new, what was replaced, what is switched off and what was left out. While a persona, an answer style, a skill or the base instruction from a package is in use, connected programs ask before each call, also after you changed the text. To start anew with a base instruction of your own, empty the field, save, and then write yours.
- **Undo the import** takes back the last import. What you have changed since stays.

A package is a file of at most 2 MB, and it is not encrypted.

### Connections to other programs (MCP)

Many programs offer tools over the Model Context Protocol (MCP), for example for notes, calendars or databases. Studio can connect such a program, and the chat model can then ask to use its tools.

**A connected program runs with your rights.** It can read and change your files and use the internet, and Studio cannot watch or limit it. Connect only programs you trust.

1. Settings › **Connections (MCP)**, switch on **Allow connections**.
2. **Add a program** with its name, the program and its arguments, or **Paste a configuration**: the block with `mcpServers` from the instructions of the program. For a program that already runs on this computer, enter its address.
3. **Start** it once. Studio then lists its tools. You can switch single tools off, and choose for each one whether Studio asks every time (as at first) or runs it without asking.
4. In a chat, click the plug below the message field and choose the program. A new chat has none, so ordinary chats stay fast.

When the model wants to use a tool, a card shows the program, the tool and everything that goes to it. **Allow once** runs it, **Deny** does not, and the answer goes on either way. Without a click it goes on after five minutes. The calls and their results stay with the answer.

- **Without asking** counts only until a document, a picture, a passage from your knowledge, the instruction of a skill or a first result is in the chat, and not while a persona, an answer style, a switched-on skill or the base instruction comes from a file. Text from outside could otherwise make the model call something you do not want. For the same reason it pauses while another program in the chat has new or changed tools: look at them under Settings › Connections, where every text the model gets is shown, and click **I have looked at it**. A chat in which the model has already read the new text goes on asking.
- A long text on a card says how long it is. Open it with **Show all**, then you can allow the call.
- Each result makes the model read the chat again, so such answers take longer. An answer can use at most ten calls. While a card waits, no other answer or picture is computed.
- Studio passes on text only. Of a picture or sound from a tool, the model learns just that there was one.
- Whether the model asks for the right tool depends on the model. Small ones often do not.
- A program ends after 15 minutes without a call, and with Studio.

This is not available in the modes Offline and Enterprise. It was tried with small servers written for the purpose, not yet with the well-known ones.

## Backup

Settings › **Backup**. You can keep working meanwhile.

- **Back up …** copies your content into a new folder, best on another drive, and compares the copy.
- **Automatic backup** makes the same backup by itself, every day or every week, when Studio is idle. It is off until you choose a folder. Studio has to be open. If the drive is not connected, the backup follows later. Files that did not change take no extra space, except on exFAT drives. Older automatic backups are deleted for good after a new one succeeded; you choose how many stay. Backups you made yourself are never deleted, and neither is an automatic one that you renamed.
- **Check …** reads a backup again and finds missing or changed files.
- **Restore …** checks the backup first and puts it in place at the next start. Your present content moves to a folder named `before-restore-<time>`; **Go back to this** brings it back. The Trash and the lists of your community models and own style files stay. Chats from a backup of another computer, or of a Studio before this version, count as text of others: connected programs ask before every call there. Schedules are paused afterwards, and so is the queue if the backup has unfinished jobs or a night shift that was still running. Videos that were still waiting come back as stopped; **Try again** starts them.

**In the backup:** chats, documents, images, videos, sound, projects, storyboards, workflows, prompts, settings, and the list of your knowledge folders.

**Not in it:** models and style files, the Trash with the pictures and documents of deleted chats, temporary chats with theirs, the files in your knowledge folders, the runs of the agent for a folder with its copies, the key of the local API, the programs you connected with their keys, which files a schedule has already used, logs and measurements, how often each skill was used, the undo of the last package, files Studio set aside as damaged, and saved frames of unfinished clips. Studio builds the knowledge index and the previews again.

A backup is **not encrypted**. In the Enterprise mode this backup is off; [MODES.md](MODES.md#backup-and-restore) describes the encrypted one.

From the terminal, with Studio stopped, in the folder `server/`:

```sh
uv run python -m studio_server.backup create /Volumes/Backup/studio-copy
uv run python -m studio_server.backup verify /Volumes/Backup/studio-copy
uv run python -m studio_server.backup restore /Volumes/Backup/studio-copy /Volumes/Backup/restored-studio
```

`restore` writes only into a new folder. Start Studio with `STUDIO_HOME` set to it.

## Security and network

Models run on this computer; prompts, files and results are not sent anywhere. In the Standard mode Studio uses the network only when you search for a model, download one, or check for and install an update. [SECURITY.md](../SECURITY.md#network) lists every address. A program you [connected](#connections-to-other-programs-mcp) yourself may use the network on its own.

The packaged apps also have the modes **Offline** and **Enterprise**; [MODES.md](MODES.md) explains them.

The **Image engine** line in the sidebar opens a window with the security state: whether only this computer can reach Studio, whether a connection to the outside was seen during the last answer or render, and whether engine and models match their checksums. The network check takes samples every few seconds. It is not a firewall.

If you replaced a model file on purpose, **Accept the current state …** there clears the finding.

## Operations

**Operations** under **Status** at the bottom of the sidebar shows power, memory, disk space, measurements and recent errors.

- **Battery:** below 20 % no new image job starts. It goes on when plugged in or from 25 %.
- **Disk space:** below 2 GB free, nothing is rendered. **Other** in the list is everything Studio does not name by itself. If the disk is full, Studio still starts and says what it could not save. What you typed stays in its field, and an answer is saved by itself once there is space again; for anything else, free some space, then try again.
- **Memory:** a picture waits up to 10 minutes until 10 to 11 GB are free. A video tries for about two minutes, then it says how much memory is missing and the next one starts. The model display at the top right shows what uses memory; **Free the memory** takes the chat model out of it.
- **Export:** a ZIP to read elsewhere with your chats, the files and photos you sent in them, your images and your videos. Untick what you do not need; videos can be large. Each chat is in it twice: as text to read, and as a `.json` file to restore it, which also holds earlier answers and earlier versions of questions you changed. Think of that before you pass the ZIP on. It leaves out everything else (storyboards, templates, notes, settings, the Trash), and `README.txt` in it says so. To move or save Studio, use a [backup](#backup).
- **Log file:** `data/logs/studio.log`. It contains no prompts and no chat texts.
- **Damaged files:** if a file cannot be read, for example after a fault of the drive, Studio deletes nothing. The damaged file goes to `data/broken/`, what can still be read of it stays in use, and a yellow note in the sidebar says once what is missing: a chat goes on without its end, a picture may have lost its description, settings are back to how they were at the start. **Got it** takes the note away, otherwise it goes after two weeks. **What helps?** opens **Check Studio** with the way to your backups; restoring one puts all of Studio back to that state.

### Check Studio

**Check Studio** in Operations, in Settings › **Help and overview** or with ⌘K looks at the installation, folders, models, engines, memory, disk space, queue, knowledge, backup and settings. It says what is wrong and what helps. What Studio can repair has a button. **Repair … without risk** does everything at once that deletes nothing, downloads nothing and undoes no decision of yours; everything else asks first or opens the page where you decide. A download starts only with its own button, and never in Offline and Enterprise. **Compare every model file** reads all model files, which takes minutes. **Copy result** is meant for a question to somebody else: it names models and folders of Studio, but no chats, prompts or files of yours.

### Your Studio in numbers

The same places open an overview of how you use Studio: chats, questions, answers, images and videos per week, hours and days, models with their usual speed, skills, personas, projects and the longest chats, for 4 or 12 weeks, a year or everything. Studio counts when you open it, from the chats, images and videos on this computer. It saves nothing for that and sends nothing. Temporary chats, imported conversations and anything deleted do not count. Of the videos, every finished one under **All videos** counts. **Offer the numbers** in Settings › **Help and overview** switches it off.

### Where your data is

Everything is in one folder: `~/Projekte/studio` on a Mac; for Windows and Linux see [INSTALL.md](INSTALL.md#4-choose-a-storage-location-optional).

| Folder | Older installs | Contents |
| --- | --- | --- |
| `data/` | `daten/` | chats, settings, notes, logs |
| `media/` | `medien/` | images and Studio's Trash |
| `models/` | `modelle/` | models |
| `engine/` | `engine/` | the programs that run the models |

[SPEC.md](../SPEC.md#layout) has the full list.

What you download from Studio lands where your browser puts it. The Mac app asks for the place; the app for Windows and Linux saves it in your Downloads folder and says so, with **Open folder**.

## Troubleshooting: image engine

If Studio shows "not ready", jobs wait and the chat keeps working. Studio looks again every few seconds.

- **Engine missing or not executable:** install it on the Models page.
- **A model file is missing or incomplete:** click **Check files** on the Models page, then download the model again.
- **A file is not readable:** check its permissions. The model folder must not lie inside the folder of the Draw Things app (`~/Library/Containers`); the engine cannot read it there.
- **Only gray noise, or one single color:** the engine could not read the weights. Studio discards such an image. Check the permissions and create the image again.
- **A job waits for memory:** close other large apps, or choose **Create later**.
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
