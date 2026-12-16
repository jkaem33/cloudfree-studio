# Cloudfree – Mac app

A small native shell (AppKit + WKWebView) for Cloudfree Studio. It runs on this Mac only.

## What it does
- **Open:** starts the server with `../start.sh` (just like the terminal) and shows `http://localhost:8790`
  as soon as `/api/status` answers. If a Studio is already running (from the terminal, say), the app only
  attaches to it.
- **⌘Q:** stops the server cleanly (SIGINT, like Ctrl+C), which unloads Qwen. If an image is rendering or
  jobs are waiting, it asks first. A Studio it did not start itself keeps running.
- **⌘W:** only hides the window; clicking the Dock icon brings it back.
- **Menu bar:** an icon with the current state (ready, Qwen loaded, rendering), "unload Qwen" and Quit.
- Provides what a browser does on its own: file pickers, downloads (save dialog), microphone access for
  dictation, JavaScript dialogs, external links (opened in the default browser) and web notifications
  (turned into macOS notifications; clicking one opens the image).
- No autostart. Data stays in `~/Projekte/studio/`. Log: `~/Projekte/studio/daten/logs/app.log`.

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
Set `STUDIO_HOME=<test home>` at launch (start the binary directly from `Contents/MacOS/Cloudfree`) and change
`CloudfreePort` in the Info.plist of a copy of the app. `CLOUDFREE_SNAPSHOT=/path.png` saves an image of the
window content 4 s after the page has loaded.
