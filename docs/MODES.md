# Security modes

The packaged apps for macOS, Windows and Linux have three modes. You choose one under **Settings › Security & privacy**, and the sidebar shows the active one. A change asks for confirmation, ends the server and the window, and starts both again under the new rules. On a Mac, closing the window leaves Studio running and ⌘Q quits it.

| Mode | Where your data is | Network |
| --- | --- | --- |
| **Standard** | the normal Studio folder | only after a click: model search, model downloads, update check and update. The local API and connections to other programs (MCP) are off until you switch them on; a connected program may use the network itself |
| **Offline** | the same folder and the same models | none. No search, downloads, updates, local API or connected programs |
| **Enterprise** | an encrypted volume of its own | none for the window and the models. A separate process may fetch files your IT approved; by default none |

A new installation starts in Standard. Studio remembers the mode for your user account. If it cannot read the saved mode, it asks; it never falls back to a weaker mode by itself. Leaving Enterprise needs the approval of an administrator of the computer. The saved mode alone does not bind anybody: only a [machine policy](#machine-policy) does.

A source installation (`start.sh`, `start.ps1`) always runs in Standard; the page says so there.

The sections up to [Isolated downloads](#isolated-downloads) describe the Mac. The rules, the policy and the interface are the same on every system; [Windows and Linux](#windows-and-linux) says what the locks are made of there, what you need and what they do not cover. **On Windows and Linux both modes are new and were not tried on a real PC yet.**

## What goes where

Inference is local in every mode. "Metadata" means what the other side sees besides the content: your IP address, the time, the file you ask for.

**Standard**

| What | Process | Stored in | Starts when | Goes to | Protection |
| --- | --- | --- | --- | --- | --- |
| Chats, knowledge, images, settings, saved workspace content | server | Studio folder | you work | nowhere | rights of your user account; FileVault if you use it |
| Prompts and results during work | server, model programs | memory, results in the Studio folder | you send | nowhere, only programs on this Mac | loopback only |
| Model search | server | nothing | you search | huggingface.co: your search text and metadata | HTTPS |
| Model and engine downloads | server | models folder | you click Download | the hosts of the catalog, or huggingface.co for a model from the search: metadata | HTTPS, size and SHA-256 |
| Update check, update | server | program folder | you click | github.com: metadata | HTTPS; an update shows its changes first |
| Local API | server | token in the data folder | you switch it on | programs on this Mac that have the token | token, loopback only |
| [Connections (MCP)](../SECURITY.md#connections-mcp) | a program you connected, with your rights | settings and keys in the data folder | you start it, or allow one of its tools in a chat | that program: what the card shows. Where it sends it on is up to the program | a click for each call, unless you turn that off for a tool |

**Offline**

| What | Process | Stored in | Starts when | Goes to | Protection |
| --- | --- | --- | --- | --- | --- |
| Same content as in Standard | server | the same Studio folder | you work | nowhere | as in Standard, plus the sandbox described below |
| Window state (cookies, cache) | web view | a store of its own, separate from Standard | you work | nowhere | rights of your user account |
| Security log | server | `offline-security.jsonl` in the Studio folder | always | nowhere | chained checksums |

**Enterprise**

| What | Process | Stored in | Starts when | Goes to | Protection |
| --- | --- | --- | --- | --- | --- |
| All content, models, indexes, logs, temporary files | server, model programs | `/Volumes/Studio Enterprise` | you work | nowhere | AES-256 volume, open only while you are signed in |
| Window state | web view | memory only | you work | nowhere | gone when the window ends |
| Approved model files | supervisor and a separate worker | the volume | you click Download | the catalog's hosts: metadata, never a prompt or a file of yours | only files the policy names; HTTPS, size and SHA-256, checked twice |
| Passphrase | supervisor | nowhere | you unlock | `hdiutil` through standard input | never in a file, a log or a command line |
| Failed attempts, saved mode, seen policy hints | supervisor | next to the volume, not inside | you unlock | nowhere | contain no content |
| Security log | server | `security-v2.jsonl` on the volume | always | nowhere | chained checksums |

macOS itself still uses the network in every mode (time, iCloud, software updates, other apps). Studio neither controls nor sees that traffic.

## Set up Enterprise

Choose a passphrase of at least 16 characters that you use nowhere else, and keep a copy where your organization allows it. **Nobody can reset it.** Without it the data is lost.

The volume is a sparse APFS image with AES-256 encryption at `~/Library/Application Support/Cloudfree Studio Enterprise/Workspace.sparsebundle`. It grows as needed, up to 160 GB; Studio shows the space your Mac really has left. The older Enterprise package uses the same image, so never run both. Studio never copies your normal workspace into it.

- **Wrong passphrase:** you can try again at once. Every third failure starts a pause of 1, 2, 4, 8 and then 15 minutes. A restart does not shorten it.
- **Forgotten passphrase:** cancel. With an administrator's approval you can go back to Standard. The volume stays where it is.
- **Damaged volume:** Studio says so and offers to restore a backup. That needs an administrator, like every restore.
- **Expired volume** (only with `retention_days`): Studio warns seven days before, and says where the old volume went when it expired. The period counts from the first day of the content; a backup keeps that date. Replaced volumes, backups and unfinished restores in Studio's own folder expire in the same way (on Windows, an unfinished restore belongs to the administrator who started it). Backups in other places do not, but Studio refuses to restore one that is past the period.

### Locking

Studio locks after the idle time, when the Mac sleeps, when the screen locks and when another user signs in. Before the idle lock, a window counts down for up to 60 seconds, names the work that would stop, and offers **Stay unlocked**. Locking ends the server and the models, so a running answer, picture, video or download stops. Finished parts of a download stay, and the download goes on from there.

If a program keeps a file on the volume open, Studio tries again for a moment and then says so. When you quit by hand, it waits for your answer. After a lock, a policy change or a crash it does not: the window offers **Try Again** and **Eject Anyway**, and without an answer the volume is ejected by force, after a lock within about 15 seconds, otherwise within about a minute. On Windows this takes longer, because the system does each step in a task of its own; how long is not measured yet. If Studio crashed, the next start ejects a volume that is still open. If only the supervising process ends, the app closes itself and ejects the volume.

### Backup and restore

With `"backup": true`, **Back up encrypted workspace** (in the menu: **Save Encrypted Backup …**) copies the closed, encrypted volume and compares the copy with SHA-256; a digest file lies next to it. **Restore encrypted backup** checks a backup against that digest (without the digest file it cannot compare), keeps the volume it replaces and asks for the passphrase of the backup. Both need an administrator. The normal backup under Settings › Backup is off in Enterprise, because its files would lie readable outside the volume.

## Machine policy

IT places this file on each Mac:

`/Library/Application Support/Cloudfree Studio/policy.json`

The file and all folders above it must belong to root, must not be links, and must not be writable by a group or by others. Studio reads it at the start and watches it: after a change, Studio locks and starts again under the new rules. Image jobs that wait and are no longer allowed stay in the queue with that reason. A file that is not valid JSON, has an unknown or a double key, or a value outside its range stops the start with a message that names the key and the wrong value. So do `schedules` without `workflows` and `chat_image` without `image`. It never means "no policy".

| Key | Values | Without the key |
| --- | --- | --- |
| `force_enterprise` | `true` pins the Mac to Enterprise | the person chooses |
| `profile` | `enterprise`, `custom` (the same with a different name), `high` | `enterprise` |
| `models` | catalog ids that may run | every model of the catalog |
| `downloads` | catalog ids that may be fetched; must also be in `models` if that list exists | none |
| `tools` | `image`, `video`, `audio`, `adapters`, `chat_image` (needs `image`), `vision` (text recognition for scans in a chat and in the workspace, and picture descriptions there), `workflows`, `schedules` (needs `workflows`) | the first four, but `adapters` only without a `models` list |
| `idle_minutes` | 1 to 60 | 5 |
| `retention_days` | 0 to 3650, 0 means never | 0 |
| `biometrics` | `true` asks for Touch ID before the passphrase | off |
| `backup` | `true` allows a copy of the volume | off |
| `max_threads` | 1 to 64, a request to the number libraries, not a limit for CPU or memory | 4 |

A strict example without any transfer:

```json
{
  "force_enterprise": true,
  "profile": "high",
  "idle_minutes": 5,
  "biometrics": true
}
```

An example that allows one model and its engine. It does not accept a license for anybody:

```json
{
  "force_enterprise": true,
  "models": ["qwen3.5-2b-gguf", "llama.cpp-macos-arm64"],
  "downloads": ["qwen3.5-2b-gguf", "llama.cpp-macos-arm64"],
  "tools": ["vision", "workflows"],
  "idle_minutes": 10,
  "backup": true
}
```

If a valid policy will not do what its author probably meant (an unknown model id, a model without its engine, tools that `high` ignores), Studio says so once.

Models from the online search never run in Enterprise. Studio checks each model, its parts and the engine against the checksums of the catalog before they start, also if they were installed long ago. An extra or changed file stops the start of that model.

### What each profile allows

| Feature | `enterprise`, no `tools` key | `enterprise`, `"tools": []` | `high` |
| --- | --- | --- | --- |
| Chat, documents in a chat | yes | yes | yes |
| Order an image, change, enlarge | yes | no | no |
| Look at existing images | yes | yes | yes |
| Knowledge folders and the agent for a folder (they lie outside the volume) | no | no | no |
| Run a page the model wrote, with its scripts | no | no | no |
| Storyboard, night shift | yes | no | no |
| Dictation, talking with the chat model | yes | no | no |
| Speech, singing and music tools | yes | no | no |
| Video area and video tools | yes | no | no |
| Cut a film from your own files | yes | yes | no |
| Workflows, schedules, text recognition for images and scanned PDFs | no | no | no |
| Pictures you attach to a chat | yes | yes | yes |
| Save workspace content | yes | yes | yes |
| Save one chat or one image as a file | yes | yes | yes |
| Export everything, or several images, as one archive | yes | yes | no |
| Bring in chats from other AI apps | yes | yes | no |
| Pass on or import packages with personas, skills and settings, or skills as files | yes | yes | no |
| Backup under Settings | no | no | no |
| Online search, updates, local API, connections (MCP) | no | no | no |

In Enterprise, the app saves files only inside the encrypted volume; it refuses every other place and does not print. That is a rule of the app, not of macOS: while the volume is open, other programs of the same user can read and copy what is on it (see [below](#what-protects-you-and-what-does-not)). In Standard and Offline, you can save an export anywhere.

## What protects you, and what does not

**In Offline and Enterprise**

- A macOS sandbox denies the server, the models and all their child processes every connection that does not stay on this Mac, over IPv4 and IPv6, and the system's name resolution under every name it has. The server tests this at each start and refuses to run without it.
- The sandbox also closes the ways to have something done outside it: opening files, links or other programs through macOS, Apple events, new background jobs, mounting a file system, attaching a disk image or a RAM disk, and starting Studio's own app program a second time. A volume of a disk that is already connected to the Mac can still be mounted or ejected through macOS: the app needs this to eject the encrypted volume itself when its supervisor is gone. The server and the models also cannot change settings of other programs or talk to sockets outside Studio's folders. For this reason **Show Logs** says in Offline where the logs are, instead of opening the Finder.
- Nothing in the sandbox can write where macOS, a shell or Studio takes programs from later: the app itself, `/Applications`, `/usr/local`, `/opt`, start items and add-on folders in `~/Library`, files and folders in your home folder whose names start with a dot (except `.cache` and `.Trash`), and Studio's folder with the saved mode and the list of approved engine files. If your Studio folder or models folder lies in one of the general places, it stays writable.
- The process of the app window keeps access to the system's DNS socket, because WebKit does not work without it. Its web view therefore sends everything except Studio's own address to a proxy that does not exist. A rule list also blocks every other address, and WebRTC and WebTransport are removed. If the rules cannot be loaded, the window does not open.
- Every two seconds a check looks for connections to outside. If it finds one, it ends that program at once, writes it to the log and stops Studio with a message. Studio also stops if the check fails three times in a row. The security page keeps showing the time of the last finding.
- Look Up, Translate, web search, Share and the Services menu of macOS are missing from the window, because they can hand text to other programs or to the network. In Offline, copy, paste and the spelling check stay.
- Only the window knows the key of the session. Other programs on this Mac get no answer from the server.

**In Enterprise also**

- Copying, dragging, printing and sharing from the window are off, and so are links to other apps, the writing tools of macOS, the context menu and files dropped on the window. A short message in the window says so when you try. Documents open beside the chat as in the other modes, but nothing in them can be selected, and uploaded files and single answers have no download button.
- Studio compares the files of the audio tools with the catalog again before each run. Installed models the policy does not list stay on the disk and are shown as not approved.
- A damaged security log does not hide earlier findings: Studio keeps the damaged file and goes on with a new one.
- **Redact** in the text field finds mail addresses, IBANs, card numbers, typical access keys and values after words such as "password". It does not find names or confidential statements, and it looks at neither attachments nor earlier messages.
- Chats that contain documents, images or knowledge cannot order pictures, because a text could carry hidden instructions.

**Not covered**

- The sandbox lets Studio write in most other places of your user account. A manipulated model program could change a file there that you or another program open or run later, for example a script in a project folder, and that would then run without the sandbox. In Offline this includes the Studio folder, which Standard uses too: its settings, among them the switch and token of the local API. Look at Settings › Local API if you go back to Standard after an incident.
- Programs that listen on this Mac itself (a proxy, SSH, a container service on a port) can be reached from the sandbox and could pass something on.
- During a run, the image engine keeps a small file with its settings in the temporary folder that macOS gives your user account, outside the encrypted volume. Studio removes leftovers at the next start.
- The check every two seconds can miss a very short connection. It does not see system services that work for WebKit. It cannot prove that nothing left the Mac.
- The sandbox cannot tell this Mac's own addresses apart. A program that listens on a network address of the Mac could be reached from the network until the check finds it. Use the macOS firewall or your device management for that.
- While the volume is open, every program of the same user account can read it. Screenshots, screen recording, the clipboard, Time Machine, sync services and removable drives are a matter for macOS and your device management.
- The chained checksums show that somebody edited the log. A person with full rights could still replace the whole log. Copy it regularly to a place that person cannot change. A new file starts at 4 MB; old ones stay and you have to remove them yourself.
- This build is signed only for local use and is not notarized. Set up your own trusted distribution before a rollout.
- Studio relies on `sandbox-exec` and `hdiutil`, which Apple marks as deprecated, and some rules name services of macOS that Apple can rename. The test at each start finds a renamed name resolution, but not every new service. Test each macOS update before you allow it.

## Isolated downloads

The server cannot reach the network. It hands the supervisor a key for this session and the checksum of a catalog file over a local socket; there is no way to pass an address, a path or a text. The supervisor looks the checksum up in the approved list and starts a worker for this one file. The worker has no access to Studio's data, accepts only HTTPS and the hosts of the catalog, and passes the bytes on. The server checks size and checksum again.

An interrupted download goes on in steps of 64 MB. If a transfer ends early, the server asks why, so the message can tell a network problem from a wrong checksum or a refused address. Models that need a license or a login at the source cannot be fetched this way.

## Windows and Linux

Studio starts no weaker mode by itself: if a lock cannot be made or checked, nothing starts and a message says why.

| | Windows | Linux |
| --- | --- | --- |
| Network lock | The server and the models run in an AppContainer without the right to use a network. The window stays outside and gets a proxy that does not exist | The whole app, window included, runs in a user, network and mount namespace of its own. It has only its own loopback |
| Encrypted workspace | a virtual drive (`.vhdx`) with BitLocker, XTS-AES 256 | a folder encrypted by [gocryptfs](https://github.com/rfjakob/gocryptfs) |
| Where it lies | below `%ProgramData%\Cloudfree Studio`, in a folder that only administrators can change | `~/.local/share/cloudfree-studio-enterprise/Workspace.gocryptfs`, whatever `XDG_DATA_HOME` says |
| Passphrase | Windows asks for it in its own dialog and counts wrong attempts. Studio never sees it | as on a Mac: Studio's dialog, at least 16 characters, longer pauses after wrong ones; it goes to `gocryptfs` through standard input |
| Administrator approval | the prompt of User Account Control | `pkexec` |
| Machine policy | `%ProgramData%\Cloudfree Studio\policy.json`, only administrators and SYSTEM may change it and the folders above it | `/etc/cloudfree-studio/policy.json`, owned by root, not writable by others, no links |
| Isolated downloads | a second AppContainer that may only use the internet and sees no data of Studio | a process of its own. With Landlock (kernel 5.13 or later, on in most distributions) it reads only certificates and system libraries and creates or changes no file; before kernel 6.2 it could still empty one. From kernel 6.7 on it also reaches only the ports for HTTPS and name resolution over TCP; UDP is never limited. Without Landlock it still cannot write into a file, start a second process or gain rights, but it could read, rename or delete your files |
| Lock when | idle, sleep, locked screen, another user in front, changed policy | the same, if the desktop reports a locked screen (GNOME and KDE do) |

### What you need

- **Both:** the installed app, not a source installation.
- **Offline on Windows:** Windows 10 or 11, nothing else.
- **Offline on Linux:** a kernel that allows user namespaces. Ubuntu 24.04 and later allow them only to programs with an AppArmor profile. The `.deb` brings one; the AppImage cannot, so use the `.deb` there.
- **Enterprise on Windows:** Pro, Enterprise or Education, because Windows Home cannot create a BitLocker drive. The first start asks an administrator once: `enterprise-setup.ps1` creates the drive and three fixed tasks that attach and detach it. The tasks take no input. It works only if Studio was installed with the `.msi` into the program folder of Windows. With the `.exe`, which installs for one person, programs of that person could change the script an administrator starts, so Studio refuses and says so. A rule of your organization that allows only signed scripts blocks the setup.
- **Enterprise on Linux:** the packages `gocryptfs` and `fuse3`, and `pkexec` for the approval.
- `biometrics` in the policy has no effect: neither system offers this check to Studio. Enterprise does not start and says so instead of ignoring the rule.

### How the locks are checked

- **At every start, on both:** the server tries to leave the lock and refuses to run if it can. On Windows it checks that its AppContainer has no right to use a network and that Windows refuses TCP connections over IPv4 and IPv6. It cannot check UDP this way, because Windows drops UDP without an error. On Linux it also checks that Studio's folder with the saved mode is read-only.
- **While Studio runs, on both:** the check every two seconds looks for connections to outside, as on a Mac. On Windows the starting program does this from outside the AppContainer, because Windows shows the list of connections to no program inside one.
- **Other accounts of the computer:** on Linux they cannot reach the loopback of the lock at all. On Windows the starting program looks whose program connects before it passes a connection into the AppContainer, and closes those of another account. On a Mac the server looks itself, as in Standard ([SECURITY.md](../SECURITY.md)).
- **For every change to Studio:** GitHub Actions tries the locks on Windows Server and Ubuntu, with UDP, name resolution, `curl` and PowerShell, and creates, unlocks and closes an encrypted workspace. These are virtual machines without a graphics card. Nobody has tried the modes on a normal PC yet, with the dialogs of Windows or a desktop session of Linux.

### What is different, and what is not covered

- **Both:** while the workspace is open, every program of the same user account can read it, as on a Mac.
- **Both:** the screenshots, clipboard and backup tools of the system are not Studio's to control.
- **Windows:** the window (WebView2) is outside the AppContainer. It is kept offline by the proxy setting, the rules of the page and a block of every address except Studio's own, not by the lock itself. Microsoft's WebView2 Runtime updates itself through a service of its own.
- **Windows:** a restore accepts only a virtual disk that Windows closed properly. If a backup is refused although it is complete, open and close the original workspace once and make a new one.
- **Windows:** Studio turns off the crash reports of Windows for the server and the models, because they contain parts of the memory. Windows can still write one for some kinds of crash, and for the window. Your organization can switch off Windows Error Reporting.
- **Windows:** if `%ProgramData%\Cloudfree Studio` belongs to an ordinary user, Studio starts in no mode until an administrator removes that folder.
- **Windows:** when you sign out, Windows ends Studio at once. A task of the system then ejects the drive. The test checks that this task is set up, not a real sign-out; to be sure, quit Studio before you sign out.
- **Windows:** Studio opens a workspace, and so a backup of it, only under the Windows account that created it. On another computer this works with the same company account (domain or Entra ID), not with a new local account, even if it has the same name. An administrator can still unlock the file in Windows with its passphrase and copy the data.
- **Windows:** in Offline, folders outside the Studio folder (for example added knowledge folders) cannot be read, so the agent for a folder has nothing to work with, and a link inside the Studio folder stops the start with a message.
- **Windows:** whether a graphics card works inside the AppContainer is not known yet. If it does not, chat runs on the processor.
- **Windows:** the names of files on the drive are encrypted too, but Windows may note names of opened files in its own lists.
- **Linux:** on an X11 desktop, text selected in the window may be available to other programs by a middle click (the PRIMARY selection). Studio does not control this, also not in Enterprise.
- **Linux:** the window needs the session bus of the desktop. A program in the lock that knows how could ask another program of the desktop to act for it outside. The server and the models do not get the addresses of these services. The system bus and the sockets of name resolution, containers (also those of Docker Desktop and Rancher Desktop in the home folder) and virtual machines are hidden, but one that a service creates anew while Studio runs can become visible again.
- **Linux:** in the lock, the start files of your account are read-only: autostart entries, services of the user, profiles of the shells, `~/.ssh`, `~/.local/bin`, the entries of the program menu, the AppImage and Studio's folder with the saved mode. A single file that does not exist yet, a file that is a link, and the folders above are not protected. As on a Mac, a program in the lock can change other files of your account, and what you run from there later runs without the lock.
- **Linux:** because the system bus is hidden, Studio cannot keep the computer awake during long jobs in Offline and Enterprise. Set that in the energy settings.
- **Linux:** in a virtual machine a program could reach the host over a virtual socket (`AF_VSOCK`), which the network lock does not cover on many kernels.
- **Both:** before the computer sleeps, the workspace is not closed. Studio locks right after it wakes up. While it sleeps, the key is in memory, and with hibernation or a swap area that is not encrypted, the key and content can reach the disk. Encrypt the whole drive as well.
- **Both:** the countdown before the idle lock says that running work stops, without naming it.
- **Linux:** a screen locker that does not tell the system is not noticed. The idle time still locks, also if the page hangs or the server has ended.
- **Both:** a small process outside the lock closes the workspace if the supervising process is killed. If both are killed, the workspace stays open until the next start of Studio or a restart of the computer.
- **Linux:** gocryptfs hides the content and the names of the files, but not their number, sizes and dates.
- **Linux:** the AppArmor profile lets every user of the computer make a namespace with Studio's own Python, as the profiles for browsers do.

## Build

On Windows and Linux, `scripts/portable.py` puts the launcher into the package, and the installers contain it.

On a Mac, a portable release build contains the three modes:

```bash
npm --prefix web run build
uv run --no-project --python 3.13 python scripts/portable.py build/Studio --smoke
STUDIO_PORTABLE_RUNTIME="$PWD/build/Studio" ./mac-app/build.sh --release
```

The older separate package is described in [ENTERPRISE.md](ENTERPRISE.md).
