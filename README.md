# Studio

Privates, lokales KI-Studio für diesen Mac: Chat mit einem lokalen Sprachmodell (Qwen3.6 35B-A3B über MLX) und Bildgenerierung mit Qwen Image 2.1 über die **Draw Things Engine** (das quelloffene Kommandozeilenprogramm `draw-things-cli`, ohne App, immer offline). Nichts verlässt den Rechner. Technische Details stehen in `SPEC.md`, die Produktbeschreibung in `PRODUCT.md`.

- `server/` – Python-Server (FastAPI, uv-Projekt `studio-server`)
- `web/` – Oberfläche (React + Vite), wird nach `server/static/` gebaut
- Daten liegen außerhalb des Repos unter `~/Projekte/studio/`:
  - `modelle/Qwen3.6-35B-A3B-4bit/` – Textmodell für den Chat (~20 GB)
  - `engine/<version>/` (gültig ist, worauf `engine/aktuell` zeigt) und `modelle/drawthings/` – Draw Things Engine: Programm (0,6 GB) und vier .ckpt-Dateien (23,8 GB)
  - `medien/bilder/` – erzeugte Bilder mit Metadaten; `daten/` – Chats, Aufträge, Zeiten, Modell-Manifest

## Starten

1. Terminal öffnen und in den Repo-Ordner wechseln: `cd ~/Projekte/studio/website`
2. Studio starten:

   ```bash
   ./start.sh
   ```

   Das Skript prüft `uv` und `npm`, installiert bei Bedarf die Abhängigkeiten, baut die Oberfläche neu, wenn sich etwas in `web/` geändert hat, meldet fehlende Dateien der Bild-Engine (nur als Hinweis) und startet den Server.
3. Im Browser auf dem Mac `http://localhost:8790` öffnen. Es gibt keinen Login: Studio ist nur auf diesem Mac erreichbar.
4. Beenden mit `Ctrl+C` im Terminal. Ein laufender Bildauftrag wird dabei abgebrochen.

Es läuft immer nur ein Studio pro Datenordner. Startest du ein zweites (oder läuft auf Port 8790 noch ein älteres Studio, auch eins aus der Zeit mit Heimnetz-Zugang), bricht der Start mit „Studio läuft schon …“ bzw. „Auf Port 8790 antwortet schon ein Server“ ab, bevor er etwas anfasst. Dann erst das alte Terminalfenster mit `Ctrl+C` beenden und `./start.sh` neu starten.

Nur den Server starten: `cd server && uv run studio-server`. Tests: `cd server && uv run pytest`.

Einstellungen über Umgebungsvariablen: `STUDIO_HOME` (Standard `~/Projekte/studio`), `STUDIO_MODEL_DIR` (Textmodell), `STUDIO_ENGINE_BIN` (Standard `~/Projekte/studio/engine/aktuell/draw-things-cli`, ohne Symlink die eingebaute Version), `STUDIO_ENGINE_MODELS` (Standard `~/Projekte/studio/modelle/drawthings`), `STUDIO_HOST` (Standard `127.0.0.1`; nur `127.0.0.1`, `::1` oder `localhost` erlaubt, alles andere bricht den Start ab), `STUDIO_ENGINE_SHA256` (erwartete Prüfsumme der Bild-Engine; Standard: die geprüfte v26.1128.0, leer = nicht prüfen), `STUDIO_PORT` (Standard `8790`), `STUDIO_LLM_IDLE_MINUTES` (Standard `15`; Minuten ohne Nutzung, bis das Textmodell entladen wird, `0` = nie automatisch).

## Zustand der Bild-Engine

Unten in der Seitenleiste steht immer die Zeile der Bild-Engine: Punkt (grün = bereit, gelb = Problem, rot = Studio nicht erreichbar), „Draw Things Engine“ und ein Info-Symbol. Ein Klick öffnet das Fenster „Bild-Engine“ (nur zum Lesen):

- Name und Version der Engine (z. B. v26.1128.0)
- „Bereit“ oder der vollständige Hinweis, was fehlt; dazu die betroffenen Modelldateien
- die Zeiten für Entwurf und Final bei 1216 × 896, jeweils mit „n Läufe“ (gemessen in Studio) oder „Richtwert“

Es gibt nichts umzuschalten und nichts zu speichern. Dasselbe Fenster öffnet sich über „Details“ im Eingabefeld, wenn die Engine nicht bereit ist.

## Nur auf diesem Mac (Entscheidung vom 16.12.2026)

Studio läuft nur im Browser auf diesem Mac. Der Server lauscht ausschließlich auf `127.0.0.1` und `::1`; iPhone, iPad und andere Geräte im WLAN erreichen ihn nicht. Deshalb gibt es keinen Zugangscode und keinen Login mehr. Die alten Dateien `daten/zugangscode.txt` und `daten/sitzungsschluessel.txt` liest Studio nicht mehr.

Geschützt wird gegen fremde Webseiten im selben Browser: Studio antwortet nur auf den Host `localhost`, `127.0.0.1` oder `[::1]` mit dem richtigen Port (gegen DNS-Rebinding), lehnt Anfragen anderer Seiten ab (`Origin`, `Sec-Fetch-Site`) und schickt strenge Sicherheits-Header (CSP mit `frame-ancestors 'none'`, `nosniff`, `Cross-Origin-Resource-Policy: same-origin`, `Referrer-Policy: no-referrer`).

Im Fenster „Bild-Engine“ steht der Abschnitt **Sicherheit**:

- **Nur auf diesem Mac**: der Server ist an Loopback gebunden.
- **Kein Netzverkehr**: Während eines Renders und einer Chat-Antwort schaut Studio alle 2 s mit `lsof`, ob der Server oder die Bild-Engine eine Verbindung nach außen hat. Das ist eine Stichprobe, kein Paketfilter.
- **Engine geprüft**: sha256 von `draw-things-cli` gegen die geprüfte Fassung. Weicht sie ab, sind Bildaufträge gesperrt.
- **Modelle geprüft**: Manifest `daten/modell-manifest.json` mit Größe und sha256 jeder Gewichtsdatei unter `modelle/`. Beim Start vergleicht Studio Größe und Änderungszeit; neue oder geänderte Dateien hasht es im Hintergrund, nur wenn die Werkbank frei ist. „Jetzt prüfen“ rechnet alle Prüfsummen neu (~20 s für 48 GB). Ein Befund „Prüfsumme weicht ab“ bleibt auch nach einem Neustart stehen, bis die Datei wieder stimmt oder du ihn übernimmst. Hast du ein Modell absichtlich ersetzt, übernimmt „Stand übernehmen“ den neuen Stand.

Zur Laufzeit geht nichts ins Internet: Studio setzt `HF_HUB_OFFLINE=1` und `TRANSFORMERS_OFFLINE=1`, bevor ein Modell geladen wird, und startet die Bild-Engine nur mit `--local --offline --no-download-missing`. Ein Befehl mit `--remote…`, `--cloud…` oder `--api-key` wird gar nicht erst gestartet.

## Betrieb (Akku, Speicher, Logdatei, Diagnose, Export)

Die Zeile „Betrieb“ unten in der Seitenleiste zeigt Strom und freien Platz und öffnet die Diagnose: Zustand, Messwerte (Zeit bis zum ersten Token, Sekunden pro Schritt), Versionen, die letzten Fehler und den Export. Prompts und Chat-Texte stehen dort nie. „Zeit bis zum ersten Token, wenn Qwen erst laden muss“ zählt vom Absenden bis zum ersten Wort, also mit Ladezeit.

- **Mac wach halten:** Während ein Bild rechnet oder Qwen antwortet, läuft `caffeinate -i`. Zugeklappt auf Akku schläft das MacBook trotzdem.
- **Akku:** Vor einem Final auf Akku fragt Studio nach („Trotzdem jetzt“ oder „Später rechnen“). Unter 20 % auf Akku startet kein neuer Auftrag; am Netzteil oder ab 25 % geht es weiter. Ist diese Pause schon aktiv, heißt der Knopf „Einreihen“: Das Final wartet dann in der Schlange, bis es weitergeht.
- **Später rechnen:** Ein so markiertes Final (Mond-Knopf in der Warteschlange) startet erst am Netzteil, wenn nichts anderes wartet, mit 3 Minuten Abkühlpause nach dem letzten Lauf.
- **Speicherwächter und Platz:** Vor dem Start der Engine müssen 10 GB (Entwurf) bzw. 11 GB (Final) Arbeitsspeicher frei sein; sonst wartet der Auftrag sichtbar, höchstens 10 Minuten. „Abbrechen“ und der Mond-Knopf („Später rechnen“) wirken auch in dieser Wartezeit. Unter 2 GB freiem Platz startet kein Render; das prüft Studio, bevor es Qwen entlädt, damit dein Chat geladen bleibt.
- **Logdatei:** `daten/logs/studio.log` (1 MB × 5, auch die rotierten Dateien nur für dich lesbar), ohne Prompts und ohne Geheimnisse.
- **Abgestürzte Antworten:** Eine entstehende Antwort wird alle 3 s gesichert. Nach einem Absturz steht sie als „Abgebrochen“ mit „Neu erzeugen“ im Chat.
- **Kaputte Chat-Dateien** (unlesbares JSON oder Nachrichten ohne Rolle/Text) werden nach `daten/defekt/chats/` kopiert und in der Seitenleiste gemeldet; das Original bleibt liegen.
- **Bild-Worker:** Stürzt er ab, startet Studio ihn neu und reiht hängende Aufträge wieder ein.
- **Export:** „Archiv herunterladen“ liefert ein ZIP mit Chats (JSON und Markdown) und Bildern samt Metadaten. Ohne Papierkorb, Logs, Modelle und Zugangsdaten. Verschwindet ein Bild während des Exports (z. B. in den Papierkorb), fehlt nur dieses; `LIESMICH.txt` nennt es unter „Übersprungen“.

- **Antwort reißt ab:** Wacht der Mac auf oder lädt der Tab neu, holt Studio die fehlenden Teile der laufenden Antwort nach und schreibt live weiter, ohne Lücke und ohne doppelten Text.

### Prüfungen vor dem Commit

Einmal einrichten:

```sh
cd web && npm install && npm run lint:setup && cd ..
scripts/install-hooks.sh
```

Danach prüft jeder Commit, was er ändert: `server/` mit ruff und pytest, `web/` mit tsc, ESLint und Vitest (zusammen etwa 25 s). Von Hand: `scripts/pre-commit.sh --alles`, im Web-Ordner `npm run check`. Im Notfall ohne Prüfung: `git commit --no-verify`. Entfernen: `scripts/install-hooks.sh --entfernen`.

### Neue Version der Bild-Engine

1. Programm nach `~/Projekte/studio/engine/<version>/draw-things-cli` legen.
2. Qwen entladen, keine Bildaufträge laufen lassen.
3. `scripts/engine-pruefen.sh <version>` rechnet den Entwurf mit Seed 42 und vergleicht ihn Pixel für Pixel mit `engine/referenz/entwurf-s42.png` (`--final` prüft zusätzlich das Final, ~4 min).
4. `scripts/engine-pruefen.sh <version> --freigeben` trägt die Prüfsumme in `engine/freigaben.json` ein und biegt `engine/aktuell` um, aber nur, wenn das Bild bitgleich oder im Rauschen ist. Danach `./start.sh` neu starten. Zurück geht es genauso mit der alten Version.

Während der Prüfung liegt `engine/.pruefung.lock`. Studio startet dann keinen Bildauftrag (Seitenleiste: „Pausiert · Engine-Prüfung“) und lädt Qwen nicht; ein Chat meldet „Die Bild-Engine wird gerade geprüft“ und lässt sich danach mit „Neu erzeugen“ wiederholen. Antwortet Studio nicht eindeutig (Fehlerseite, Zeitüberschreitung), bricht das Skript lieber ab (Exit 3), statt neben Studio zu rechnen. Die Sperre wird vor jedem Bild neu geprüft. `--referenz-anlegen` zusammen mit `--freigeben` geht nur für die schon freigegebene Version: Eine neue Version wird immer zuerst gegen die alte Referenz geprüft.

Die Versionsnummer der eingebauten, geprüften Fassung steht nur in `server/src/studio_server/engine.py` (`ENGINE_VERSION`, `ENGINE_SHA256`). Für diese Version gilt immer die eingebaute Prüfsumme; ein Eintrag in `engine/freigaben.json` kann sie nicht überschreiben.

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

- Programm: `~/Projekte/studio/engine/aktuell/draw-things-cli` (Symlink auf `engine/v26.1128.0/`, ausführbar)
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
