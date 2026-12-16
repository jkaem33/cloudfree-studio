<p align="center">
  <img src="web/public/favicon.svg" width="96" height="96" alt="Cloudfree Studio Logo: ein C, das einen blauen Pixel hält">
</p>

<h1 align="center">Cloudfree Studio</h1>

<p align="center">
  Private KI auf dem eigenen Mac: Chat mit einem lokalen Sprachmodell und Bilder mit Qwen Image –<br>
  komplett offline, ohne Konto, ohne Cloud.
</p>

<p align="center">
  <a href="docs/INSTALLATION.md">Installation</a> ·
  <a href="docs/HANDBUCH.md">Handbuch</a> ·
  <a href="SPEC.md">Technik</a> ·
  <a href="CHANGELOG.md">Änderungen</a>
</p>

---

## Was es ist

Cloudfree Studio ist eine Arbeitsfläche für zwei Dinge, die sonst in der Cloud passieren:

- **Chat** mit Qwen3.6 (35B-A3B, 4-Bit, über [MLX](https://github.com/ml-explore/mlx)): Denken ein/aus, Personas und Antwortstile, Dokumente und Bilder im Chat, Diktat mit Whisper, Wissen aus eigenen Ordnern mit Quellenangabe.
- **Bild** mit Qwen Image 2.1 über die [Draw Things Engine](https://github.com/drawthingsai/draw-things-community) (`draw-things-cli`): schneller Entwurf in ~45 s, Final als Verfeinerung, Varianten, Hochskalieren, Retusche, Storyboards, Projekte und eine Nachtschicht, die Aufträge abarbeitet, während der Mac am Netzteil hängt.

Alles läuft auf dem Mac, auf dem es installiert ist. Der Server lauscht nur auf `127.0.0.1`/`::1`, die Modelle laden ohne Netz, und es gibt keine Telemetrie. Text- und Bildmodell teilen sich den Arbeitsspeicher; Cloudfree Studio lädt immer nur eines und entlädt das Textmodell nach 15 Minuten Leerlauf.

Die Oberfläche ist deutsch, hell und auf Barrierefreiheit geprüft (Tastatur, Screenreader, Kontrast nach WCAG AA). Optional gibt es eine native Mac-App mit Dock-Symbol und Menüleisten-Status.

## Voraussetzungen

| | Mindestens | Empfohlen |
|---|---|---|
| Mac | Apple Silicon (M1 oder neuer) | M3 oder neuer |
| macOS | 14 Sonoma | aktuell |
| Arbeitsspeicher | 32 GB | 32 GB oder mehr |
| freier Speicher | 60 GB | 80 GB |
| Werkzeuge | Xcode Command Line Tools, [uv](https://docs.astral.sh/uv/), Node.js 20+ | Homebrew |

Intel-Macs, Windows und Linux werden nicht unterstützt (MLX und die Draw Things Engine laufen nur auf Apple Silicon).

## Schnellstart

```bash
xcode-select --install            # falls noch nicht vorhanden
brew install uv node              # oder uv/Node auf anderem Weg installieren
git clone https://github.com/jkaem33/cloudfree-studio.git
cd cloudfree-studio
./setup.sh                        # Abhängigkeiten, Bild-Engine und Modelle (~55 GB) laden und prüfen
./start.sh                        # → http://localhost:8790
```

Optional die Mac-App bauen und nach `/Programme` legen:

```bash
./mac-app/build.sh --install
```

Alle Schritte, Speicherorte, Optionen und Hilfe bei Problemen: **[docs/INSTALLATION.md](docs/INSTALLATION.md)**.
Wer die Einrichtung einem KI-Agenten überlassen möchte: **[AGENTS.md](AGENTS.md)** enthält die Anleitung dafür.

## Aufbau

```
server/     Python-Server (FastAPI, uv): Chat, Bildaufträge, Engine-Steuerung, Speicher- und Akku-Logik
web/        Oberfläche (React, TypeScript, Vite) – wird nach server/static gebaut
mac-app/    native Hülle (AppKit + WKWebView), startet und stoppt den Server
scripts/    Engine-Prüfung, Git-Hook
setup.sh    Einrichtung inkl. Modell-Downloads mit sha256-Prüfung
start.sh    Start im Terminal
```

Daten liegen außerhalb des Repos in `STUDIO_HOME` (Standard `~/Projekte/studio`): `modelle/`, `engine/`, `daten/` (Chats, Einstellungen, Protokolle) und `medien/` (Bilder).

## Dokumentation

- [docs/INSTALLATION.md](docs/INSTALLATION.md) – Einrichtung Schritt für Schritt
- [docs/HANDBUCH.md](docs/HANDBUCH.md) – Bedienung, Betrieb, Einstellungen, Fehlerbehebung
- [SPEC.md](SPEC.md) – Architektur und Verhalten im Detail
- [DESIGN.md](DESIGN.md) – Gestaltungssystem und Barrierefreiheit
- [PRODUCT.md](PRODUCT.md) – Produktidee und Entscheidungen
- [mac-app/README.md](mac-app/README.md) – die Mac-App
- [docs/LIZENZEN.md](docs/LIZENZEN.md) – Lizenzen der Modelle und Komponenten
- [CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md) · [CHANGELOG.md](CHANGELOG.md)

## Lizenz

Noch nicht festgelegt; bis dahin gilt: alle Rechte vorbehalten. Die Modelle und die Draw Things Engine haben eigene Lizenzen, siehe [docs/LIZENZEN.md](docs/LIZENZEN.md) – insbesondere steht Qwen Image 2.1 unter der *Qwen Research License*.
