# Security

Cloudfree Studio is built for **one person at one computer**. There is deliberately no login. Protection comes from nothing being reachable from outside.

## Reporting a vulnerability

Please **do not open a public issue**. Use GitHub's private reporting instead: *Security → Report a vulnerability* in this repository. Describe what happens, how to reproduce it and which version (`git rev-parse --short HEAD`) is affected. You will get an answer within 14 days.

## What Studio protects

- **Address:** the server listens only on this computer (`127.0.0.1`, `::1`). Any other address in `STUDIO_HOST` stops the start.
- **Other websites:** requests with a foreign `Host` header get 421, requests from other websites 403. A web page in your browser cannot control Studio.
- **Downloads:** every model and engine file has a fixed source, size and SHA-256. Studio checks them before it uses the file. It refuses archives with paths outside their folder.
- **Engines after the install:** llama.cpp and stable-diffusion.cpp are archives. Studio notes the checksum of every unpacked file in a list outside the Studio folder and compares before each start. If a file was changed, added or removed, or if Studio did not install the engine, it does not start; download it again under Models. The list also holds the checksum of each version of Draw Things that you released yourself. The list is first written when a version with this check starts in Standard. If the archive is gone by then, as usual, the first list only holds what is there: it shows later changes, but it does not prove that the engine was unchanged before. This check does not apply to a program you name yourself (`STUDIO_LLAMA_SERVER`, `STUDIO_SDCPP_BIN`), and a program with the rights of your account can change the list too.
- **Untrusted text:** text from chats, documents, knowledge folders and workspace files is data. It can lead to a proposal, for example an image, but you have to confirm it. Studio does not run code that a model writes.
- **Uploaded files:** documents are read in a separate process with limits for size and time, on Linux also for memory. Clips are opened as MP4, MOV or Matroska only, without network protocols and without references to other files.
- **Showing a document:** Studio draws PDF, Word and Excel files itself and contacts nobody for it. Scripts in a PDF do not run and its links do nothing. A Word file is cleaned and shown in a sealed frame without scripts and network. A Word file that unpacks to too much is not kept, only its text. An Excel file is read in a separate process and arrives as plain cells; macros and links to other files are never followed. The server sends an uploaded file only as a download, never as a page.
- **Engines** run as child processes with a reduced environment, in offline mode. Studio's own model processes also work offline and ignore Python's environment variables; the chat model in MLX format runs in the server itself. `llama-server` gets a random key and a free port on `127.0.0.1`. Studio never uses a server it did not start.
- **Hardware detection** reads chip, memory, graphics card and free space, no serial numbers, and sends nothing.

**Out of scope:** other users or malware on the same computer. Whoever can run programs in your account can also read Studio's data.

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

While Studio renders or answers, a self-test looks at its network connections every few seconds and reports what it did not expect. It is a sample: it can miss a very short connection.

An update runs only in a git install on a release tag without changed files, after a second confirmation. Versions and checksums come from `server/uv.lock` and `web/package-lock.json`; Studio's own Python package is built by uv itself. Studio never replaces the Mac app or the desktop app itself. Compare their downloads with `SHA256SUMS.txt`.

### Models from the search

A model you add from Hugging Face is pinned to one revision, needs a stated license, and each of its files needs a SHA-256 from Hugging Face. For some formats Studio reads small text files (configuration, chat template) to check whether the model fits. It never loads Python code or programs from such a repository. A chat template is a small program too, in a language without access to files or the network: for MLX models Studio runs it in a process of its own, which ends when you press Stop and after 10 seconds at the latest. The checksum proves that you got the file Hugging Face lists. It says nothing about the quality or the intentions of its author.

`studio-creative.json` is a list you write yourself for your own video models and styles. Studio compares the main file with the checksum in the list. Everything else in it is your own responsibility. Enterprise ignores the list. See the [manual](docs/MANUAL.md#your-own-video-models-and-styles).

## Security modes

The packaged apps have two stricter modes. **Offline** cuts the server and the models off from the network. **Enterprise** also keeps all data in an encrypted volume and follows rules set by an administrator. What they protect and what they do not is in [docs/MODES.md](docs/MODES.md). An older separate package is described in [docs/ENTERPRISE.md](docs/ENTERPRISE.md).

The locks are made of different parts on macOS, Windows and Linux, and so are their gaps. On Windows and Linux they are tested on the virtual machines of GitHub Actions, not on a real PC yet. A source installation has only the Standard mode.

## Local API

The [local API](docs/LOCAL-API.md) is off by default. When it is on:

- It answers on this computer only and needs the token.
- It refuses everything that comes from a browser: any `Origin`, any `Sec-Fetch-Site` other than `none`, any `Sec-Fetch-Mode` and every `OPTIONS` request. It sends no CORS headers.
- Limits: 60 requests a minute, 1 MiB per request, one answer plus two waiting, 60 seconds pause after more than 10 wrong tokens in a minute.
- The token is in the data folder in plain text, readable only for your account (`data/local-api.json`). It is not in backups, exports or logs. The token stops web pages and programs that call the API unasked. It is no barrier against a program that looks for it: Studio has no login, so every program on this computer, also in another account, can ask the running Studio for the token as the settings page does. Every program that has it can use the chat model. If it got out, choose **New token …**.

In Offline and Enterprise the local API does not exist.

## What stays on disk

- **Everything is readable for your account.** In Standard and Offline, chats, the documents you attached, images, audio and settings are normal files in the data folder. FileVault or BitLocker protects them when the computer is off.
- **Attached documents** stay as unchanged files in `data/documents/`, with everything in them, also names and comments the model never sees. They go when the last chat that shows them is deleted for good. The file of a document in a temporary chat is on the disk until you delete the chat or quit Studio; after a crash it goes at the next start.
- **Backups are not encrypted**, the automatic ones neither. They contain your chats, documents and pictures. Keep them on a drive you trust, and restore only backups that are yours. The checksums inside find damage, not forgery. After a restore, all schedules are paused.
- **Interrupted videos:** if you switch on "Save intermediate frames", finished frames stay in `data/render-cache-v1` until the finished film was delivered; after a stop or an error they remain, so that you can go on. Remove them in the workspace if you give the computer away. Without this option, Studio removes a job's working files after the job, or at the next start if it crashed.
- **Workspace:** workflows, notes, saved prompts and tools are in the data folder and also in the storage of your browser. Workflow recovery also keeps the input and intermediate texts there, if you switch it on.
- **Project files** you save from the workspace contain the original pictures, audio and video. Look at them before you share them.
