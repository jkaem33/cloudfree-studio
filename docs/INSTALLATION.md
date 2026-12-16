# Installation

Diese Anleitung richtet Cloudfree Studio auf einem Mac mit Apple Silicon ein. Netz brauchst du nur dafür; danach läuft alles offline. Rechne mit 30–90 Minuten, je nach Leitung (~55 GB Download).

## 1. Voraussetzungen prüfen

- Mac mit **Apple Silicon** (M1 oder neuer) und **macOS 14** oder neuer
- **32 GB Arbeitsspeicher.** Das Textmodell belegt ~20 GB, das Bildmodell beim Rechnen ~15 GB; Cloudfree Studio hält nie beide gleichzeitig. Mit 16 GB startet Studio, die Modelle passen aber nicht.
- **~60 GB frei** auf dem Laufwerk, auf dem `STUDIO_HOME` liegt (siehe unten)

## 2. Werkzeuge installieren

```bash
xcode-select --install       # Xcode Command Line Tools (Compiler, git, swiftc für die Mac-App)
```

[Homebrew](https://brew.sh) installieren, falls noch nicht da, dann:

```bash
brew install uv node
```

| Werkzeug | Wofür | Version |
|---|---|---|
| Xcode Command Line Tools | git, Compiler, `swiftc` (nur für die Mac-App) | aktuell |
| [uv](https://docs.astral.sh/uv/) | Python 3.13 und die Server-Abhängigkeiten (MLX, FastAPI …) | 0.13 oder neuer |
| Node.js + npm | Bauen der Oberfläche | 20 oder neuer |

Python selbst musst du nicht installieren: uv holt die passende Version (`server/.python-version`).

## 3. Repo holen

```bash
git clone https://github.com/jkaem33/cloudfree-studio.git
cd cloudfree-studio
```

## 4. Speicherort wählen (optional)

Modelle, Engine, Chats und Bilder liegen **außerhalb** des Repos in `STUDIO_HOME`, Standard `~/Projekte/studio`. Wer einen anderen Ort möchte (z. B. eine externe SSD), setzt die Variable **vor** dem Setup und dauerhaft für den Start:

```bash
echo 'export STUDIO_HOME="$HOME/CloudfreeStudio"' >> ~/.zprofile
source ~/.zprofile
```

Die Mac-App liest die Variable nicht aus der Shell; mit eigenem `STUDIO_HOME` Studio per `./start.sh` starten oder den Standardort nutzen.

## 5. Einrichten

```bash
./setup.sh
```

Das Skript

1. prüft macOS, Chip, Arbeitsspeicher, freien Platz und die Werkzeuge,
2. installiert die Python-Umgebung (`server/.venv`, mit `uv sync --frozen`) und die npm-Pakete und baut die Oberfläche,
3. lädt die Bild-Engine `draw-things-cli` (v26.1128.0) von den GitHub-Releases der Draw Things Community,
4. lädt die Modelle und prüft jede Datei per sha256:

| Modell | Zweck | Quelle | Größe |
|---|---|---|---|
| Qwen3.6-35B-A3B 4-Bit | Chat | Hugging Face `mlx-community/Qwen3.6-35B-A3B-4bit` | ~20 GB |
| Qwen Image 2.1 Turbo (8-Bit) | Bild-Entwurf | static.libnnc.org (Modell-Server der Engine) | 7,2 GB |
| Qwen Image 2.1 (8-Bit) | Bild-Final | static.libnnc.org | 7,2 GB |
| Qwen3-VL 8B Instruct (8-Bit) | Text-Encoder der Bildmodelle | static.libnnc.org | 8,8 GB |
| Qwen Image 2.1 VAE | Bild-Decoder | static.libnnc.org | 0,7 GB |
| *Extra:* Qwen3.5-4B 4-Bit | Prompt-Helfer, Bildbeschreibungen | Hugging Face `mlx-community/Qwen3.5-4B-4bit` | 3,0 GB |
| *Extra:* Whisper large-v3-turbo q4 | Diktat | Hugging Face `mlx-community/whisper-large-v3-turbo-q4` | 0,5 GB |
| *Extra:* Qwen3-Embedding 0.6B 8-Bit | Wissen aus eigenen Ordnern | Hugging Face `mlx-community/Qwen3-Embedding-0.6B-8bit` | 0,6 GB |
| *Extra:* Real-ESRGAN ×2, ×4 | Hochskalieren | static.libnnc.org | je 34 MB |

Hugging-Face-Modelle sind auf eine feste Revision gepinnt; Abweichungen fallen über die Prüfsumme auf. Ein Hugging-Face-Konto ist nicht nötig.

Optionen:

```bash
./setup.sh --ohne-extras   # nur Chat und Bild (spart ~4 GB; Helfer, Diktat, Wissen, Hochskalieren bleiben aus)
./setup.sh --pruefen       # nichts laden, alle vorhandenen Dateien per sha256 prüfen
```

Das Skript lässt sich jederzeit erneut starten: Fertiges wird übersprungen, abgebrochene Downloads laufen weiter. Eine Datei mit falscher Prüfsumme wird nicht benutzt, sondern als `*.kaputt-…` beiseitegelegt.

## 6. Starten

**Im Terminal:**

```bash
./start.sh
```

Dann `http://localhost:8790` im Browser öffnen. Beenden mit `Ctrl+C`.

**Als Mac-App (optional):**

```bash
./mac-app/build.sh --install
```

Danach liegt **Cloudfree** unter `/Programme`. Öffnen startet den Server und zeigt Studio im eigenen Fenster, ⌘Q stoppt ihn wieder. Details: [mac-app/README.md](../mac-app/README.md).

Beim ersten Start legt Cloudfree Studio `daten/` und `medien/` in `STUDIO_HOME` an und meldet in der Seitenleiste, ob die Bild-Engine bereit ist.

## 7. Prüfen, ob alles läuft

- Seitenleiste unten: **Draw Things Engine** mit grünem Punkt, **Nur auf diesem Mac** grün.
- Chat: eine Nachricht schicken. Beim ersten Mal lädt Qwen (~20 s), danach ~50 Token/s auf einem M5.
- Bild: einen Entwurf erzeugen (~45 s auf einem lüfterlosen MacBook Air M5).
- Diktat, Mitteilungen und Wissens-Ordner werden in den Einstellungen (⌘,) eingeschaltet.

## Aktualisieren

```bash
git pull
./setup.sh          # lädt nur, was sich geändert hat
./start.sh          # baut die Oberfläche bei Bedarf neu
./mac-app/build.sh --install   # nur wenn sich mac-app/ geändert hat
```

## Deinstallieren

1. Studio beenden (⌘Q in der App bzw. `Ctrl+C`).
2. `/Programme/Cloudfree.app` in den Papierkorb.
3. `STUDIO_HOME` (Standard `~/Projekte/studio`) in den Papierkorb – **enthält deine Chats und Bilder**, vorher sichern, was du behalten willst.
4. Das Repo-Verzeichnis löschen.

## Probleme

| Meldung | Lösung |
|---|---|
| `uv fehlt` / `Node.js fehlt` | `brew install uv node` |
| `Prüfsumme stimmt nicht` | `./setup.sh` erneut starten; bleibt es dabei, die `*.kaputt-*`-Datei löschen und neu laden |
| Download bricht ab | erneut starten, er wird fortgesetzt |
| „Auf Port 8790 antwortet schon ein Server“ | ein anderes Studio läuft noch: dort beenden |
| Bild-Engine rot in der Seitenleiste | `./setup.sh --pruefen` zeigt, was fehlt |
| Speicheranzeige „erhöht“, Mac wird langsam | andere große Apps schließen; Qwen über die Modell-Pille entladen |

Mehr im [Handbuch](HANDBUCH.md#fehlerbehebung-bild-engine).
