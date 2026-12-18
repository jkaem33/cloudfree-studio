# Cloudfree Studio – desktop app for Windows and Linux

A small native shell (Tauri 2: WebView2 on Windows, WebKitGTK on Linux) for Cloudfree Studio, the
counterpart of the Mac app in [`mac-app/`](../mac-app/README.md). It only talks to the Studio server
on the same computer (`localhost`) and never loads anything from the network.

## What it does
- **Open:** starts the server with `start.ps1` (Windows: Windows PowerShell 5.1, no console window)
  or `start.sh` (Linux, its own process group) and shows `http://localhost:<port>` as soon as
  `/api/status` answers. The first start may build the interface, so it waits up to 4 minutes. If a
  Studio is already running (from a terminal, say), the app only attaches to it.
- **Close the window or Quit (tray, File menu, Ctrl+Q):** stops the server cleanly, which unloads the
  chat model. If an image is rendering, jobs are waiting or the chat model is writing or loading, it
  asks first. A Studio the app did not start keeps running.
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
- **Links** to other sites open in the default browser; links inside Studio stay in the window.
  **Downloads** (image export, ZIP) are saved into the Downloads folder (`name (2).png` if the name
  is taken). File pickers are the native ones of the web view.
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
- **Restart after an update:** when the server the app started exits with code **75** (Settings ›
  About & updates › Restart), the app starts it again (within 5 s) and loads Studio anew. `start.ps1`
  passes the server's exit code on. Any other exit keeps the usual behaviour.
- Not in this version: dictation (Mac only), web notifications, autostart, self-updating of the
  app itself, code signing. A new app version comes as a new installer from the release page.

## Where things are
- **STUDIO_HOME** (the same rule as the server, `setup.sh` and `setup.ps1`): `STUDIO_HOME` if set;
  Windows `%LOCALAPPDATA%\CloudfreeStudio`; Linux `~/Projekte/studio` if it already holds
  `data/`, `daten/`, `models/` or `modelle/` (v1.0 installs), else
  `${XDG_DATA_HOME:-~/.local/share}/cloudfree-studio`.
- **Which repo and port:** `<STUDIO_HOME>/desktop.json` = `{"repo": "<absolute repo path>", "port": 8790}`,
  written by setup. A `desktop.json` next to the executable works as well (portable copy).
  `CLOUDFREE_REPO` and `STUDIO_PORT` override both. Without a usable repo the app shows a first-run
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
  `open_log_folder`, `run_diagnostics`, `copy_details`, `choose_repo`); the capability file has no
  remote section, and each command also checks the caller's URL. Studio itself runs as a normal web page without IPC access.
- CSP of the bundled page: `default-src 'self'` and IPC only; no remote URL anywhere (the CI check
  fails on one). Studio keeps the server's own CSP.
- No updater, no telemetry. The HTTP client in the app connects only to `127.0.0.1` / `::1`.

## Build (GitHub Actions only)
`.github/workflows/desktop.yml` builds on `windows-latest` (MSI and NSIS installer) and
`ubuntu-22.04` (AppImage and .deb) with a pinned Rust toolchain, a pinned Tauri CLI and the committed
`Cargo.lock` (`--locked`), runs the unit tests and uploads the installers as artifacts. It never
creates or publishes a release: for a version tag, `.github/workflows/release.yml` calls it and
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
  `sudo apt install ./Cloudfree-Studio_2.0.0_amd64.deb`.
- Compare the files with `SHA256SUMS.txt` from the release.

## Limits
- Untested on real Windows and Linux PC hardware so far: CI builds the installers and runs the unit
  tests, but no window is opened there.
- Linux with NVIDIA drivers: WebKitGTK can show a blank window; the app sets
  `WEBKIT_DISABLE_DMABUF_RENDERER=1` unless it is already set.
- On Linux the server keeps running if the app is killed hard (it runs in its own process group);
  quitting normally always stops a server the app started. On Windows the Job object ends it.
- The zoom shortcuts use the key positions of the US layout (Ctrl+= is the key right of 0 there).
  On other layouts the View menu always works.

## Testing without the real Studio
Start the app with `STUDIO_HOME=<test home>`, `STUDIO_PORT=<free port>` and
`CLOUDFREE_REPO=<repo>`; it then never touches the person's Studio on 8790.
`CLOUDFREE_LANG=en|de` sets the language the app starts with (Studio's setting still wins once it
answers).
