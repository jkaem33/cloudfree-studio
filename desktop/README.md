# Cloudfree Studio – desktop app for Windows and Linux

A small native shell (Tauri 2: WebView2 on Windows, WebKitGTK on Linux) for Cloudfree Studio, the
counterpart of the Mac app in [`mac-app/`](../mac-app/README.md). It only talks to the Studio server
on the same computer (`localhost`) and loads nothing from the network itself. The installers contain the server,
Python and the interface (`scripts/portable.py`); a repo and setup are not needed.

## What it does
- **Open:** starts the server with `start.ps1` (Windows: Windows PowerShell 5.1, no console window)
  or `start.sh` (Linux, its own process group) and shows `http://localhost:<port>` as soon as
  `/api/status` answers. The first start may build the interface, so it waits up to 4 minutes. If a
  Studio is already running (from a terminal, say), the app only attaches to it.
- **Close the window or Quit (tray, File menu, Ctrl+Q):** stops the server cleanly, which unloads the
  chat model. If something would be cut off, or the page holds work that is not saved, it asks first,
  with the sentences `/api/status` gives in `closing` (what goes on with the next start, what is lost).
  A Studio the app did not start keeps running.
  - The app asks the server to stop with `POST /api/app/shutdown` and a token only it knows
    (`STUDIO_SHUTDOWN_TOKEN`, 32 random bytes, passed to the server it starts), then waits up to 20 s.
  - If that does not work: Linux sends SIGINT to the server's process group, SIGTERM after 15 s and
    SIGKILL after 5 more. Windows ends the server's Job object.
  - On Windows the server and everything it starts (uv, Python, llama-server, sd-cli) run in a Job
    object that ends with the app, so nothing keeps running if the app crashes.
- **Tray:** a status line (ready, chat model loaded, rendering, starting, not reachable), "Open
  Cloudfree Studio", "Unload Chat Model", "Open in Browser", "Show Logs" and Quit. On Linux the tray
  needs `libayatana-appindicator3-1` (the .deb depends on it); without it the app works without a tray.
- **Window menu:** File (Open in Browser, Show Logs, Quit) and View (Reload Ctrl+R, Zoom In Ctrl+=,
  Zoom Out Ctrl+-, Actual Size Ctrl+0, Full Screen F11). F5 reloads as well. Studio's own shortcuts
  (Ctrl+K, Ctrl+1, Ctrl+2, Ctrl+,) are never taken by the app.
- **Links** to other sites open in the default browser, but only links that ask for a new window, as all of Studio's do;
  links inside Studio stay in the window. A picture alone (`/media/`) never loads there, and Reload leads to the start
  page of Studio if the window shows anything else.
  **Downloads** (image export, ZIP) are saved into the Downloads folder (`name (2).png` if the name
  is taken). Studio's page says so, also that a large file is on its way, with **Open folder** (an address the app takes
  for itself, `DOWNLOADS_PATH`). File pickers are the native ones of the web view.
- Single instance: starting the app again brings the open window to the front.
- **If the server does not start:** the bundled page becomes a recovery screen (the same as the Mac
  app's): what failed, the last 40 lines of `app.log`, **Try Again** (also Enter), **Open Log Folder**,
  **Run Diagnostics** and **Copy Details**. Diagnostics use the server's `GET /api/diagnose` if a
  Studio answers on the port (loopback only, 3 s); otherwise the app checks the port, the repo and
  its start script, `uv` on the PATH it gives the server, `server/.venv`, the interface build
  (`server/static` or `STUDIO_STATIC_DIR`), whether `STUDIO_HOME` is writable and at least 1 GB of
  free disk space. Each result says "OK" or "Problem" in words. Copy Details copies app version,
  system, processor, port, paths (home folder as `~`), the failure, the diagnostics and the log
  lines; if the web view does not allow the clipboard, the text is shown to select and copy by hand.
- **Restart after an update** (every mode): when the server the app started exits with code **75** (Settings ›
  About & updates › Restart), the app starts it again (within 5 s) and loads Studio anew. `start.ps1`
  passes the server's exit code on.
- **If the server crashes** (Standard): the app starts it again once. After a second crash within five minutes
  the recovery screen says so and the person decides, like in the Mac app.
- Not tried yet: dictation in this app. The server supports it; whether the web view lets the page use
  the microphone was not checked. In a browser at `http://localhost:8790` recording is available.
- Not in this version: web notifications (Studio's settings say so), autostart, self-updating of the
  app itself, code signing. A new app version comes as a new installer from the release page.

## Security modes (Offline, Enterprise)
What the modes promise is in [docs/MODES.md](../docs/MODES.md); this is the part of the window.
- **Start:** a packaged app hands over to the mode supervisor that came with it (`Studio/studio_modes.py`, run by
  `Studio/runtime`). On Linux the process becomes the supervisor, on Windows it starts it and ends. The supervisor
  locks the network, opens the encrypted workspace and starts the app again with `STUDIO_UNIFIED=1`, `STUDIO_MODE`,
  `STUDIO_HOME`, `STUDIO_PINNED` and `STUDIO_POLICY`. If a packaged app misses its supervisor, or the mode is unknown,
  it says so and ends; it never opens as Standard instead. `CLOUDFREE_REPO` or a build without a server skips the
  supervisor and runs as Standard (`src/modes.rs`).
- **Dialogs:** `--studio-dialog <kind> [details]` shows one dialog of the supervisor (passphrase, mode, backup,
  notices), writes the answer to stdout and ends with 0, 2 (cancelled) or 1 (`src/dialog.rs`, `ui/dialog.html`). A
  passphrase goes from the page to that pipe and nowhere else. `--studio-auth` ends with 3: no fingerprint reader or
  face camera is used here. `CLOUDFREE_FOCUS=1` brings the open window to the front and ends.
- **Two pipes** (`src/channel.rs`): the window writes at most one line, `switch:<mode or action>`, and then ends with 0;
  it reads `lock` and `policy`. The end of that pipe means that the supervisor is gone, and the window ends too.
  The page asks for a change through the server, which the app polls every second (`GET /api/app/pending`).
- **Offline and Enterprise:** the ports are 8886 and 8884. The app makes a session key for every server it starts, sets
  it as an HttpOnly cookie for `http://127.0.0.1:<port>` and sends it only to a server that signed a fresh random value
  with it (HMAC-SHA-256, `GET /api/enterprise/proof`), so repeating an earlier answer does not help. It never
  attaches to a server it did not start, opens no browser and does not start a crashed server again by itself.
  On Windows the server runs in an AppContainer (`modes_windows.py serve`) and the web view, which stays outside, gets
  a proxy that does not exist, with Studio's address as the only exception. On Linux the whole app is inside the lock.
- **Enterprise:** private web view, downloads go into the workspace, and copy, drag and drop, print and the context menu
  are off (`scripts/enterprise.js`). Studio's page locks after `idle_minutes` without input. If it cannot (the server
  ended, the page hangs), the app locks 30 s later by itself (`watch_idle` in `src/shell.rs`). It does not see input
  inside the preview of a chat, except the click that goes into it.
- **Exit codes:** 0 as asked, 78 if Windows refused the lock (the supervisor shows why).
- **The .deb** installs an AppArmor profile (`linux/cloudfree-studio.apparmor`) where the system knows
  `/etc/apparmor.d/abi/4.0`, and removes it again (`deb/`). Ubuntu 24.04 needs it for the lock. An AppImage cannot bring
  it, so Offline and Enterprise do not start from one there. The package recommends `gocryptfs`, `fuse3` and `pkexec`.

## Where things are
- **STUDIO_HOME** (the same rule as the server, `setup.sh` and `setup.ps1`): `STUDIO_HOME` if set;
  Windows `%LOCALAPPDATA%\CloudfreeStudio`; Linux `~/Projekte/studio` if it already holds
  `data/`, `daten/`, `models/` or `modelle/` (v1.0 installs), else
  `${XDG_DATA_HOME:-~/.local/share}/cloudfree-studio`.
- **Which server and port:** the app uses the server from its own resources (`Studio/`). Only `CLOUDFREE_REPO`
  is stronger, and not in Offline and Enterprise: there the server that came with the app always wins. A build without
  that folder reads `<STUDIO_HOME>/desktop.json` =
  `{"repo": "<absolute repo path>", "port": 8790}`, written by setup. A `desktop.json` next to the executable works as well (portable copy).
  `STUDIO_PORT` overrides the port. Without a server the app shows a first-run
  page with "Choose Folder …" and writes `desktop.json` itself.
- **Log:** `app.log` in the server's log folder (`data/logs/`, or `daten/logs/` in installs with the
  German folder layout): the app's own lines and the server output. Rotated at start above 1 MB
  (one `app.log.1` is kept).
- **The app's own state** (`state.json` in the app config folder, e.g.
  `%APPDATA%\local.cloudfree.studio\` or `~/.config/local.cloudfree.studio/`): last language, window
  size, page zoom. Nothing of the Studio data.

## Language
The app's own texts (menus, tray, start/error/first-run page, quit and save dialogs) are English by
default and German when Studio is set to German. They follow, strongest first: the Studio setting
`language` from `GET /api/status` (read at start and every 5 s), the last language seen, then the
language of the operating system. All texts live in `src-tauri/src/l10n.rs`; the bundled page gets
them from the app (`get_view`), it has no dictionary of its own.

## Security
- Only the bundled page (`ui/`) may use the app's commands (`get_view`, `retry`, `open_log`,
  `open_log_folder`, `run_diagnostics`, `copy_details`, `choose_repo`, and those of `ui/dialog.html` in the dialog process); the capability file has no
  remote section, and each command also checks the caller's URL. Studio itself runs as a normal web page without IPC access.
- CSP of the bundled page: `default-src 'self'` and IPC only; no remote URL anywhere (the CI check
  fails on one). Studio keeps the server's own CSP.
- No updater, no telemetry. The HTTP client in the app connects only to `127.0.0.1` / `::1`.

## Build (GitHub Actions only)
`.github/workflows/desktop.yml` stages the portable server and builds on `windows-latest` (MSI and NSIS installer) and
`ubuntu-22.04` (AppImage and .deb) with a pinned Rust toolchain, a pinned Tauri CLI and the committed
`Cargo.lock` (`--locked`), runs the unit tests, proves the locks of the security modes on both systems
(`scripts/ci/modes_*_check.py`), installs and removes the .deb on Ubuntu 22.04 and 24.04, opens the installed app of the
.msi and the .deb once with its own server and closes its window (`scripts/ci/desktop_start_check.py`), and uploads the
installers as artifacts. It never creates or publishes a release: for a version tag, `.github/workflows/release.yml` calls it and
attaches the installers only after every check has passed (see [docs/RELEASING.md](../docs/RELEASING.md)).

Nothing here is built on a developer Mac (no Rust, no Tauri CLI there). To build locally on Windows
or Linux anyway: install Rust and the Tauri prerequisites, then `cd desktop/src-tauri && cargo
install tauri-cli --version 2.13.1 --locked && cargo tauri build -- --locked`.

`Cargo.lock` comes from the first CI build (identical on Windows and Linux). After changing a
dependency in `Cargo.toml`, let CI produce a new one (drop `--locked` for one run) and commit it.

## Unsigned installers
The installers are not code-signed.
- **Windows:** SmartScreen shows "Windows protected your PC" for a new, unsigned download: "More
  info" › "Run anyway". The NSIS installer installs for the current user without admin rights; the
  MSI installs for all users. WebView2 is part of Windows 11 and current Windows 10; where it is
  missing, the installer downloads Microsoft's WebView2 bootstrapper (this needs the network once).
- **Linux:** the AppImage needs `chmod +x` before the first start; the .deb installs with
  `sudo apt install ./Cloudfree-Studio_<version>_amd64.deb`.
- Compare the files with `SHA256SUMS.txt` from the release.

## Limits
- Untested on real Windows and Linux PC hardware so far. In CI the installed app opens once in Standard on both systems and
  must show Studio's page and leave nothing behind (`scripts/ci/desktop_start_check.py`). Offline, Enterprise and the
  dialogs are opened only on Linux, with a fake Studio (`tests/smoke_linux.sh`, `tests/smoke_modes.sh`). Nobody looks at
  the window there, and the AppImage and the .exe installer are not started.
- Linux with NVIDIA drivers: WebKitGTK can show a blank window; the app sets
  `WEBKIT_DISABLE_DMABUF_RENDERER=1` unless it is already set.
- On Linux the server keeps running if the app is killed hard (it runs in its own process group);
  quitting normally always stops a server the app started. On Windows the Job object ends it.
- The zoom shortcuts use the key positions of the US layout (Ctrl+= is the key right of 0 there).
  On other layouts the View menu always works.

## Testing without the real Studio
Start the app with `STUDIO_HOME=<test home>`, `STUDIO_PORT=<free port>` and
`CLOUDFREE_REPO=<repo>`; it then never touches the person's Studio on 8790. With `STUDIO_UNIFIED=1` and `STUDIO_MODE=offline`
a build without a server of its own opens as the window of that mode, but without the lock, which only the supervisor
makes.
`CLOUDFREE_LANG=en|de` sets the language the app starts with (Studio's setting still wins once it
answers).
