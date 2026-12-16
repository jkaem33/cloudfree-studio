# Studio

Privates, lokales KI-Studio für diesen Mac: Chat mit einem lokalen Sprachmodell (Qwen3.6 35B-A3B über MLX) und Bildgenerierung mit Qwen Image 2.1 über die **Draw Things Engine** (das quelloffene Kommandozeilenprogramm `draw-things-cli`, ohne App, immer offline). Nichts verlässt den Rechner. Technische Details stehen in `SPEC.md`, die Produktbeschreibung in `PRODUCT.md`.

- `server/` – Python-Server (FastAPI, uv-Projekt `studio-server`)
- `web/` – Oberfläche (React + Vite), wird nach `server/static/` gebaut
- Daten liegen außerhalb des Repos unter `~/Projekte/studio/`:
  - `modelle/Qwen3.6-35B-A3B-4bit/` – Textmodell für den Chat (~20 GB)
  - `engine/v26.1128.0/` und `modelle/drawthings/` – Draw Things Engine: Programm (0,6 GB) und vier .ckpt-Dateien (23,8 GB)
  - `medien/bilder/` – erzeugte Bilder mit Metadaten; `daten/` – Chats, Aufträge, Zeiten, Zugangscode

## Starten

1. Terminal öffnen und in den Repo-Ordner wechseln: `cd ~/Projekte/studio/website`
2. Studio starten:

   ```bash
   ./start.sh
   ```

   Das Skript prüft `uv` und `npm`, installiert bei Bedarf die Abhängigkeiten, baut die Oberfläche neu, wenn sich etwas in `web/` geändert hat, meldet fehlende Dateien der Bild-Engine (nur als Hinweis) und startet den Server.
3. Im Browser `http://localhost:8790` öffnen. In der Konsole stehen außerdem die Adresse im Heimnetz und der Zugangscode.
4. Beenden mit `Ctrl+C` im Terminal. Ein laufender Bildauftrag wird dabei abgebrochen.

Nur den Server starten: `cd server && uv run studio-server`. Tests: `cd server && uv run pytest`.

Einstellungen über Umgebungsvariablen: `STUDIO_HOME` (Standard `~/Projekte/studio`), `STUDIO_MODEL_DIR` (Textmodell), `STUDIO_ENGINE_BIN` (Standard `~/Projekte/studio/engine/v26.1128.0/draw-things-cli`), `STUDIO_ENGINE_MODELS` (Standard `~/Projekte/studio/modelle/drawthings`), `STUDIO_HOST` (Standard `0.0.0.0`), `STUDIO_PORT` (Standard `8790`), `STUDIO_LLM_IDLE_MINUTES` (Standard `15`; Minuten ohne Nutzung, bis das Textmodell entladen wird, `0` = nie automatisch).

## Zustand der Bild-Engine

Unten in der Seitenleiste steht immer die Zeile der Bild-Engine: Punkt (grün = bereit, gelb = Problem, rot = Studio nicht erreichbar), „Draw Things Engine“ und ein Info-Symbol. Auf dem iPhone sitzt sie unten in der Schublade. Ein Klick öffnet das Fenster „Bild-Engine“ (nur zum Lesen):

- Name und Version der Engine (z. B. v26.1128.0)
- „Bereit“ oder der vollständige Hinweis, was fehlt; dazu die betroffenen Modelldateien
- die Zeiten für Entwurf und Final bei 1216 × 896, jeweils mit „n Läufe“ (gemessen in Studio) oder „Richtwert“

Es gibt nichts umzuschalten und nichts zu speichern. Dasselbe Fenster öffnet sich über „Details“ im Eingabefeld, wenn die Engine nicht bereit ist.

## Zugriff vom iPhone oder iPad

1. Mac und iPhone/iPad im selben WLAN.
2. Die beim Start angezeigte Heimnetz-Adresse öffnen, z. B. `http://192.168.1.23:8790`.
3. Den Zugangscode eingeben. Die Anmeldung gilt 30 Tage.

Auf dem Mac selbst (`localhost`) ist kein Code nötig. Der Code steht in `~/Projekte/studio/daten/zugangscode.txt`. Für einen neuen Code die Datei löschen und Studio neu starten; alle Geräte müssen sich dann neu anmelden. Nach fünf falschen Eingaben ist die Anmeldung von diesem Gerät 60 Sekunden gesperrt.

Fragt macOS beim ersten Start, ob Python eingehende Verbindungen annehmen darf: erlauben, sonst ist Studio im Heimnetz nicht erreichbar.

## Bild-Engine

Die Bild-Engine läuft pro Bildauftrag als eigener Prozess. Ist das Bild fertig (oder abgebrochen), endet der Prozess und der ganze Speicher des Bildmodells ist wieder frei. Vor jedem Bildauftrag entlädt Studio das Textmodell, weil beide nicht gleichzeitig in 32 GB passen. Jedes Bild merkt sich in seinen Metadaten, welche Engine es gerechnet hat; die Zeiten misst Studio je Preset und Bildgröße.

**Die Zeiten stehen live in Studio** (Fußzeile der Seitenleiste → „Bild-Engine“). Dort steht je Preset entweder „n Läufe“ (Mittel der echten Läufe in Studio) oder „Richtwert“ (noch kein Lauf in 1216×896). Gemessen wird mit der Studio-Uhr vom Start des Prozesses bis zum fertigen Bild, also inklusive Programmstart, Laden und Speichern. Das ist die Zeit, die man wartet. Fehlgeschlagene Läufe (auch graue oder einfarbige Bilder) zählen nicht.

Ohne eigene Läufe zeigt Studio die Messung vom 16.12.2026 im Terminal als Richtwert: Entwurf 45 s (gemessen 41–54 s), Final 257 s. Der letzte Lauf in Studio am selben Tag (1216×896, lüfterloses MacBook Air M5) brauchte 44 s für den Entwurf und 214 s für das Final, bei ~15,5 GB System-Spitze; Engine und Modelle belegen 24,4 GB auf der Platte. Diese beiden Studio-Zeiten stammen noch aus der Selbstauskunft des Programms („Total generation time“); seitdem misst Studio mit der eigenen Uhr, die Werte können deshalb um wenige Sekunden steigen.

### Entscheidung vom 16.12.2026

Bis zum 16.12.2026 konnte Studio zwischen der Draw Things Engine und MLX (mflux) umschalten. Der Besitzer hat sich an diesem Tag für die Draw Things Engine entschieden (1,7× schneller beim Entwurf, 2× beim Final, Schrift im Bild in 4 von 4 Testbildern richtig, 24,4 GB statt 37,5 GB). Messung, Bildvergleich und Begründung stehen in `~/Projekte/studio/medien/vergleich-2026-12-16/ENTSCHEIDUNG.md`.

Die mflux-Umgebung, die 8-Bit-Kopien und die Hugging-Face-Originale liegen im Papierkorb unter `~/.Trash/studio-mflux-2026-12-16`, bis der Besitzer ihn leert. Der mflux-Code und die Engine-Wahl sind aus Studio entfernt. Ältere Bilder, die mit mflux entstanden sind, zeigen im Viewer weiter „Engine: MLX (mflux)“.

### Draw Things Engine

Für jeden Bildauftrag startet Studio das Programm `draw-things-cli` (Version v26.1128.0) als eigenen Prozess, immer mit `--local --offline --no-download-missing`: kein Netz, keine Cloud, keine Downloads. Ist das Bild fertig, endet der Prozess und der Speicher des Bildmodells ist wieder frei. Die Draw-Things-App muss dafür nicht laufen.

Benötigte Dateien:

- Programm: `~/Projekte/studio/engine/v26.1128.0/draw-things-cli` (ausführbar)
- Modelle in `~/Projekte/studio/modelle/drawthings/`:
  - `qwen_image_2.1_turbo_i8x.ckpt` (Entwurf, „Qwen Image 2.1 Turbo“)
  - `qwen_image_2.1_i8x.ckpt` (Final, „Qwen Image 2.1“)
  - `qwen_3_vl_8b_instruct_i8x.ckpt` (Text-Encoder, für beide)
  - `qwen_image_2.1_vae_f16.ckpt` (VAE, für beide)

Studio legt in diesem Ordner eine `custom.json` an (bzw. ergänzt sie), damit die Engine die beiden Qwen-Image-Modelle auch ohne Netz findet.

Einstellungen (gemessen, bitte nicht ändern): Entwurf 8 Schritte, Shift 6,5; Final 40 Schritte, Shift 1 mit auflösungsabhängigem Shift. Beide: CFG 1, Sampler „DDIM Trailing“, Seed-Modus „Scale Alike“, kein Upscaler, kein Hires-Fix.

## Fehlerbehebung: Bild-Engine

Zeigt Studio „Bild-Engine nicht bereit“, warten Bildaufträge, bis alles da ist. Studio prüft die Engine alle 10 Sekunden erneut; der Chat funktioniert weiter.

- **„Bild-Engine fehlt“ / „nicht ausführbar“:** Pfad prüfen (`STUDIO_ENGINE_BIN`), ggf. `chmod +x` auf die Datei.
- **„… fehlt“ / „… ist unvollständig“:** Modelldatei fehlt oder wird noch kopiert. Studio vergleicht die Dateigröße mit der erwarteten Größe.
- **„… ist nicht lesbar“:** Zugriffsrechte prüfen. Den Modellordner nie in den Container der Draw-Things-App legen (`~/Library/Containers/…`): Den kann die Engine nicht lesen und liefert dann nur graues Rauschen. Studio verweigert diesen Ordner deshalb.
- **„nur graues Rauschen geliefert“:** Die Engine konnte die Gewichte nicht lesen, obwohl die Dateien da sind. Studio verwirft solche Bilder.
- **„ein leeres, einfarbiges Bild geliefert“:** Die Engine hat eine einfarbige Fläche (z. B. ganz schwarz) gespeichert und trotzdem Erfolg gemeldet. Studio verwirft solche Bilder; der Auftrag endet mit Fehler und zählt nicht in die Zeiten. Zugriffsrechte des Modellordners prüfen und mit anderem Seed erneut versuchen.

Weitere Hinweise:

- **Chat wartet:** Während ein Bild entsteht, ist das Textmodell entladen, weil beide Modelle nicht gleichzeitig in 32 GB passen. Der Chat startet danach automatisch.
- **Arbeitsspeicher vom Textmodell freigeben:** Qwen belegt geladen ~20 GB. Studio gibt sie auf vier Wegen frei: automatisch nach 15 Minuten ohne Nutzung (einstellbar mit `STUDIO_LLM_IDLE_MINUTES`), sofort mit „Entladen“ in der Modell-Pille oben rechts (geht nur, während Qwen nicht antwortet oder lädt), vor jedem Bildauftrag und beim Beenden von Studio. Die nächste Chat-Nachricht lädt Qwen wieder (~4–6 s). Im Fenster der Pille steht, wann Qwen sich entlädt („Entlädt sich automatisch in ~12 min“) und warum es zuletzt entladen wurde.
- **Fortschritt:** Schritt und Phase kommen direkt aus der Engine („Modell lädt“, „rechnet Schritt 3 von 8“, „speichert“). Die Restzeit wird ab zwei fertigen Schritten aus der echten Schrittdauer berechnet, vorher aus den bisherigen Laufzeiten (`daten/timing.json`; ohne eigenen Lauf aus dem Richtwert).
- **Abbrechen:** Wartende und laufende Aufträge lassen sich abbrechen. Ein laufender Auftrag wird sofort beendet (SIGTERM an die Prozessgruppe); es bleibt keine halbe Datei zurück.
- **Wärme:** Das lüfterlose Air wird bei langen Läufen langsamer (Final: Schritte von ~4 auf ~7 s). Die Restzeit folgt deshalb den letzten Schritten, nicht den ersten.
- **Nebenwirkung:** Die Engine legt bei jedem Lauf einen leeren Ordner `~/Documents/Models` an. Studio entfernt ihn danach wieder, wenn er vorher nicht da war und leer ist.
- **Server hart beendet:** Rechnet eine Engine nach einem Absturz des Servers weiter, beendet Studio sie beim nächsten Start.
