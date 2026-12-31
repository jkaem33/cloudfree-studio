<p align="center"><a href="README.md">English</a> · <b>Deutsch</b></p>

<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/logo-light.svg">
    <img src="docs/assets/logo-light.svg" width="440" alt="Cloudfree Studio">
  </picture>
</h1>

<p align="center">
  Private KI auf deinem eigenen Computer: Chat, Bilder, Video, Stimme und Musik.<br>
  Ohne Konto, ohne Cloud. Auf dem Mac, unter Windows und unter Linux.
</p>

<p align="center">
  <a href="https://github.com/jkaem33/cloudfree-studio/releases/latest"><img src="https://img.shields.io/github/v/release/jkaem33/cloudfree-studio?label=release" alt="Neueste Version"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-blue" alt="Lizenz: Apache 2.0"></a>
  <a href="https://github.com/jkaem33/cloudfree-studio/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/jkaem33/cloudfree-studio/ci.yml?branch=main&label=CI" alt="CI-Status"></a>
</p>

<p align="center">
  <a href="docs/INSTALL.md">Installation</a> ·
  <a href="docs/HARDWARE.md">Hardware</a> ·
  <a href="docs/MANUAL.md">Handbuch</a> ·
  <a href="AGENTS.md">Mit einem KI-Agenten installieren</a> ·
  <a href="SPEC.md">Architektur</a> ·
  <a href="CHANGELOG.md">Änderungen</a>
</p>

https://github.com/user-attachments/assets/b925e0d4-d6bb-49f1-aa9e-b46aeed9b882

<p align="center"><sub>Launch-Trailer: 45 Sekunden, mit Musik. Er zeigt die Oberfläche von Version 3.0 in einer 3D-Szene. Antworten und Bild haben Qwen3.5 und Qwen Image 2.1 Turbo auf einem Mac erzeugt; die Wartezeit auf das Bild ist herausgeschnitten.</sub></p>

Die Dokumentation im Ordner `docs/` ist auf Englisch; die Oberfläche von Studio gibt es auf Englisch und Deutsch.

---

## Was es ist

Cloudfree Studio führt KI-Modelle auf dem Computer aus, vor dem du sitzt. Deine Chats, Dokumente und Bilder bleiben dort.

- **Chat** mit einem lokalen Sprachmodell. Du kannst Dokumente (PDF, auch gescannt, Word, Excel, Text, CSV und Code) und Bilder anhängen, die Dokumente so, wie sie aussehen, neben dem Chat ansehen, Antworten mit Quellen aus deinen eigenen Ordnern bekommen, zu früheren Antworten zurückkehren und nach Word, Excel, Markdown oder HTML exportieren.
- **Bilder:** aus einem Prompt oder einem eigenen Foto in einem Schritt. Dazu Varianten, Retusche, Vergrößern, Storyboards, Projekte und eine Nachtschicht, die eine Liste von Ideen abarbeitet, solange der Computer am Strom hängt.
- **Arbeitsbereich:** Texte und Code vergleichen, Text in Bildern und Scans erkennen, mehrere Schritte nacheinander oder nach Zeitplan ausführen, Bildebenen kombinieren, Clips auf einer Zeitleiste schneiden, Aufnahmen in Text umwandeln, Texte vorlesen lassen, Melodien schreiben.
- **Videos:** kurze Videos, Bilder oder Clips nach einer Vorlage verändern. Videos brauchen einen Mac oder einen x64-PC. Auf dem PC wurden sie nur mit einer Ersatz-Engine getestet, noch nicht mit den echten Modellen und nicht auf einem echten PC.

Was auf deinem Computer läuft, hängt von Arbeitsspeicher und Grafikkarte ab. Die [Hardware-Seite](docs/HARDWARE.md) beschreibt das genau, und die App zeigt bei jedem Modell, ob es passt. Viele Werkzeuge für Video, Stimmen und Musik sind in der App als **Experimentell** gekennzeichnet: Sie funktionieren, machen aber Fehler.

**Privatsphäre.** Das Programm ist nur auf diesem Computer erreichbar, und es gibt keine Telemetrie. Studio nutzt das Internet nur nach einem Klick: um Modelle zu suchen, sie herunterzuladen, nach Updates zu sehen und eines zu installieren. Die fertigen Apps haben außerdem einen [Offline- und einen Enterprise-Modus](docs/MODES.md), die auch das abschalten.

**Gut zu wissen**

- Die Oberfläche gibt es auf Deutsch und Englisch, hell und dunkel. Auf einem deutschen Computer startet ein neues Studio auf Deutsch, sonst auf Englisch. Die Sprache stellst du ganz oben in den Einstellungen um.
- Es ist immer nur ein großes Modell geladen. Nach 15 Minuten ohne Nutzung entlädt Studio das Chatmodell.
- Andere Programme auf dem Computer können das Chatmodell über eine [lokale API](docs/LOCAL-API.md) nutzen (standardmäßig aus).
- Manche Modelle darfst du nicht gewerblich nutzen. Die App zeigt das vor dem Download, und [docs/LICENSES.md](docs/LICENSES.md) nennt alle Lizenzen.

## Bildschirmfotos

<p align="center">
  <img src="docs/assets/demo-de.webp" width="840" alt="Animation: Auf der Startseite wird eine Frage in den Chat getippt und bekommt vom lokalen Qwen-Modell eine Antwort in zwei Sätzen, danach macht der Bildmodus aus einer kurzen Beschreibung das Bild eines schwarzen Panthers in dunklem Wasser und öffnet es.">
</p>

<p align="center"><sub>Die Oberfläche von Version 4.0. Antwort und Bild haben Qwen3.6 35B-A3B und Qwen Image 2.1 Turbo auf einem Mac mit 32 GB erzeugt; hier werden sie abgespielt. Die Wartezeiten sind herausgeschnitten; das Bild dauert etwa eine Minute.</sub></p>

<table>
  <tr>
    <td width="50%"><img src="docs/assets/screenshot-chat-de.webp" alt="Chat-Ansicht: eine Frage zu lokaler KI und Privatsphäre, darunter die Antwort des lokalen Modells und drei Vorschläge für die nächste Frage, im Kopf der Name des Modells."></td>
    <td width="50%"><img src="docs/assets/screenshot-image-de.webp" alt="Bildbetrachter: ein schwarzer Panther mit goldenen Augen in dunklem Wasser, daneben die Schaltfläche Bild ändern, eine Liste mit Ähnliche Bilder, Video daraus machen, Größer machen und Herunterladen, dann der Prompt und eine Beschreibung, die Studio geschrieben hat."></td>
  </tr>
  <tr>
    <td>Chat mit einem lokalen Modell, mit Vorschlägen für die nächste Frage.</td>
    <td>Bilder in Sekunden bis Minuten, danach ändern, vergrößern oder in Bewegung bringen.</td>
  </tr>
  <tr>
    <td colspan="2"><img src="docs/assets/screenshot-video-de.webp" alt="Video-Seite: drei fertige Videos, ein Segelboot am Morgen, ein Panther, der näher kommt, und Dampf über einer Tasse Kaffee, darunter das Feld für den nächsten Clip mit Format und Länge."></td>
  </tr>
  <tr>
    <td colspan="2">Kurze Clips aus einem Satz oder einem Bild und Filme aus deinen eigenen Bildern. Die beiden Clips hat Wan 2.2 auf demselben Mac in 5 und 12 Minuten erzeugt.</td>
  </tr>
</table>

## Schnellstart

**Fertige App.** Ab Version 3.0 gibt es auf der [Release-Seite](https://github.com/jkaem33/cloudfree-studio/releases) eine App, die alles außer den Modellen enthält:

- **Mac** mit Apple-Chip und macOS 15 oder neuer: `Cloudfree-<version>-macOS-arm64.zip`
- **Windows** x64: die `.exe`- oder `.msi`-Datei; **Linux** x64: die `.AppImage`- oder `.deb`-Datei

Die Dateien sind nicht von Apple oder Microsoft signiert, deshalb warnt dich dein System beim ersten Start. [INSTALL.md](docs/INSTALL.md) zeigt, wie du die Datei prüfst und öffnest.

**Aus dem Quellcode, in einer Zeile.** Du brauchst [Node.js](https://nodejs.org) 20 oder neuer und auf dem Mac die Command Line Tools (`xcode-select --install`). Die erste Zeile ist für Mac und Linux, die zweite für Windows PowerShell. Lies ein Skript, bevor du es so ausführst: [install.sh](install.sh), [install.ps1](install.ps1).

```bash
curl -LsSf https://raw.githubusercontent.com/jkaem33/cloudfree-studio/main/install.sh | sh
```

```powershell
irm https://raw.githubusercontent.com/jkaem33/cloudfree-studio/main/install.ps1 | iex
```

**Aus dem Quellcode, Schritt für Schritt** (Mac und Linux; für Windows siehe [INSTALL.md](docs/INSTALL.md#5-set-up)):

```bash
git clone https://github.com/jkaem33/cloudfree-studio.git
cd cloudfree-studio
./setup.sh
./start.sh
```

Öffne dann `http://localhost:8790`. Das Setup wählt Modelle, die zu deinem Computer passen. Das sind etwa 42 GB auf einem Mac mit 32 GB, 12 bis 16 GB auf einem PC mit Grafikkarte und 2 GB auf einem PC ohne.

**Mit einem KI-Agenten:** Gib ihm dieses Repository und sag „Set up Cloudfree Studio“. In [AGENTS.md](AGENTS.md) steht jeder Schritt und was er dich fragen muss.

**Erste Schritte:** Das [Handbuch](docs/MANUAL.md) (auf Englisch) beginnt mit dem ersten Chat und dem ersten Bild.

## Hardware

| | Chat, Wissen, Diktat | Bilder | Video | Getestet |
|---|---|---|---|---|
| Mac mit Apple-Chip, ab 32 GB | ja | ja | ja | auf einem MacBook Air M5 mit 32 GB |
| Mac mit Apple-Chip, 8–24 GB | mit kleineren Modellen | je nach Arbeitsspeicher | je nach Arbeitsspeicher | nein |
| Windows 10/11 oder Linux, x64 | ja | ja; ohne Grafikkarte langsam | ja; ohne Grafikkarte dauert ein Clip Stunden | nur in GitHub Actions, ohne Grafikkarte; Video nur mit einer Ersatz-Engine |
| Windows 11, arm64 | ja, auf dem Prozessor | ja, sehr langsam | ja; ein Clip dauert Stunden | nur in GitHub Actions, mit winzigen Modellen; Video gar nicht |
| Mac mit Intel-Prozessor | ja, auf dem Prozessor | ab macOS 26, langsam | ab macOS 26; ein Clip dauert Stunden | nur in GitHub Actions, mit winzigen Modellen; Video gar nicht |
| Linux, arm64 | ja, auf dem Prozessor | ja, langsam | ja; ein Clip dauert Stunden | nur in GitHub Actions, mit winzigen Modellen; Video gar nicht |
| 32-Bit-Windows | nein | nein | nein | – |

Nur 32-Bit-Windows bleibt eine Lücke: Keine der Engines hat einen Build dafür, und ein 32-Bit-Programm kann höchstens 4 GB Arbeitsspeicher nutzen. Das ist zu wenig für diese Modelle.

Auf einem echten PC mit Grafikkarte lief Studio noch nie. Wenn du es ausprobierst, [erzähl uns](https://github.com/jkaem33/cloudfree-studio/issues/new?template=worked.yml) bitte, wie es lief.

## Aufbau

```
server/     Python-Server (FastAPI): Chat, Bilder, Modelle, Speicher- und Akkulogik
  src/studio_server/catalog.json   der Katalog: jedes Modell und jede Engine mit Quelle, Größe und sha256
web/        Oberfläche (React, TypeScript), wird nach server/static gebaut
mac-app/    native Mac-App (Swift)
desktop/    Desktop-App für Windows und Linux (Tauri), wird nur in GitHub Actions gebaut
scripts/    portabler Build, Sicherheitsmodi, Prüfungen, CI-Helfer
setup.sh, setup.ps1     installieren, Modelle laden, aktualisieren
start.sh, start.ps1     Start aus dem Terminal
```

Deine Daten liegen nicht im Repository, sondern in einem eigenen Ordner, auf dem Mac in `~/Projekte/studio`. Siehe [INSTALL.md](docs/INSTALL.md#4-choose-a-storage-location-optional).

## Dokumentation

Die Dokumente sind auf Englisch. Zum Benutzen:

- [docs/INSTALL.md](docs/INSTALL.md) – installieren, aktualisieren, entfernen
- [docs/MANUAL.md](docs/MANUAL.md) – jede Funktion, Schritt für Schritt
- [docs/HARDWARE.md](docs/HARDWARE.md) – was wo läuft
- [docs/MODES.md](docs/MODES.md) – Standard, Offline und Enterprise in den fertigen Apps
- [docs/LOCAL-API.md](docs/LOCAL-API.md) – das Chatmodell aus anderen Programmen nutzen
- [docs/LICENSES.md](docs/LICENSES.md) – Lizenzen der Modelle und Engines
- [SECURITY.md](SECURITY.md) – was geschützt ist, was übers Netz geht, wie du ein Problem meldest
- [SUPPORT.md](SUPPORT.md) – wo du fragen kannst
- [CHANGELOG.md](CHANGELOG.md) – was sich geändert hat

Zum Entwickeln:

- [CONTRIBUTING.md](CONTRIBUTING.md) und [AGENTS.md](AGENTS.md) – Arbeiten am Code
- [SPEC.md](SPEC.md) – Architektur und Verhalten im Detail
- [DESIGN.md](DESIGN.md), [PRODUCT.md](PRODUCT.md) – Gestaltungsregeln, Produktentscheidungen
- [docs/CI.md](docs/CI.md), [docs/RELEASING.md](docs/RELEASING.md) – automatische Prüfungen und Releases
- [mac-app/README.md](mac-app/README.md), [desktop/README.md](desktop/README.md) – die beiden Apps
- [docs/ENTERPRISE.md](docs/ENTERPRISE.md) – ein älteres, eigenes Paket für Organisationen
- [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) – was in den Release-Dateien steckt
- [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)

## Lizenz

Studios eigener Code steht unter der [Apache License 2.0](LICENSE); siehe auch [NOTICE](NOTICE). Die Namen „Cloudfree“ und „Cloudfree Studio“ und das Logo gehören nicht dazu. Die Release-Dateien enthalten auch Bibliotheken anderer Projekte, einige davon unter der GPL. Ab 3.0 wird deshalb jedes Paket als Ganzes unter der GPL-3.0 weitergegeben, mit dem Quelltext daneben: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Für die Nutzung gibt es keine Bedingungen. Modelle und Engines haben eigene Lizenzen: [docs/LICENSES.md](docs/LICENSES.md). Rechtlich maßgeblich sind die englischen Lizenztexte.
