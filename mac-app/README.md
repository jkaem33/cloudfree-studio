# Cloudfree – Mac-App

Eine kleine native Hülle (AppKit + WKWebView) für Cloudfree Studio. Sie läuft nur auf diesem Mac.

## Was sie tut
- **Öffnen:** startet den Server mit `../start.sh` (wie im Terminal) und zeigt `http://localhost:8790`,
  sobald `/api/status` antwortet. Läuft schon ein Studio (z. B. aus dem Terminal), nutzt sie es nur mit.
- **⌘Q:** stoppt den Server sauber (SIGINT wie Ctrl+C), Qwen wird entladen. Läuft gerade ein Bild oder
  warten Aufträge, fragt sie vorher nach. Ein Studio, das sie nicht selbst gestartet hat, lässt sie laufen.
- **⌘W:** versteckt nur das Fenster; ein Klick aufs Dock-Symbol holt es zurück.
- **Menüleiste:** Symbol mit Zustand (Bereit, Qwen geladen, Bild wird gerechnet), „Qwen entladen“, Beenden.
- Ersetzt, was ein Browser von selbst kann: Datei-Auswahl, Downloads (Sichern-Dialog), Mikrofon fürs
  Diktat, Bestätigungsdialoge, Links nach außen (öffnen im Standardbrowser) und Web-Mitteilungen
  (werden zu macOS-Mitteilungen, ein Klick öffnet das Bild).
- Kein Autostart. Daten bleiben in `~/Projekte/studio/`. Protokoll: `~/Projekte/studio/daten/logs/app.log`.

## Bauen und installieren
```bash
./mac-app/build.sh            # baut nach mac-app/build/Cloudfree.app
./mac-app/build.sh --install  # baut und legt sie nach /Applications (alte Version in den Papierkorb)
```
Braucht Xcode bzw. `swiftc`. Neu bauen ist nur nötig, wenn sich `mac-app/` ändert; Änderungen an Studio
selbst (Server, Oberfläche) zeigt die App nach einem Neustart.

Die App ist ad-hoc signiert: auf diesem Mac ohne Warnung, zum Weitergeben bräuchte es eine Developer ID.
Icon und Menüleisten-Symbol kommen aus dem Logo-Kit (`~/Projekte/studio/medien/logo-2026-12-16/kit`).

## Testen ohne das echte Studio
`STUDIO_HOME=<Test-Home>` beim Start setzen (Programm direkt aus `Contents/MacOS/Cloudfree` starten) und
in einer Kopie der App `CloudfreePort` in der Info.plist ändern. `CLOUDFREE_SNAPSHOT=/pfad.png` speichert
4 s nach dem Laden ein Bild des Fensterinhalts.
