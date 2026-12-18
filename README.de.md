<p align="center"><a href="README.md">English</a> · <b>Deutsch</b></p>

<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/logo-light.svg">
    <img src="docs/assets/logo-light.svg" width="440" alt="Cloudfree Studio">
  </picture>
</h1>

<p align="center">
  Private KI auf deinem eigenen Computer: mit einem lokalen Sprachmodell chatten und Bilder erzeugen –<br>
  offline, ohne Konto, ohne Cloud. Auf dem Mac, unter Windows und unter Linux.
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

<p align="center">
  <img src="docs/assets/demo-de.webp" width="840" alt="Animation: Eine Frage im Chat bekommt vom lokalen Qwen-Modell eine Antwort in zwei Sätzen, danach macht der Bildmodus aus einer kurzen Beschreibung eines Leuchtturms bei Sonnenuntergang einen Entwurf.">
</p>

<p align="center"><sub>Aufgenommen in einem lokalen Studio: Die Chat-Antwort kommt vom kleinen Qwen3.5 4B auf einem Mac. Das Bild ist ein Platzhalter aus Studios Test-Engine, damit die Aufnahme ohne Bildmodell auskam; echte Entwürfe kommen von Qwen Image 2.1 oder den Bildmodellen für PCs.</sub></p>

Die Dokumentation im Ordner `docs/` ist auf Englisch; die Oberfläche von Studio gibt es auf Englisch und Deutsch.

---

## Was es ist

Cloudfree Studio ist ein Arbeitsplatz für zwei Dinge, die sonst meist in der Cloud passieren:

- **Chat** mit einem lokalen Sprachmodell: Denken an/aus, Personas und Antwortstile, Dokumente und Bilder im Chat, Diktat mit Whisper (Mac) und Antworten aus deinen eigenen Ordnern mit Quellen. Auf einem Mac mit Apple-Chip läuft der Chat mit [MLX](https://github.com/ml-explore/mlx) (Standard: Qwen3.6 35B-A3B, 4 Bit). Unter Windows und Linux laufen GGUF-Modelle mit [llama.cpp](https://github.com/ggml-org/llama.cpp), in dem Build, der zur Grafikkarte passt (CUDA, Vulkan oder CPU).
- **Bilder:** auf dem Mac mit Qwen Image 2.1 über die [Draw Things Engine](https://github.com/drawthingsai/draw-things-community) (`draw-things-cli`); unter Windows und Linux über [stable-diffusion.cpp](https://github.com/leejet/stable-diffusion.cpp) mit Z-Image Turbo, FLUX.2 klein 4B oder Qwen Image 2.1. Ein schneller Entwurf, ein Final als Verfeinerung, Varianten, Hochskalieren, Retusche, Storyboards, Projekte und eine Nachtschicht, die die Warteschlange abarbeitet, solange der Computer am Strom hängt.

Alles läuft auf dem Computer, auf dem es installiert ist. Der Server lauscht nur auf `127.0.0.1`/`::1`, und es gibt keine Telemetrie. Das Netz nutzen nur `setup.sh` / `setup.ps1`, Downloads, die du selbst im Modell-Manager der App startest, und „Nach Updates suchen“, wenn du darauf klickst; Studio selbst läuft offline. Text- und Bildmodelle teilen sich den Arbeitsspeicher: Studio hält immer nur ein großes Modell geladen und entlädt das Chatmodell nach 15 Minuten ohne Nutzung.

Andere Programme auf demselben Computer, etwa Editoren und Skripte, können das Chatmodell über eine optionale [OpenAI-kompatible lokale API](docs/LOCAL-API.md) mit Token nutzen (standardmäßig aus). Chats lassen sich als Markdown oder als eine einzelne, in sich geschlossene HTML-Datei exportieren.

Die Oberfläche ist standardmäßig Englisch, Deutsch lässt sich einstellen (Einstellungen › Sprache). Sie ist hell und auf Barrierefreiheit getestet (Tastatur, Screenreader, Kontrast nach WCAG AA). Eine optionale native Mac-App bringt ein Dock-Symbol und ein Symbol in der Menüleiste; unter Windows und Linux macht eine optionale Desktop-App dasselbe mit einem Fenster und einem Tray-Symbol.

## Bildschirmfotos

<table>
  <tr>
    <td width="50%"><img src="docs/assets/screenshot-chat-de.webp" alt="Chat-Ansicht: eine Frage zu lokaler KI und Privatsphäre, darunter die Antwort des lokalen Modells mit 43,4 Token pro Sekunde, im Kopf die Kontextanzeige („815 von 64k“) und der Modellstatus."></td>
    <td width="50%"><img src="docs/assets/screenshot-image-de.webp" alt="Bildbetrachter: ein Entwurf eines Leuchtturms bei Sonnenuntergang, daneben Prompt, Seed, Größe, Qualität, Modell, Engine und die Schaltflächen Als Final verfeinern, Prompt übernehmen, Herunterladen und Ändern."></td>
  </tr>
  <tr>
    <td>Chat mit einem lokalen Modell: Antworttempo, Kontext und Modellzustand auf einen Blick.</td>
    <td>Bildentwürfe in Sekunden bis Minuten, auf Wunsch zum Final verfeinert.</td>
  </tr>
</table>

## Schnellstart

**Eine Zeile** (installiert uv, falls es fehlt, holt die neueste Version in den Datenordner und installiert die Laufzeitumgebung; die Modelle wählst du danach in der App):

```bash
curl -LsSf https://raw.githubusercontent.com/jkaem33/cloudfree-studio/main/install.sh | sh
```

```powershell
irm https://raw.githubusercontent.com/jkaem33/cloudfree-studio/main/install.ps1 | iex
```

Die erste Zeile ist für Mac und Linux, die zweite für Windows PowerShell. Lies ein Skript, bevor du es in eine Shell leitest: [install.sh](install.sh), [install.ps1](install.ps1). Node.js 20 oder neuer muss vorher installiert sein (auf dem Mac außerdem die Xcode Command Line Tools).

**Oder Schritt für Schritt:** ein Befehl nach dem Klonen. Er prüft den Computer, installiert die Abhängigkeiten, wählt die Engines und Modelle, die zu dieser Hardware passen, lädt sie herunter und prüft jede Datei per sha256.

Mac und Linux:

```bash
git clone https://github.com/jkaem33/cloudfree-studio.git && cd cloudfree-studio && ./setup.sh && ./start.sh
```

Windows (PowerShell, ohne Administratorrechte):

```powershell
git clone https://github.com/jkaem33/cloudfree-studio.git; cd cloudfree-studio
powershell -ExecutionPolicy Bypass -File .\setup.ps1
powershell -ExecutionPolicy Bypass -File .\start.ps1
```

Dann `http://localhost:8790` öffnen. Auf einem Mac mit 32 GB lädt das ~49 GB herunter (Chat, Bilder und die Extras), auf einem PC mit Grafikkarte meist 12–16 GB. Um vorher zu sehen, was es auswählen würde, installiere nur die Laufzeitumgebung (`./setup.sh --models none` / `.\setup.ps1 -Models none`) und lass dir dann den Katalog anzeigen (`--list` / `-List`).

Du brauchst [uv](https://docs.astral.sh/uv/), Node.js 20 oder neuer und auf dem Mac die Xcode Command Line Tools. Setup prüft das und nennt dir den Installationsbefehl, wenn etwas fehlt (Mac: `xcode-select --install`, `brew install uv node`; Windows: `winget install --id=astral-sh.uv -e`, `winget install --id=OpenJS.NodeJS.LTS -e`).

Lieber die Modelle in der App auswählen? Installiere nur die Laufzeitumgebung: Der erste Start zeigt dann einen Einrichtungsbildschirm mit Empfehlungen für deine Hardware, und du lädst von dort herunter. Alles Weitere passiert auf der Seite **Modelle** (Einstellungen › Modelle).

Optionale Apps: Auf dem Mac legt `./mac-app/build.sh --install` **Cloudfree** in `/Applications`; für Windows und Linux hängen die Installer der Desktop-App (`.exe`, `.msi`, `.AppImage`, `.deb`) ab 2.0 an jeder [GitHub-Version](https://github.com/jkaem33/cloudfree-studio/releases). Sie sind noch nicht code-signiert, siehe [INSTALL.md](docs/INSTALL.md#desktop-app-windows-and-linux).

**Mit einem KI-Agenten:** Gib ihm dieses Repository und sag „Set up Cloudfree Studio“. [AGENTS.md](AGENTS.md) beschreibt ihm jeden Schritt unter macOS, Windows und Linux, was er dich fragen soll (die Downloadgröße, die Qwen-Image-Lizenz) und was er nicht tun darf.

**Aktualisieren:** Einstellungen › Über & Updates sucht nur dann nach einer neuen Version, wenn du auf „Nach Updates suchen“ klickst. In einer Git-Installation wechselt `./setup.sh --update` (Windows: `.\setup.ps1 -Update`) auf die neueste Versionsmarke und baut die Laufzeitumgebung neu; deine Chats, Bilder und Modelle bleiben unberührt. Details in [INSTALL.md](docs/INSTALL.md#updating).

Alle Optionen, Speicherorte und Hilfe bei Problemen: **[docs/INSTALL.md](docs/INSTALL.md)**.

## Hardware

| | Status | Chat | Bilder | Wissen | Diktat, Hilfsmodell | App |
|---|---|---|---|---|---|---|
| **Mac mit Apple-Chip**, macOS 14+, 32 GB | unterstützt, auf einem echten Mac getestet (M5, 32 GB) | MLX (oder llama.cpp mit GGUF) | Draw Things Engine, Qwen Image 2.1 | ja (llama.cpp) | ja | Mac-App |
| Mac mit Apple-Chip, 8–24 GB | mit kleineren Modellen unterstützt (nicht auf so einem Mac getestet) | der Katalog wählt ein kleineres Modell (Qwen3.5 2B bis 9B) | das Bildmodell braucht beim Rechnen ~17 GB; die App sagt, ob es passt | ja | ja | Mac-App |
| **Windows 10/11 x64** (NVIDIA, AMD, Intel oder ohne Grafikkarte) | neu in 2.0, **noch nicht auf echter PC-Hardware getestet** | llama.cpp (CUDA, Vulkan oder CPU) | stable-diffusion.cpp (CUDA, Vulkan oder CPU), standardmäßig Z-Image Turbo | ja (llama.cpp) | noch nicht (brauchen einen Mac) | Desktop-App (.exe/.msi) |
| **Linux x64** (NVIDIA, AMD, Intel oder ohne Grafikkarte) | neu in 2.0, **noch nicht auf echter PC-Hardware getestet** | llama.cpp (CUDA, Vulkan oder CPU) | stable-diffusion.cpp (Vulkan oder CPU), braucht Ubuntu 24.04 / Debian 13 / Fedora 40 oder neuer | ja (llama.cpp) | noch nicht | Desktop-App (.AppImage/.deb) |
| Windows oder Linux auf arm64 | nur Chat und Wissen, ungetestet | llama.cpp (CPU) | kein Build für arm64 | ja | noch nicht | Browser |
| Intel-Mac, 32-Bit-Windows | nicht unterstützt | – | – | – | – | – |

Die Hardware-Erkennung (Betriebssystem, Chip, Arbeitsspeicher, Grafikkarte und ihr Speicher, Treiber) läuft lokal und entscheidet, welche Engine-Builds und Modelle Setup und App empfehlen und wie gut jedes passt („Passt“, „Knapp“, „Nur Prozessor“, „Zu groß“). Details, Speichertabellen und der Build pro Grafikkarte: **[docs/HARDWARE.md](docs/HARDWARE.md)**.

**Was wo getestet ist:** Auf dem Mac ist alles echt getestet (alle Modelle, die Bild-Engine, die Mac-App). Der Weg für Windows und Linux ist lokal mit Attrappen getestet (ein falscher `llama-server`, ein falsches `sd-cli`, eine simulierte Windows-API) und in GitHub Actions gegen die echten Engines: Die offiziellen Builds von llama.cpp und stable-diffusion.cpp und kleine Testmodelle (alle per sha256 festgelegt) laufen auf Linux- und Windows-Runnern, der Server startet und stoppt unter Windows, und die Desktop-Installer werden dort gebaut. Diese Runner haben keine Grafikkarte, daher laufen in der CI nur die CPU-Builds. Auf einem echten PC mit Grafikkarte lief Studio noch nicht; Berichte sind willkommen.

## Aufbau

```
server/     Python-Server (FastAPI, uv): Chat-Backends, Bildaufträge, Modell-Manager, Speicher- und Akkulogik
  src/studio_server/catalog.json   der Modellkatalog: jede herunterladbare Datei mit URL, Größe und sha256
web/        Oberfläche (React, TypeScript, Vite), Englisch und Deutsch – wird nach server/static gebaut
mac-app/    native Mac-Hülle (AppKit + WKWebView), die den Server startet und stoppt
desktop/    Desktop-App für Windows und Linux (Tauri 2), wird nur in GitHub Actions gebaut
scripts/    Engine-Prüfung (verify-engine.sh), Git-Hook, Versionsprüfung, CI-Helfer (scripts/ci/)
setup.sh    Einrichtung in einem Schritt für macOS und Linux: Abhängigkeiten, Engines und Modelle aus dem Katalog, per sha256 geprüft
setup.ps1   dasselbe für Windows (PowerShell 5.1 oder neuer)
start.sh    Start aus dem Terminal (macOS, Linux); start.ps1 unter Windows
```

Die Daten liegen außerhalb des Repos in `STUDIO_HOME` (Standard: `~/Projekte/studio` auf dem Mac, `%LOCALAPPDATA%\CloudfreeStudio` unter Windows, `~/.local/share/cloudfree-studio` unter Linux, außer es liegt eine 1.0-Installation in `~/Projekte/studio`). Neue Installationen nutzen `data/` (Chats, Einstellungen, Protokolle), `media/` (Bilder), `models/` und `engine/`. Installationen von vor Dezember 2026 behalten ihre deutschen Ordnernamen (`daten/`, `medien/`, `modelle/`); Studio erkennt sie und verschiebt nichts.

## Dokumentation

Die Dokumente sind auf Englisch.

- [docs/INSTALL.md](docs/INSTALL.md) – Einrichtung Schritt für Schritt unter macOS, Windows und Linux, Optionen, Desktop-App
- [docs/HARDWARE.md](docs/HARDWARE.md) – was auf welcher Hardware läuft, Speichertabellen, Engine-Builds pro Grafikkarte, was getestet ist
- [docs/MANUAL.md](docs/MANUAL.md) – Bedienung, Betrieb, Einstellungen, Hilfe bei Problemen
- [AGENTS.md](AGENTS.md) – Einrichtung in einem Schritt durch einen KI-Coding-Agenten, Regeln für die Arbeit am Code
- [SPEC.md](SPEC.md) – Architektur und Verhalten im Detail
- [DESIGN.md](DESIGN.md) – Designsystem und Regeln zur Barrierefreiheit
- [PRODUCT.md](PRODUCT.md) – Produktidee und Entscheidungen
- [mac-app/README.md](mac-app/README.md) – die Mac-App
- [desktop/README.md](desktop/README.md) – die Desktop-App für Windows und Linux
- [docs/LICENSES.md](docs/LICENSES.md) – Lizenzen der Modelle und Komponenten
- [docs/LOCAL-API.md](docs/LOCAL-API.md) – die optionale OpenAI-kompatible API für Editoren und Skripte
- [docs/RELEASING.md](docs/RELEASING.md) – wie eine Version geprüft, gebaut und veröffentlicht wird
- [docs/CI.md](docs/CI.md) – was jeder GitHub-Actions-Workflow tut, was er kostet, wie man ihn neu startet
- [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) – was mit Studio ausgeliefert wird und unter welchen Lizenzen
- [CONTRIBUTING.md](CONTRIBUTING.md) · [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) · [SUPPORT.md](SUPPORT.md) · [SECURITY.md](SECURITY.md) · [CHANGELOG.md](CHANGELOG.md)

## Lizenz

Cloudfree Studio steht unter der [Apache License 2.0](LICENSE); siehe auch [NOTICE](NOTICE). Die Namen „Cloudfree“ und „Cloudfree Studio“ sind von der Lizenz nicht erfasst. Die Modelle, llama.cpp, stable-diffusion.cpp und die Draw Things Engine haben eigene Lizenzen, siehe [docs/LICENSES.md](docs/LICENSES.md). Qwen Image 2.1 steht unter der *Qwen Research License*: Studio und Setup bitten dich, sie zu lesen und anzunehmen, bevor sie heruntergeladen wird. Rechtlich maßgeblich ist der englische Lizenztext.
