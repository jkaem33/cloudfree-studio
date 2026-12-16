# Änderungen

Format nach [Keep a Changelog](https://keepachangelog.com/de/1.1.0/). Versionen folgen [SemVer](https://semver.org/lang/de/), sobald es Releases gibt.

## [Unveröffentlicht]

### Neu
- **Mac-App „Cloudfree“** (`mac-app/`): eigenes Fenster, startet und stoppt den Server, Menüleisten-Status mit „Qwen entladen“, macOS-Mitteilungen, Downloads, Datei-Auswahl und Mikrofon fürs Diktat.
- **Name und Marke:** Cloudfree Studio mit Logo „C mit Pixel“; Farben Graphit, Weiß und Signalblau.
- **Barrierefreiheit:** Menüs zeigen volle Namen und bleiben im Fenster, Fokus bleibt in Menüs und Dialogen nutzbar, Hinweise mit „Rückgängig“ sind sichtbar und werden angesagt; axe-core ohne Verstöße.
- **Wissen:** Helfer-Modell schreibt Prompts parallel zum Rendern, Bilder im Chat, Diktat mit Whisper, Bildbeschreibungen im Leerlauf, Antworten aus eigenen Ordnern mit Quellen, Bildkritik.
- **Großes:** Bilder direkt aus dem Chat bestellen, Storyboards, feste Figuren-Seeds, Projekte, Nachtschicht.
- **Bedienung:** Befehlspalette ⌘K, Tastaturkürzel, Viewer-Zoom, Mehrfachauswahl, Restzeit mit Wärmemodell, ehrliche Speicheranzeige, verschiebbare und pausierbare Warteschlange, Einstellungsseite.
- **Bild:** Final als Verfeinerung des Entwurfs (~70 s statt ~4 min), Varianten ×4, Formate, Hochskalieren mit Real-ESRGAN, PNG-Metadaten, Favoriten, Suche, Papierkorb mit Rückgängig, Fotos und Figuren, Ändern und Retusche, Stil-Bausteine, Prompt-Verlauf.
- **Chat:** Grundanweisung, Antwortstil, Personas, Notizen, KI-Titel, Prompt-Cache (erstes Token bis 45× schneller), Suche, Anheften, Code und Formeln, Dokumente.
- **Betrieb:** nur auf diesem Mac (localhost), Integritätsprüfung von Engine und Modellen, Wachhalten während Aufträgen, Akku-, Speicher- und Platz-Logik, „Später rechnen“, Engine-Update mit Prüfung, Export, Diagnose, abgerissene Antworten fortsetzen.
- **Einrichtung:** `setup.sh` lädt Engine und Modelle mit fester Revision und sha256-Prüfung; Anleitung für Menschen ([docs/INSTALLATION.md](docs/INSTALLATION.md)) und KI-Agenten ([AGENTS.md](AGENTS.md)).

### Geändert
- Qwen wird nach 15 Minuten Leerlauf automatisch entladen und lässt sich von Hand entladen.
- Bild-Engine: nur noch die Draw Things Engine (mflux entfernt, nach Vergleich 1,7× bzw. 2× schneller).

### Behoben
- Ctrl+C beendet den Server ohne Traceback.
- Die Modell-Pille blieb in Hintergrundfenstern auf alter Breite stehen.

## Anfang (16.12.2026)

- Lokaler Chat mit Qwen3.6 35B-A3B (MLX) und Bildgenerierung mit Qwen Image 2.1 über `draw-things-cli`.
