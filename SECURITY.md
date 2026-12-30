# Security

Cloudfree Studio is built for **one person at one computer**. There is deliberately no login. Protection comes from nothing being reachable from outside.

## Reporting a vulnerability

Please **do not open a public issue**. Use GitHub's private reporting instead: *Security → Report a vulnerability* in this repository. Describe what happens, how to reproduce it and which version (`git rev-parse --short HEAD`) is affected. You will get an answer within 14 days.

## What Studio protects

- **Address:** the server listens only on this computer (`127.0.0.1`, `::1`). Any other address in `STUDIO_HOST` stops the start.
- **Other websites:** requests with a foreign `Host` header get 421, requests from other websites 403. A web page in your browser cannot control Studio.
- **Downloads:** every model and engine file has a fixed source, size and SHA-256. Studio checks them before it uses the file. It refuses archives with paths outside their folder.
- **Engines after the install:** llama.cpp and stable-diffusion.cpp are archives. Studio notes the checksum of every unpacked file in a list outside the Studio folder and compares before each start. If a file was changed, added or removed, or if Studio did not install the engine, it does not start; download it again under Models. The list also holds the checksum of each version of Draw Things that you released yourself. The list is first written when a version with this check starts in Standard. If the archive is gone by then, as usual, the first list only holds what is there: it shows later changes, but it does not prove that the engine was unchanged before. This check does not apply to a program you name yourself (`STUDIO_LLAMA_SERVER`, `STUDIO_SDCPP_BIN`), and a program with the rights of your account can change the list too.
- **Untrusted text:** text from chats, documents, knowledge folders and workspace files is data. It can lead to a proposal, for example an image, but you have to confirm it. Studio runs no program and no command that a model writes. There are two exceptions, both off until you use them: a web page you start yourself with **Run**, and tools of programs you [connected](#connections-mcp) yourself.
- **A page you run** (an HTML block in the chat, an .html file in the code area) works in a sealed frame: a document without an origin, with a policy of its own that allows only what is written in the page. It gets no data from the network or from Studio, sends no form, opens no window and cannot reach the interface, its storage or its API. This is tested in Chromium, also with pages that try to get out through WebRTC, hidden frames and connection hints. A new Chromium (Chrome, Edge) blocks every connection of the page itself. Other browsers, also the web view of the Mac app, do not know that rule yet. There Studio takes WebRTC, inner frames and the known hints out of the page; this was not tested in them. A page made for it could still make such a browser look up a name or open an empty connection, and what you type into it could leave that way. Without **Run** no script starts, also not after the model changed the code of a page that runs, and Enterprise has no **Run**. Studio stops endless loops and takes a page away that floods it with messages. That is a help against mistakes, not a lock: a page made for it can still keep the computer busy, and in a browser that runs the frame together with Studio it can freeze the window until you close it. Your saved chats stay.
- **The agent for a folder** reads and changes only files in the folder you chose, under the rules of a knowledge folder: inside your home folder, not hidden, nothing in Studio's own folder, no links that lead out. The server checks this for every step and opens each file without following a link, so that a link put there in between leads nowhere. It also checks what the run may do (read, propose, write); neither the model nor a text in a file can change it. There is no action that starts a program or uses the network. Files that look like passwords or keys are not read, by name and by content; that is a list of known names and forms, not a guarantee. It writes only if the file is still the one it read, keeps a copy before each change (a file over 20 MB goes to the Trash instead), and moves to the Trash instead of deleting. You accept the version of a proposal that is on the screen, and signs in it that hide or turn text are written out. If you choose **Change this folder**, it writes without asking: a file of instructions someone else wrote could then lead the model to bad changes in this folder. Look at what you start or open from there afterwards.
- **Uploaded files:** documents are read in a separate process with limits for size, time and memory. A file of a shared folder is never read through a link, not even one that was put there after Studio made its list. Clips are opened as MP4, MOV or Matroska only, songs only as the kind of sound file their first bytes name, both without network protocols and without references to other files.
- **Showing a document:** Studio draws PDF, Word, Excel and PowerPoint files itself and contacts nobody for it. Scripts in a PDF do not run and its links do nothing. A Word file is cleaned and shown in a sealed frame without scripts and network. A Word file that unpacks to too much is not kept, only its text. Excel and PowerPoint files are read in a separate process and arrive as plain cells and plain text; macros and links to other files are never followed. The server sends an uploaded file only as a download, never as a page.
- **Skills and chats from files:** Studio takes only the written instruction of a skill, shows it before you save it, without invisible characters, and never runs a script that came with it. It is saved switched off unless you decide otherwise. An instruction from somebody else can still lead the model to answers you do not want, so read it. Studio remembers which skills, personas, answer styles and base instruction came from a file, and lets no connected program run without asking while one of them is in use. The export of another AI app is read in a separate process with limits; other files in it are not opened, and the chats taken over count as untrusted text. A package (`.cfspack`) may hold only the kinds of entries Studio knows, each within its limits; Studio shows every text first, saves nothing before your click, leaves new skills switched off and can undo the last import, also one that broke off. All of this works without the network.
- **Engines** run as child processes with a reduced environment, in offline mode. Studio's own model processes also work offline and ignore Python's environment variables; the chat model in MLX format runs in the server itself. `llama-server` gets a random key and a free port on `127.0.0.1`. Studio never uses a server it did not start: before it sends the key or a text, it looks whose program holds the port, and a program of another account gets neither. If the system does not say whose it is, or if you named a program of your own (`STUDIO_LLAMA_SERVER`), Studio uses it only if it names the right model file.
- **Hardware detection** reads chip, memory, graphics card and free space, no serial numbers, and sends nothing.

- **Other accounts of this computer** reach Studio's address too, because it has no login. So Studio asks the system once for each connection whose program is at the other end: the table of connections on Linux and Windows, `lsof` on a Mac. A program of another account gets no answer, on no page and on no route, also not from the local API. On Linux, programs of root count as yours. If you start Studio with `sudo` or in another account than your browser, your browser is the other account: start Studio in your own.
- **If the system does not say whose program it is** (a missing tool, a protected system table), Studio goes on, so that you are not locked out, and writes a warning into its log. Other accounts can then read and write chats and use what an open page can use. Closed for everybody are then the agent for a folder, sharing and searching folders and reading files from them, changes to schedules, the token of the local API, and everything that connects or starts a program. This check was tried on Linux; on macOS and Windows not on a real computer yet.
- **The address `::1`:** browsers try it first for `http://localhost`. Studio does not start if another program holds it on Studio's port, and says so.

**Out of scope:** administrators of this computer, and malware or other programs in your own account. They can read Studio's data anyway, and Studio cannot tell a program of yours from another one.

## Network

Studio connects to the internet only after a click. There is no telemetry. This is the complete list:

| Your action | Goes to | What is sent |
|---|---|---|
| Search Hugging Face, open a repository, add a model | huggingface.co | the search text or the repository name |
| Download a model or an engine | huggingface.co, github.com, static.libnnc.org and their download servers | the request for the file |
| **Check for updates** | api.github.com, one request | program name and version, no cookies, no token |
| Install an update (git installs) | the repository's git server, PyPI, the npm registry | the requests for the files |
| `setup.sh`, `setup.ps1`, `install.sh`, `install.ps1` | the same hosts; the installers also get uv from astral.sh | the requests for the files |

As with every connection, the other side also sees your IP address and the time.

While Studio renders or answers, a self-test looks at its network connections every few seconds and reports what it did not expect. It is a sample: it can miss a very short connection. It looks at Studio and its engines, not at programs you connected yourself; the overview behind the status line names those that are running.

An update runs only in a git install on a release tag without changed files, after a second confirmation. Versions and checksums come from `server/uv.lock` and `web/package-lock.json`; Studio's own Python package is built by uv itself. Studio never replaces the Mac app or the desktop app itself. Compare their downloads with `SHA256SUMS.txt`.

### Models from the search

A model you add from Hugging Face is pinned to one revision, needs a stated license, and each of its files needs a SHA-256 from Hugging Face. For some formats Studio reads small text files (configuration, chat template) to check whether the model fits. It never loads Python code or programs from such a repository. A chat template is a small program too, in a language without access to files or the network: for MLX models Studio runs it in a process of its own, which ends when you press Stop and after 10 seconds at the latest. The rules of the tokenizer are such a program as well: Studio does not load an MLX model whose rules could multiply a text, and tries every prompt in that process first. The checksum proves that you got the file Hugging Face lists. It says nothing about the quality or the intentions of its author.

`studio-creative.json` is a list you write yourself for your own video models and styles. Studio compares the main file with the checksum in the list. Everything else in it is your own responsibility. Enterprise ignores the list. See the [manual](docs/MANUAL.md#your-own-video-models-and-styles).

## Security modes

The packaged apps have two stricter modes. **Offline** cuts the server and the models off from the network. **Enterprise** also keeps all data in an encrypted volume and follows rules set by an administrator. What they protect and what they do not is in [docs/MODES.md](docs/MODES.md). An older separate package is described in [docs/ENTERPRISE.md](docs/ENTERPRISE.md).

The locks are made of different parts on macOS, Windows and Linux, and so are their gaps. On Windows and Linux they are tested on the virtual machines of GitHub Actions, not on a real PC yet. A source installation has only the Standard mode.

## Local API

The [local API](docs/LOCAL-API.md) is off by default. When it is on:

- It answers on this computer only and needs the token.
- It refuses everything that comes from a browser: any `Origin`, any `Sec-Fetch-Site` other than `none`, any `Sec-Fetch-Mode` and every `OPTIONS` request. It sends no CORS headers. The one exception is `Sec-Fetch-Mode: cors` without any other of these headers: programs with Node.js send it like that, a browser never does.
- Limits: 240 requests a minute, 4 MiB per request, one answer plus four waiting, 60 seconds pause after more than 10 wrong tokens in a minute.
- A program can offer the model tools. Studio only hands the calls back to that program; it runs none of them. What the program then does is up to the program and your permission there.
- The token is in the data folder in plain text, readable only for your account (`data/local-api.json`). It is not in backups, exports or logs. The token stops web pages and programs that call the API unasked. It is no barrier against a program in your account that looks for it: such a program can read the file or ask the running Studio for the token as the settings page does. Programs of other accounts get no answer (see [above](#what-studio-protects)). Every program that has it can use the chat model. If it got out, choose **New token …**.

In Offline and Enterprise the local API does not exist.

## Connections (MCP)

Under **Settings › Connections (MCP)** you can connect programs whose tools the chat model may ask for. It is off by default.

**A connected program runs with your rights.** It can read, change and delete your files and use the internet by itself. Studio neither watches nor limits that. Connect only programs you trust, as if you installed them, and remember that commands such as `npx` or `uvx` fetch a program from the internet when they start.

What Studio does for its part:

- A program starts only when you click **Start** or **Test**, or when you allow one of its tools in a chat. It ends with Studio, when you switch connections off (also while it is still starting), and after 15 minutes without a call.
- Each chat offers only the programs you chose for it; a new chat has none. The model sees the names, descriptions and parameters of their tools.
- Every call shows the program, the tool and everything that goes to it, and waits for **Allow once** or **Deny**. A long text has to be opened before you can allow it, and invisible characters are spelled out. You can let a single tool run without asking. That counts only while nothing in the chat was written by somebody else: with a document, a passage from your knowledge, the instruction of a skill, a persona, answer style or base instruction from a package, or an earlier result in it, Studio asks again. A new chat that starts with a quote from such a chat counts like it. It also asks if the question did not come from your own account. A tool whose title, description or parameters changed since you saw it asks again too, and until you confirm the new text under Settings, the tools of other programs in the same chat ask as well. Taking the permission back also reaches a call that already waits.
- What a program answers is untrusted text. It can still mislead the model in what it writes or asks for next, so look at the next card before you allow it.
- A server that already runs can be reached over HTTP on this computer only (`127.0.0.1`, `::1`, `localhost`), without redirects and without a proxy. On each new connection Studio looks whose program answers there before it sends anything. A program of another account gets nothing. If the system does not say whose it is, Studio goes on only when no key is stored for it.
- The program gets a small part of Studio's environment and the values you set for it. Those values, often keys, are in plain text in `data/connections.json`, readable only for your account. They are not in backups, exports or logs, and the interface does not show them again.
- Another account on this computer gets no answer from Studio. If the system does not say whose program asks, nothing can be connected, changed or started here, and a question never runs a tool without asking.

In Offline and Enterprise there are no connections.

## What stays on disk

- **Everything is readable for your account.** In Standard and Offline, chats, the documents you attached, images, audio and settings are normal files in the data folder. FileVault or BitLocker protects them when the computer is off.
- **On Windows**, a folder takes over the access rights of the folder above it. In your user folder that is private. A data folder somewhere else, for example `D:\CloudfreeStudio`, can usually be read by every account of the computer. **Check Studio** says so and names the steps ([more](docs/INSTALL.md#4-choose-a-storage-location-optional)); Studio does not change the rights itself.
- **Attached documents** stay as unchanged files in `data/documents/`, with everything in them, also names and comments the model never sees. They go when the last chat that shows them is deleted for good. The file of a document in a temporary chat is on the disk until you delete the chat or quit Studio; after a crash it goes at the next start.
- **The agent for a folder** keeps its last 20 runs in `data/agent/runs/`, with the texts it read and proposed, and copies of files from before its changes in `data/agent/copies/` (at most 300 MB). They are readable only for your account and not in backups. Delete a run under **Earlier runs** and the copies with **Delete all earlier states**.
- **Backups are not encrypted**, the automatic ones neither. They contain your chats, documents and pictures. Keep them on a drive you trust, and restore only backups that are yours. The checksums inside find damage, not forgery. So Studio also puts a proof into each backup that only this installation can make; its key is in `data/backup-key.json`, readable only for your account, and in no backup. Chats of a backup without it, from another computer or from an earlier version of Studio, count as text of others: connected programs ask before every call there, and pictures are only proposed. Personas, skills, notes and the base instruction of such a backup do not get this mark. After a restore, all schedules are paused.
- **Interrupted videos:** if you switch on "Save intermediate frames", finished frames stay in `data/render-cache-v1` until the finished film was delivered; after a stop or an error they remain, so that you can go on. Remove them in the workspace if you give the computer away. Without this option, Studio removes a job's working files after the job, or at the next start if it crashed.
- **Workspace:** workflows, notes, saved prompts and tools are in the data folder and also in the storage of your browser. Workflow recovery also keeps the input and intermediate texts there, if you switch it on.
- **Videos** are normal files in `media/videos`, each with a note that holds its description, and with the first picture, the song and the uploaded pictures it was made from. They are in backups. **Delete** moves them to a trash of their own in Studio; **Remove for good** there moves them to the Trash of your computer. If the drive has none, they go to the folder `.trash` in `media/videos`, and stay there until you delete them yourself.
- **Project files** you save from the workspace contain the original pictures, audio and video. Look at them before you share them.
