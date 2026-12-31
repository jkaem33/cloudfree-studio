# Cloudfree – Mac app

A small native shell (AppKit + WKWebView) for Cloudfree Studio. It only talks to the Studio server on the same Mac (`localhost`).

There are two builds of it:

- **From your repo** (`./mac-app/build.sh`, below): starts the server from the repo it was built in. It has no security modes.
- **The packaged app** from the release page: contains its own Python, the server and the interface, and starts through `scripts/studio_modes.py` in one of three [security modes](../docs/MODES.md). It needs macOS 15 or later. How it is built: [docs/RELEASING.md](../docs/RELEASING.md#portable-build).

## What it does
- **Open:** starts the server with `../start.sh` (just like the terminal) and shows `http://localhost:8790`
  as soon as `/api/status` answers. If a Studio is already running (from the terminal, say), the app only
  attaches to it.
- **⌘Q:** stops the server cleanly (SIGINT, like Ctrl+C), which unloads the chat model. If something would
  be cut off, or the page holds work that is not saved, it asks first, with the sentences `/api/status` gives in
  `closing`. A Studio it did not start itself keeps running. `kill <pid>` (SIGTERM) quits the same way.
- **Dock icon:** a bar shows the progress of the running image. The page reports only the number (`DockProgress.swift`, `web/src/lib/dock.ts`).
- **Light and dark:** title bar, start screen and recovery screen follow the theme chosen in Studio, or macOS if Studio is
  set to that. The page reports the choice (`ThemeBridge`), and the app remembers it (`CloudfreeTheme`) for its start screen.
- **Files:** a document or picture opened with the app in the Finder or dropped on the Dock icon is attached to a new chat, and
  nothing is sent (`application(_:open:)`, `web/src/lib/openedFiles.ts`). Enterprise refuses it. In the packaged app
  this works only while Studio is open: there the program macOS starts first makes way for `scripts/studio_modes.py`,
  and a file that came with the start does not reach the window.
- **⌘W:** only hides the window; clicking the Dock icon brings it back.
- **If the server does not start:** a recovery screen instead of a bare error. It says what failed, shows the
  last 40 lines of `app.log` (selectable, scrollable) and offers **Try Again** (Return), **Open Log Folder**
  (shows the log in the Finder), **Run Diagnostics** and **Copy Details**. Diagnostics use the server's
  `GET /api/diagnose` if a Studio answers on the port (127.0.0.1 only, 3 s); otherwise the app checks on its own:
  the port (free, Studio, or another program), the repo and `start.sh`, `uv` on the PATH the app gives the
  server, `server/.venv`, the interface build (`server/static` or `STUDIO_STATIC_DIR`), whether `STUDIO_HOME` is
  writable and at least 1 GB of free disk space. Every result says "OK" or "Problem" in words. Copy Details puts
  app version, macOS, chip, port, paths (home folder as `~`), the failure, the diagnostics and the log lines on
  the clipboard for a bug report. VoiceOver announces the failure and each result.
- **Restart:** when a server the app started exits with code **75** (after an update or a restore), the app
  starts it again at once and reloads the page when it answers. If the server ends unexpectedly, the Standard
  mode starts it again once within five minutes. In Offline and Enterprise, code **76** (a connection to the
  outside was found) and **77** (the check failed three times) end in a message instead. There every server start gets
  a new session key and a new page: the page of a server that has ended is closed, so it never asks another program
  that took the port. The server proves with a signature over a fresh random value that it holds the key.
- **Menu bar:** an icon with the current state (ready, chat model loaded, rendering), "Unload Chat Model" and Quit.
- Provides what a browser does on its own: file pickers, downloads (save dialog), microphone access for
  dictation, JavaScript dialogs, external links (opened in the default browser after a click) and web notifications
  (turned into macOS notifications; clicking one opens the image). A picture alone (`/media/`) never loads in the window,
  and Reload leads to the start page of Studio if the window shows anything else.
- No autostart. Data stays in `~/Projekte/studio/` (or `STUDIO_HOME`). The app never downloads anything itself; models are managed on Studio's Models page. Log: `app.log` in the server's log folder,
  `daten/logs/` in existing installs (German folder layout) and `data/logs/` in new ones.

## Language
The app's own texts (menus, menu bar item, start and error screen, quit and save alerts) are English by default
and German when Studio is set to German. They follow, strongest first:
1. the language the Studio page in the window shows: the page reports it on load (if a language was chosen in
   the app) and on every change (window event `studio:lang`), so switching in Studio's settings switches the menus
   at once;
2. the Studio setting `language` from `GET /api/status`, read after the server answers and whenever the menu bar
   item opens;
3. the last language seen (app defaults key `CloudfreeLanguage`), so the start screen is right before the server
   answers;
4. otherwise the first preferred language of macOS (German if it is German, else English).

All texts live in `Sources/L10n.swift` (`Text`). Items macOS adds itself (Writing Tools, AutoFill, Start Dictation,
Emoji & Symbols, the window list, file panels) and the microphone prompt (`Resources/*.lproj/InfoPlist.strings`)
follow the macOS language, not the Studio setting.

## Build and install
```bash
./mac-app/build.sh            # builds into mac-app/build/Cloudfree.app
./mac-app/build.sh --install  # builds and puts it into /Applications (the old version goes to the Trash)
```
Needs Xcode or the Command Line Tools (`swiftc`). Rebuilding is only needed when `mac-app/` changes; changes
to Studio itself (server, interface) show up after restarting the app.

The app is ad-hoc signed: it runs on this Mac without a warning, but redistributing it would need a
Developer ID. The icon and the menu bar symbol come from the logo kit.

## Testing without the real Studio
Set `STUDIO_HOME=<test home>` at launch (start the binary directly from `Contents/MacOS/Cloudfree`) and, in the
Info.plist of a copy of the app, change `CloudfreePort` and `CFBundleIdentifier` (e.g. `local.cloudfree.studio.test`,
so the copy has its own defaults and web storage); re-sign the copy with `codesign --force --sign - <copy>.app`.
`CloudfreeRepoPath` may point to a folder whose `start.sh` starts a test server. Test-only switches (the first three do
nothing in Offline and Enterprise, because they write what the window shows to a file):
- `CLOUDFREE_SNAPSHOT=/path.png` saves an image of the window content 4 s after the page has loaded, or of the
  recovery screen 4 s after a start failure. To see it, point `CloudfreeRepoPath` at a folder whose `start.sh`
  prints a few lines and exits with an error.
- `CLOUDFREE_TEST_DIAGNOSE=1` runs the diagnostics on the recovery screen at once; the menu dump then also has
  the diagnostics and the Copy Details text (`== details`), without touching the clipboard.
- `CLOUDFREE_MENU_DUMP=/path.txt` writes the language, all menu titles and the start screen text at launch, after a
  start failure and after each language change.
- `CLOUDFREE_LANG=en|de` sets the language the app starts with (Studio's setting still wins once it answers).
- `CLOUDFREE_TRIAL=1` keeps nothing: the page gets a store in memory, and the app remembers neither the language, the
  theme nor the place of its window. A changed `HOME` is not enough, because WebKit and the app defaults always take the ones of the
  account. The list of blocked addresses in Offline goes into the temporary folder of the app. `scripts/app_smoke.py`
  uses the switch and checks that nothing for this app has changed in the Library. It does nothing in Enterprise, which
  keeps no store anyway.

Quit the copy with `kill <pid>` (SIGTERM): it then behaves like ⌘Q.
