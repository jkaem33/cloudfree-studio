# Cloudfree Studio – Handbuch

Das ausführliche Handbuch: Bedienung, Betrieb, Einstellungen und Fehlerbehebung. Einstieg und Installation stehen in der [README](../README.md) und in [INSTALLATION.md](INSTALLATION.md).

Privates, lokales KI-Studio für diesen Mac: Chat mit einem lokalen Sprachmodell (Qwen3.6 35B-A3B über MLX) und Bildgenerierung mit Qwen Image 2.1 über die **Draw Things Engine** (das quelloffene Kommandozeilenprogramm `draw-things-cli`, ohne App, immer offline). Nichts verlässt den Rechner. Technische Details stehen in [`SPEC.md`](../SPEC.md), die Produktbeschreibung in [`PRODUCT.md`](../PRODUCT.md).

Der Name „Cloudfree Studio“ gilt seit dem 16.12.2026 für alles Sichtbare (Oberfläche, Tab-Titel, Mitteilungen, Startausgabe). Interne Namen bleiben, damit die Daten an ihrem Platz bleiben: Paket `studio_server`, Befehl `studio-server`, Umgebungsvariablen `STUDIO_*`, Ordner `~/Projekte/studio/`.

- `server/` – Python-Server (FastAPI, uv-Projekt `studio-server`)
- `web/` – Oberfläche (React + Vite), wird nach `server/static/` gebaut
- Daten liegen außerhalb des Repos unter `~/Projekte/studio/`:
  - `modelle/Qwen3.6-35B-A3B-4bit/` – Textmodell für den Chat (~20 GB)
  - `engine/<version>/` (gültig ist, worauf `engine/aktuell` zeigt) und `modelle/drawthings/` – Draw Things Engine: Programm (0,6 GB) und vier .ckpt-Dateien (23,8 GB)
  - `medien/bilder/` – erzeugte Bilder mit Metadaten; `daten/` – Chats, Aufträge, Zeiten, Modell-Manifest

## Starten

**Am einfachsten: die Mac-App.** `Cloudfree` liegt unter `/Programme` (bzw. `/Applications`). Öffnen startet den Server und zeigt Cloudfree Studio in einem eigenen Fenster, ⌘Q stoppt ihn wieder. Details, Bauen und Installieren: [`mac-app/README.md`](../mac-app/README.md).

Ohne App, im Terminal:

1. Terminal öffnen und in den Repo-Ordner wechseln: `cd ~/Projekte/studio/website`
2. Cloudfree Studio starten:

   ```bash
   ./start.sh
   ```

   Das Skript prüft `uv` und `npm`, installiert bei Bedarf die Abhängigkeiten, baut die Oberfläche neu, wenn sich etwas in `web/` geändert hat, meldet fehlende Dateien der Bild-Engine (nur als Hinweis) und startet den Server.
3. Im Browser auf dem Mac `http://localhost:8790` öffnen. Es gibt keinen Login: Cloudfree Studio ist nur auf diesem Mac erreichbar.
4. Beenden mit `Ctrl+C` im Terminal. Ein laufender Bildauftrag wird dabei abgebrochen.

Es läuft immer nur ein Cloudfree Studio pro Datenordner. Startest du ein zweites (oder läuft auf Port 8790 noch ein älteres Cloudfree Studio, auch eins aus der Zeit mit Heimnetz-Zugang), bricht der Start mit „Cloudfree Studio läuft schon …“ bzw. „Auf Port 8790 antwortet schon ein Server“ ab, bevor er etwas anfasst. Dann erst das alte Terminalfenster mit `Ctrl+C` beenden und `./start.sh` neu starten.

Nur den Server starten: `cd server && uv run studio-server`. Tests: `cd server && uv run pytest`.

Einstellungen über Umgebungsvariablen: `STUDIO_HOME` (Standard `~/Projekte/studio`), `STUDIO_MODEL_DIR` (Textmodell), `STUDIO_ENGINE_BIN` (Standard `~/Projekte/studio/engine/aktuell/draw-things-cli`, ohne Symlink die eingebaute Version), `STUDIO_ENGINE_MODELS` (Standard `~/Projekte/studio/modelle/drawthings`), `STUDIO_HOST` (Standard `127.0.0.1`; nur `127.0.0.1`, `::1` oder `localhost` erlaubt, alles andere bricht den Start ab), `STUDIO_ENGINE_SHA256` (erwartete Prüfsumme der Bild-Engine; Standard: die geprüfte v26.1128.0, leer = nicht prüfen), `STUDIO_PORT` (Standard `8790`), `STUDIO_LLM_IDLE_MINUTES` (Standard `15`; Minuten ohne Nutzung, bis das Textmodell entladen wird, `0` = nie automatisch).

## Zustand der Bild-Engine

Unten in der Seitenleiste steht immer die Zeile der Bild-Engine: Punkt (grün = bereit, gelb = Problem, rot = Cloudfree Studio nicht erreichbar), „Draw Things Engine“ und ein Info-Symbol. Ein Klick öffnet das Fenster „Bild-Engine“ (nur zum Lesen):

- Name und Version der Engine (z. B. v26.1128.0)
- „Bereit“ oder der vollständige Hinweis, was fehlt; dazu die betroffenen Modelldateien
- die Zeiten für Entwurf und Final bei 1216 × 896, jeweils mit „n Läufe“ (gemessen in Cloudfree Studio) oder „Richtwert“

Es gibt nichts umzuschalten und nichts zu speichern. Dasselbe Fenster öffnet sich über „Details“ im Eingabefeld, wenn die Engine nicht bereit ist.

## Nur auf diesem Mac (Entscheidung vom 16.12.2026)

Cloudfree Studio läuft nur im Browser auf diesem Mac. Der Server lauscht ausschließlich auf `127.0.0.1` und `::1`; iPhone, iPad und andere Geräte im WLAN erreichen ihn nicht. Deshalb gibt es keinen Zugangscode und keinen Login mehr. Die alten Dateien `daten/zugangscode.txt` und `daten/sitzungsschluessel.txt` liest Cloudfree Studio nicht mehr.

Geschützt wird gegen fremde Webseiten im selben Browser: Cloudfree Studio antwortet nur auf den Host `localhost`, `127.0.0.1` oder `[::1]` mit dem richtigen Port (gegen DNS-Rebinding), lehnt Anfragen anderer Seiten ab (`Origin`, `Sec-Fetch-Site`) und schickt strenge Sicherheits-Header (CSP mit `frame-ancestors 'none'`, `nosniff`, `Cross-Origin-Resource-Policy: same-origin`, `Referrer-Policy: no-referrer`).

Im Fenster „Bild-Engine“ steht der Abschnitt **Sicherheit**:

- **Nur auf diesem Mac**: der Server ist an Loopback gebunden.
- **Kein Netzverkehr**: Während eines Renders und einer Chat-Antwort schaut Cloudfree Studio alle 2 s mit `lsof`, ob der Server oder die Bild-Engine eine Verbindung nach außen hat. Das ist eine Stichprobe, kein Paketfilter.
- **Engine geprüft**: sha256 von `draw-things-cli` gegen die geprüfte Fassung. Weicht sie ab, sind Bildaufträge gesperrt.
- **Modelle geprüft**: Manifest `daten/modell-manifest.json` mit Größe und sha256 jeder Gewichtsdatei unter `modelle/`. Beim Start vergleicht Cloudfree Studio Größe und Änderungszeit; neue oder geänderte Dateien hasht es im Hintergrund, nur wenn die Werkbank frei ist. „Jetzt prüfen“ rechnet alle Prüfsummen neu (~20 s für 48 GB). Ein Befund „Prüfsumme weicht ab“ bleibt auch nach einem Neustart stehen, bis die Datei wieder stimmt oder du ihn übernimmst. Hast du ein Modell absichtlich ersetzt, übernimmt „Stand übernehmen“ den neuen Stand.

Zur Laufzeit geht nichts ins Internet: Cloudfree Studio setzt `HF_HUB_OFFLINE=1` und `TRANSFORMERS_OFFLINE=1`, bevor ein Modell geladen wird, und startet die Bild-Engine nur mit `--local --offline --no-download-missing`. Ein Befehl mit `--remote…`, `--cloud…` oder `--api-key` wird gar nicht erst gestartet.

## Chat

- **Grundanweisung:** Qwen bekommt vor jedem Chat eine feste Anweisung aus `daten/grundanweisung.md`: Datum und Uhrzeit, Deutsch mit „du“, lokal und offline, zwei Sätze zu Cloudfree Studio. Du kannst sie in der Datei oder unter ⋯ → „Personas und Notizen“ → „Grundanweisung“ ändern; leer heißt Standardfassung. „Standard einsetzen“ setzt nur die Fassung von Cloudfree Studio ins Feld; ersetzt wird deine erst mit „Speichern“. Schließt du den Dialog mit ungespeicherten Änderungen, fragt Cloudfree Studio „Verwerfen?“.
- **Antwortlänge:** bis 8k Token, mit Denken 16k. Endet eine Antwort an der Grenze, steht „Antwort gekürzt“ darunter; „Weiter“ lässt Qwen an der Stelle weiterschreiben.
- **Antwortstil:** „Präzise · Normal · Kreativ“ im Chip unter dem Eingabefeld. Normal mit Denken ist die Empfehlung von Qwen, dazu ein Malus gegen Wiederholungsschleifen.
- **Neu erzeugen und Bearbeiten:** Der Kreispfeil unter der letzten Antwort ersetzt sie. Der Stift an einer eigenen Nachricht ändert sie; alles danach wird neu beantwortet (keine Zweige). „Erneut senden“ an einer Frage ohne Antwort beantwortet sie an ihrer Stelle.
- **Kurze KI-Titel:** Nach der ersten Antwort schreibt das kleine Helfer-Modell (Qwen3.5 4B, ~3,4 GB, eigener Prozess) einen Titel aus 3–5 Wörtern, aber nur, wenn kein Bildauftrag wartet und reichlich Speicher frei ist. Ist Qwen3.6 ohnehin geladen, schreibt es den Titel selbst, sobald es mit der Antwort fertig ist; das kleine Modell lädt dann nicht zusätzlich. Einen eigenen Titel überschreibt es nie. Nach 2 Minuten ohne Aufgabe beendet es sich.
- **Export:** ⋯ in der Kopfzeile: „Als Markdown laden“, „Ganzen Chat kopieren“, „Drucken oder als PDF …“ (nur der Verlauf, ohne Seitenleiste).
- **Personas:** Profile wie Schreibhilfe, Code oder Steuern mit eigener Anweisung, Denk-Voreinstellung und Antwortstil (`daten/personas.json`). Auswahl im Chip „Standard“ unter dem Eingabefeld; jeder Chat merkt sich seine Persona. Eine Persona setzt Denken und Antwortstil (das Menü sagt, worauf); „Standard“ stellt deine vorherige Einstellung wieder her.
- **„Merk dir das“:** Schreibst du „Merk dir, dass …“, fragt Cloudfree Studio unter der Antwort „Als Notiz merken?“. Das Lesezeichen an einer eigenen Nachricht tut dasselbe. Gespeichert wird nur, was du bestätigst (`daten/notizen.json`); die Notizen gehen mit jeder Antwort an Qwen und lassen sich im Dialog ändern oder löschen (Löschen fragt kurz nach). Bei verschachtelten Sätzen („dass ich morgens früh aufstehe“) stellt Cloudfree Studio nichts um, sondern lässt dir den Satz zum Prüfen stehen.
- **Kontext:** Die Kopfzeile zeigt z. B. „12k / 64k“. Ab 48k schlägt Cloudfree Studio „Zusammenfassen und neu weiter“ vor: Qwen fasst den Chat zusammen, und es geht in einem neuen Chat mit dieser Zusammenfassung weiter. Bei 64k ist der Chat voll.
- **Suchen und Anheften:** Das Suchfeld oben in der Seitenleiste durchsucht Titel, alle Nachrichten und angehängte Dokumente (Groß/klein, Umlaute und ß egal; mehrere Wörter müssen alle vorkommen). Ein Klick auf einen Treffer öffnet den Chat an der Stelle und markiert die Wörter kurz; ein Treffer im Dokument öffnet gleich die Seite. Esc leert das Feld. „Anheften“ im ⋯-Menü eines Chats (Seitenleiste oder Kopfzeile) stellt ihn unter „Angeheftet“ ganz oben.
- **Dokumente:** Die Büroklammer im Eingabefeld (oder Ziehen irgendwo auf den Chat) hängt PDF, TXT oder Markdown an. Eine Datei, die neben dem Chat landet, ersetzt Cloudfree Studio nicht mehr im Tab. Cloudfree Studio liest den Text sofort auf dem Mac heraus und speichert nur den Text, nicht die Datei. Qwen bekommt die Seiten mit Nummern und nennt sie als „(S. 3)“; ein Klick darauf zeigt die Seite. Bei mehreren PDFs zeigt die Seitenansicht oben, in welchen Dokumenten es diese Seite gibt, und du wählst. Ein PDF, an dem der Leser länger als 60 s rechnet, bricht Cloudfree Studio ab. Nicht gesendete Anhänge räumt Cloudfree Studio nach 24 h weg, auch ohne Neustart. Grenzen: 25 MB je Datei, etwa 19k Token je Dokument (längere PDFs: nur die ersten Seiten, das steht dann am Anhang), 5 Dokumente je Nachricht. Gescannte PDFs ohne Text gehen nicht (keine Texterkennung). Lange Dokumente kosten Vorrechenzeit, auf dem M5 etwa 25–70 s für 19k Token.
- **Code und Formeln:** Code-Blöcke bekommen Farben und klappen ab 30 Zeilen ein; Formeln erscheinen gesetzt (KaTeX). Beides lädt erst, wenn eine Antwort es braucht. HTML-Blöcke haben „Vorschau“: abgeschottet, ohne JavaScript und ohne Netzwerk.
- **Bilder im Chat:** Die Büroklammer nimmt auch Fotos (PNG, JPEG, WebP, HEIC), ebenso Ziehen auf den Chat oder Einfügen mit ⌘V (z. B. ein Bildschirmfoto). Qwen3.6 sieht sie mit seinem eingebauten Bildverständnis: Belege nachrechnen, Schilder lesen, Fotos beschreiben. Cloudfree Studio speichert nur eine verkleinerte Kopie (1024 px) ohne Ortsdaten und andere Metadaten in `daten/chatbilder/`. Höchstens 4 Bilder je Nachricht; im Verlauf sieht Qwen die neuesten 6. Das erste Bild lädt Qwen einmal neu „mit Bildverständnis“ (einige Sekunden); danach antwortet Qwen in diesem Modus auch auf kurze Text-Fragen. Schreibst du danach in einem längeren Chat ohne Bilder weiter, lädt Qwen einmal zurück in den schnellen Textmodus mit Prompt-Cache (5–15 s), statt bei jeder Nachricht den ganzen Verlauf neu zu lesen. Ein Klick auf das Bildchen an deiner Nachricht zeigt das Bild so, wie Qwen es gesehen hat. Gesendete Bilder bleiben, solange ein Chat sie zeigt (auch im Papierkorb der Chats, `daten/chats/papierkorb/`). Löschst du einen Chat dort endgültig, entfernt Cloudfree Studio seine Bilder innerhalb einer Stunde. Kann eine Nachricht nicht starten (z. B. Kontext voll), bleiben ihre Bilder im Eingabefeld und lassen sich mit × wieder entfernen.
- **Diktieren:** Das Mikrofon neben der Büroklammer (und im Bild-Modus neben den Stil-Bausteinen) nimmt über das Mikrofon des Mac auf. Noch einmal klicken: Whisper schreibt den Text lokal ab (Bruchteile einer Sekunde) und setzt ihn an die Cursorstelle. Esc verwirft die Aufnahme, nach 2 Minuten endet sie von selbst. Die Aufnahme wird nirgends gespeichert. Beim ersten Mal fragt der Browser, ob localhost das Mikrofon benutzen darf. Bei Stille fügt Cloudfree Studio nichts ein.
- **Wissen aus deinen Ordnern:** Unter Einstellungen → Wissen gibst du Ordner frei („Ordner hinzufügen …“, nur in deinem Benutzerordner; Schnellwahl Dokumente, Schreibtisch, Downloads, iCloud Drive). Cloudfree Studio liest darin PDF (mit Text), TXT und Markdown, auch in Unterordnern, aber nur im Leerlauf und am Netzteil, mit einem kleinen lokalen Embedding-Modell (~2,4 GB). Ist im Chat der Chip „Wissen“ an, sucht Cloudfree Studio zu deiner Frage die passenden Stellen und gibt sie Qwen mit; solange steht „Sucht in deinen Ordnern …“ unter der Frage. Über der Frage steht dann „3 Fundstellen aus deinen Ordnern“; Qwen nennt sie als W1, W2 …, und ein Klick zeigt den Auszug mit Pfad. Passt nichts, steht das über der Frage. „Frage ausprobieren“ in den Einstellungen zeigt, was Qwen bekäme. Eine Freigabe entfernen löscht nur Studios Index, nie deine Dateien. Nicht lesbare Dateien (z. B. Scans ohne Text) listet Cloudfree Studio dort auf. Dateien, die nur in iCloud liegen („Mac-Speicher optimieren“), lädt Cloudfree Studio nie herunter: Sie stehen als „nur in iCloud, nicht geladen“ in der Liste und kommen dran, sobald du sie im Finder lädst. Eine große Datei, bei der Cloudfree Studio unterbrochen wird, macht später an derselben Stelle weiter. Beim ersten Lesen in Dokumente oder Schreibtisch fragt macOS vielleicht, ob das Terminal (bzw. Python) darauf zugreifen darf.
- **Prompt-Cache:** Qwen behält den Rechenstand des zuletzt benutzten Chats. Die nächste Nachricht im selben Chat wird nur angehängt, das erste Wort kommt dann bei langen Chats fast sofort (Labor: 39–45× schneller). Nach Bearbeiten, Neu erzeugen, Wechsel des Chats, der Persona oder der Notizen und nach dem Entladen rechnet Qwen einmal alles neu.

## Bild (16.12.2026)

- **Deutsche Beschreibungen und Suche:** Im Leerlauf schreibt das Helfer-Modell (Qwen3.5 4B mit Bildverständnis) zu jedem Bild eine kurze deutsche Beschreibung und Schlagwörter. Sie stehen im Bildbetrachter unter dem Prompt, und die Galerie-Suche findet Bilder darüber auch auf Deutsch („Parkbank Tauben“). „Neu schreiben“ verwirft eine Beschreibung. Es rechnet nur, wenn nichts anderes läuft und der Mac am Netzteil hängt, und hört nach dem nächsten Wort auf, sobald du etwas startest. Nach einem Bildauftrag wartet es die Abkühlpause ab, und nach jeder Minute Rechnen macht es 30 s Pause, damit der lüfterlose Air nicht stundenlang heiß läuft. Startet das Bildmodell nicht, versucht Cloudfree Studio es dreimal mit wachsender Pause und zeigt dann „Das Bildmodell ließ sich nicht starten“ (neuer Versuch: Schalter aus und wieder an oder Cloudfree Studio neu starten). Pausieren: Einstellungen → Wissen → „Bilder beschreiben“.
- **Im Chat besprechen und prüfen lassen:** Im Bildbetrachter öffnet „Besprechen“ einen neuen Chat mit dem Bild im Eingabefeld. „Prüfen lassen“ schickt das Bild gleich an Qwen3.6: Stimmt die Schrift, passt das Bild zum Prompt, gibt es Fehler an Händen oder Gesichtern? Am Ende steht ein besserer Prompt; „Im Bild-Modus verwenden“ legt ihn ins Eingabefeld für den nächsten Entwurf.

Gemessen und begründet im Labor: `~/Projekte/studio/medien/labor-2026-12-16/LABOR.md`.

- **Final als Verfeinerung:** „Als Final verfeinern“ im Viewer nimmt den Entwurf als Ausgangsbild (img2img mit dem Basismodell, gleiche Größe, gleicher Seed): Komposition und Schrift bleiben, das Detail wird feiner, etwa 70 s statt gut 4 Minuten. Der Pfeil daneben öffnet den Regler „Nah am Entwurf ↔ Frei“ (0,35–0,75, Standard 0,55; ab 0,7 wird es leicht körnig) und „Lieber frei neu rechnen“ (40 Schritte, anderes Bild). Das Final liegt in der Galerie auf seinem Entwurf (kleine Kante darunter, Stapel-Symbol); im Viewer zeigt „Vergleichen“ oder die Taste V beide Bilder mit einem Schieber.
- **Kein Negativ-Prompt mehr:** Bei diesen Modellen (CFG 1) wirkt er nicht. Das Feld ist weg; ältere Bilder zeigen ihren gespeicherten Negativ-Prompt weiter an.
- **Varianten ×4:** Der Chip „×4“ im Composer startet vier Entwürfe mit Seed s, s+1, s+2, s+3. Sie stehen in der Galerie nebeneinander mit „1/4“ bis „4/4“. Im Viewer macht „Varianten ×4“ vier neue aus einem Entwurf (nicht an bearbeiteten Bildern). Steht der Composer auf Final, stellt „×4“ auf Entwurf um, denn Varianten gibt es nur als Entwurf. Rund 3 Minuten Volllast; das folgende Final wird wärmer und langsamer.
- **Formate:** dazu 4:5, 3:2, 2:3, 21:9 und iPhone-Hintergrund. Eine 2-Megapixel-Stufe gibt es bewusst nicht (8,7 min, die Schrift wird schlechter).
- **Hochskalieren:** im Viewer 2× (~15 s) oder 4×, ohne neues Bild (ESRGAN). Braucht `realesrgan_x2plus_f16.ckpt` bzw. `realesrgan_x4plus_f16.ckpt` in `modelle/drawthings/`; fehlt die Datei, sagt Cloudfree Studio das.
- **Ändern …:** im Viewer eine Anweisung („Change the sign so it reads …“), gerechnet mit Turbo in ~70 s. Mit „Nur an einer Stelle“ übermalst du die Stelle im Bild; außerhalb bleibt das Original Pixel für Pixel. Gut für Schrift und Gegenstände, schwach für Licht und Tageszeit. Ändere immer vom Original aus, jede Runde macht das Bild etwas körniger. Beim Übermalen nimmt „Zurück“ (oder ⌘Z, oder ⌫) den letzten Strich zurück, „Leeren“ alle. Markieren geht nur mit Maus oder Trackpad. Esc schließt nur „Ändern“, der Viewer bleibt offen; F, V und ⌫ wirken dort nicht auf das Bild. „Prompt übernehmen“ und „Als Final verfeinern“ nehmen bei einem bearbeiteten Bild die Szene des Originals, nicht die Anweisung.
- **Eigenes Foto:** das Bild-Symbol im Composer (oder Ziehen aufs Eingabefeld) nimmt PNG, JPEG, WebP und HEIC. Cloudfree Studio speichert nur eine bereinigte Kopie ohne EXIF und Ortsdaten in `daten/vorlagen/` und räumt sie nach 24 h weg, wenn nichts sie mehr braucht. „Ausgangsbild“ mit Stärke (niedrig = nah am Foto) oder „Referenz“ (Vorbild für Person, Kleidung, Stimmung). Ziehst du etwas anderes als ein Bild aufs Eingabefeld (PDF, ZIP), sagt Cloudfree Studio das; eine Datei, die neben dem Eingabefeld landet, ersetzt Cloudfree Studio nicht im Tab. Fotos über 100 Megapixel lehnt Cloudfree Studio ab.
- **Figuren:** „@“ im Composer setzt eine Figur ein oder öffnet „Figuren“. Eine Figur hat Namen, Beschreibung (englisch) und ein Foto. „@Mia“ im Prompt wird zur Beschreibung, das Foto geht als Referenz mit. Das macht Figuren ähnlich, nicht identisch; höchstens zwei pro Bild. „@Name“ landet an der Stelle des Cursors. Varianten, Final, „Prompt übernehmen“ und „Erneut“ behalten „@Mia“, damit das Foto wieder mitgeht.
- **Favoriten, Sterne, Suche:** Stern im Viewer (Taste F) und 1–5 Sterne bei „Bewertung“. Das Suchfeld oben im Bild-Modus sucht in Prompts, Blattnummern, Anweisungen und Figuren über die ganze Galerie, Umlaute egal. Die Galerie-Ansichten (Alle, Entwürfe, Finals, Favoriten) filtert der Server, die Zahlen stimmen also auch bei tausend Bildern. „Alle Bilder“ zählt Kacheln: Ein Entwurf unter seinem Final zählt nicht extra. VoiceOver sagt nach der Suche, wie viele Bilder gefunden wurden.
- **Papierkorb:** „In den Papierkorb“ (oder ⌫ im Viewer) fragt nicht mehr, sondern bietet im Hinweis „Rückgängig“. Die Ansicht „Papierkorb“ zeigt alle Bilder dort mit „Wiederherstellen“ (der Fokus springt danach zum nächsten Bild). Cloudfree Studio löscht nie endgültig; das geht nur im Finder (`medien/papierkorb/`).
- **Herunterladen:** mit sprechendem Namen (`B-0012_final_watchmaker-workshop.png`) und Prompt, Seed und Modell in der PNG. „PNG ohne Metadaten“ zum Weitergeben; ältere JPEG-Bilder kommen dabei als PNG ohne EXIF und Ortsdaten.
- **Erneut:** An einem fehlgeschlagenen Auftrag startet „Erneut“ genau denselben Auftrag noch einmal: gleiche Art (Verfeinern, Ändern, Retusche, Hochskalieren, Foto), gleiche Anweisung, gleiches Foto, gleiche Figuren. Liegt das Ausgangsbild inzwischen im Papierkorb, sagt Cloudfree Studio das. Fehlt einem Auftrag beim Start sein Ausgangsbild, scheitert er sofort, ohne Qwen dafür zu entladen.
- **Laufendes Final:** Eine Live-Vorschau gibt die Engine nicht her. Beim Verfeinern zeigt die Kachel deshalb den Entwurf gedimmt unter dem Fortschritt. Ein heller Schleier liegt über dem Teil, der noch kommt, und weicht mit jedem Schritt nach rechts. Ist das Final fertig, blendet die Kachel in einer Sekunde vom Entwurf ins Final über.
- **Stil-Bausteine:** Das Paletten-Symbol im Composer hängt einen englischen Zusatz an den Prompt, z. B. „Kleinbildfilm“ (`shot on 35mm film, natural film grain, soft contrast`), „Produktfoto“, „Porträt“, „Goldene Stunde“ oder „Aquarell“. Der Text steht sichtbar im Feld und lässt sich bearbeiten. Ein Haken zeigt, welche Bausteine schon drin sind; noch einmal wählen nimmt den Baustein wieder heraus. Das Menü bleibt offen, du kannst mehrere nacheinander wählen (Esc schließt). Kostet keinen Speicher.
- **Prompt-Verlauf:** Pfeil nach oben im leeren Prompt-Feld (oder mit dem Cursor ganz vorn) holt frühere Prompts zurück, Pfeil nach unten geht wieder vor, Esc bringt deinen eigenen Text zurück. Über dem Feld steht „Früherer Prompt 2 von 14“. Der Verlauf liegt nur in diesem Browser (`localStorage`, die letzten 50); dazu kommen die Prompts der geladenen Galerie, bearbeitete Bilder ausgenommen.
- **Englische Prompts:** Erkennt Cloudfree Studio einen englischen Prompt (etwa nach „Mit Qwen verbessern“), bekommt das Feld `lang="en"`, und macOS korrigiert und unterstreicht nichts mehr auf Deutsch. Deutsche Ideen bleiben deutsch geprüft. Das gilt auch für „Ändern …“ und die Figuren-Beschreibung (die ist immer englisch).

## Bilder aus dem Chat und Storyboards (16.12.2026)

- **Bild im Chat bestellen:** Schreib im Chat zum Beispiel „Mal mir die Werkstatt bei Nacht“. Qwen bestellt selbst einen Entwurf; unter der Antwort erscheint eine Karte mit Blattnummer, Fortschritt und danach dem Bild. „Ansehen“ öffnet es groß, „Als Final“ rechnet daraus ein Final (nur auf deinen Klick), „Abbrechen“ hält den Auftrag an. Für den Render wird Qwen entladen; bei deiner nächsten Nachricht lädt es neu (einige Sekunden) und weiß, dass das Bild fertig ist. Sehen kann Qwen das Bild nicht; dafür gibt es „Im Chat besprechen“ im Bildbetrachter. Ausschalten: Einstellungen → Chat → „Bilder im Chat“.
  - Hängt im Chat ein Dokument oder kommen Fundstellen aus „Wissen“ dazu, bestellt Qwen nicht selbst: Die Karte ist gestrichelt und heißt „Vorschlag“. Mit „Entwurf bestellen“ rechnet Cloudfree Studio ihn, „Verwerfen“ lässt ihn fallen. So kann Text aus einer Datei keine Bilder auslösen.
  - Pro Antwort bestellt Cloudfree Studio höchstens 4 Entwürfe. Wollte Qwen mehr, steht unter den Karten, wie viele entfallen sind.
  - „Als Final“ zeigt danach „Final eingereiht“, damit kein zweites entsteht. Lehnst du die Akku-Frage ab, passiert nichts weiter.
- **Storyboard:** Im Bild-Modus links „Neues Storyboard“. Geschichte eintippen, Zahl der Shots (2–12), Format und optional einen englischen Stil wählen, „Shotliste planen“. Qwen plant alle Shots in einem Lauf (du kannst die Seite verlassen). In der Shotliste änderst du Titel, Beschreibung und Prompt, sortierst mit den Pfeilen um, löschst oder fügst Shots hinzu; alles speichert sofort. Ein neuer Shot wird gespeichert, sobald er einen Prompt hat; lässt du das Prompt-Feld leer, markiert Cloudfree Studio es rot. „Alle rendern“ speichert vorher deine letzten Änderungen, reiht dann alle Shots als Entwürfe ein, und der Kontaktbogen zeigt sie in Reihenfolge. Am Bild: „Neu würfeln“ (neuer Seed; das alte Bild bleibt in der Galerie, aber nicht mehr im Kontaktbogen) und „Als Final rechnen“. Mit „Seed zufällig“ bekommt jeder Shot einen eigenen Seed, auch wenn eine Figur mit festem Seed darin vorkommt. Das Menü oben rechts plant neu oder löscht das Storyboard; die Bilder bleiben in der Galerie.
- **Figuren bleiben gleich:** Jede Figur hat jetzt einen festen Seed (Figuren-Dialog über „@“). Solange du im Eingabefeld keinen eigenen Seed setzt, rechnet jedes Bild mit `@Name` mit diesem Seed; Beschreibung und Referenzfoto gehen wie bisher mit. „Gleicher Seed für jedes Bild“ abschalten macht die Bilder wieder zufällig.

## Projekte und Nachtschicht (16.12.2026)

- **Projekte:** Oben in der Seitenleiste unter Chat | Bild steht „Alle Projekte“. Dort legst du ein Projekt an („Neues Projekt …“): Name, was Qwen darüber wissen soll (z. B. Termine, Farben, Beteiligte) und optional einen englischen Bildstil. Ist ein Projekt gewählt, zeigt die Seitenleiste nur seine Chats und die Galerie nur seine Bilder. Neue Chats und neue Bilder gehören automatisch dazu: Qwen bekommt in jedem Chat des Projekts den Kontext mit, und an jeden Bild-Prompt kommt der Stil (auch an Finals und an den Prompt-Helfer). Vorhandene Chats verschiebst du über „…“ › „In ein Projekt …“, Bilder über die Auswahl (⌘-Klick) › „Ins Projekt …“. „Alle Projekte“ zeigt wieder alles; in einem leeren Projekt bringt dich „Alle Projekte zeigen“ dorthin. Gibt es noch kein Projekt, legst du im Dialog „In ein Projekt …“ direkt eins an („Neues Projekt …“), und es ist gleich ausgewählt. Bei einer gemischten Auswahl wählst du das Ziel selbst, auch „Kein Projekt“. Schließt du den Projekt-Dialog mit Änderungen (Esc, daneben klicken, Abbrechen), fragt Cloudfree Studio „Änderungen verwerfen?“. Ein Projekt löschen lässt Chats und Bilder stehen.
- **Nachtschicht:** Im Bild-Modus links „Nachtschicht planen“. Ein oder mehrere englische Prompts eintippen, je Prompt die Zahl der Entwürfe (bis 48 pro Nacht), Format, wie viele Finals es morgens geben soll, und den Start („Ab 22 Uhr“ oder „Sofort“). Die Entwürfe stehen dann als „Später rechnen“ in der Warteschlange: Sie laufen nur am Netzteil, nach deinen eigenen Aufträgen und mit Abkühlpause dazwischen. Sind alle fertig, sieht sich Qwen jeden Entwurf an und vergibt Punkte mit einem Satz Begründung; die besten (ab 5 Punkten, verteilt auf deine Prompts) werden als Verfeinerung zu Finals. Bevor Qwen zum Bewerten geladen wird (etwa 23 GB), prüft Cloudfree Studio den freien Arbeitsspeicher; sind andere Apps zu groß, steht „Wartet auf Arbeitsspeicher“ da, und Cloudfree Studio versucht es alle 30 Sekunden neu. Morgens meldet Cloudfree Studio „Nachtschicht fertig“; die Übersicht zeigt die Finals und alle Entwürfe nach Punkten. Die Punkte sind Qwens Einschätzung, kein Messwert. „Jetzt starten“ wartet nicht auf die Nacht, „Abbrechen …“ nimmt alles Wartende aus der Schlange; Fertiges bleibt in der Galerie. Klapp den Air nachts nicht zu.
- **Eigene LoRA:** gibt es nicht. Die Bild-Engine (draw-things-cli v26.1128.0) kann LoRAs für Qwen Image 2.1 nicht trainieren („Unsupported LoRA trainer model version“).

## Bedienung (16.12.2026)

- **Befehlspalette ⌘K** (oder das ⌘-Symbol neben „Cloudfree Studio“): tippen und ↵. Findet Chats (Titel und Inhalt), Bilder (Prompt, Blattnummer), deine früheren Prompts und Aktionen wie „Qwen entladen“, „Final aus aktuellem Entwurf“, „Favoriten anzeigen“ oder „Betrieb“. „B-0012“, „b12“ oder nur „12“ springt direkt zu diesem Bild; liegt es im Papierkorb, sagt die Palette das. Geht eine Aktion gerade nicht, steht der Grund daneben. ⌘K noch einmal oder Esc schließt.
- **Neuer Chat** ist jetzt ⌘⇧O (vorher ⌘K).
- **? zeigt alle Tastaturkürzel.** Einzeltasten wirken nicht, solange du in einem Feld schreibst.
- **Viewer:** E rechnet das Final (wie „Als Final verfeinern“; gibt es schon eins, öffnet E es), P übernimmt den Prompt, F, V und ⌫ wie gehabt. Z oder Doppelklick zeigt das Bild in Originalgröße (100 %), noch einmal passt es wieder ein. Mit dem Trackpad zwei Finger auseinander zoomt bis 400 %, Ziehen oder Scrollen verschiebt, `+`, `−` und `0` gehen auch. Solange vergrößert ist, blättern Wischen und Pfeiltasten nicht weiter (die Pfeile verschieben dann); Esc passt erst ein und schließt beim zweiten Mal.
- **Galerie aufräumen:** Rechtsklick auf ein Bild öffnet ein Menü (Final, Varianten, Prompt übernehmen, Favorit, Papierkorb). ⌘-Klick wählt Bilder aus, ⇧-Klick alle bis zu diesem Bild, ⌘A alle geladenen (auch ohne vorherige Auswahl; mehr als 200 gehen in mehreren Paketen an den Server). Unten erscheint eine Leiste mit Favorit, Kein Favorit und „In den Papierkorb“; ⌫ tut dasselbe, Esc hebt die Auswahl auf. Der Papierkorb nimmt alle auf einmal, „Rückgängig“ holt alle zurück.

## Status, Warteschlange und Einstellungen (16.12.2026)

- **Wann ist es fertig?** Ein langer Auftrag zeigt die Uhrzeit („fertig gegen 14:32“), die Warteschlange „alles fertig gegen 14:51“. Die Schätzung kennt das lüfterlose Air: Es wird nach etwa einer Minute Volllast langsamer, und Cloudfree Studio lernt aus deinen langen Läufen, wie stark (`daten/waerme.json`). Läufe, die direkt nach einem anderen Render starten (Chip schon warm), zählen nicht. Werden die Schritte deutlich langsamer, steht leise „Chip warm · 6,8 s/Schritt“ in der Kachel.
- **Warteschlange steuern:** Zeilen am Griff links ziehen (oder Griff fokussieren und ↑/↓). Der Pfeil nach oben setzt einen Auftrag als Nächstes dran, auch einen für später. „Pausieren“ (über der Warteschlange, in der Seitenleiste oder in ⌘K) hält alles an; der laufende Auftrag rechnet zu Ende, die Pause übersteht einen Neustart. Auch ein Auftrag, der gerade auf freien Arbeitsspeicher wartet, startet dann nicht mehr. Startet ein Auftrag, während du ziehst, ordnen sich die übrigen trotzdem. „Fortsetzen“ geht weiter.
- **Speicher-Pille:** sagt „Qwen bereit · entlädt in 12 min“. Das Popover misst echt: was Qwen (mit „· mit Bildverständnis“ im Bildmodus), das Bildmodell, das Helfer-Modell, Whisper (nur kurz nach einem Diktat) und andere Apps gerade belegen, was frei ist, dazu Speicherdruck und Auslagerung. „Jetzt entladen“ gibt Qwens Speicher frei.
- **Prompt-Helfer während eines Bildes:** Qwen3.6 und das Bildmodell rechnen nie gleichzeitig. Den Prompt schreibt deshalb meist das kleine Helfer-Modell (Qwen3.5 4B, ~3,4 GB): sofort, auch während ein Bild rechnet („klein darf parallel“, Labor: kein Auslagern, aber beide werden etwas langsamer, ein Entwurf braucht dann ~10–15 s länger). Über dem Eingabefeld steht, wer schreibt („Qwen3.5 4B schreibt den Prompt · neben dem Bildauftrag …“). Ist Qwen3.6 schon geladen und frei, schreibt Qwen3.6. Nur wenn das Helfer-Modell fehlt oder zu wenig Speicher frei ist, steht der Grund über dem Eingabefeld, und „Danach verbessern“ reiht Qwen3.6 direkt hinter dem laufenden Bild ein. Braucht ein Render den Platz, entlädt Cloudfree Studio ein untätiges Helfer- oder Diktat-Modell zuerst (ebenso die Modelle der Leerlauf-Arbeit, im Popover als „Leerlauf · Bildbeschreibung/Embedding“). Bevor Qwen3.6 lädt, gehen alle untätigen kleinen Modelle aus dem Speicher; und fehlt für Diktat, Prompt-Helfer oder die Suche in deinen Ordnern der Platz, weicht zuerst die Leerlauf-Arbeit.
- **Fertig-Meldung:** Der Tab zeigt den Fortschritt („62 % · B-0004“). Mitteilungen vom Mac schaltest du in den Einstellungen ein; der Browser fragt einmal nach Erlaubnis. Sie kommen nur, wenn Cloudfree Studio gerade nicht vorn ist, und nennen nur die Blattnummer, nie deinen Prompt (macOS hebt Mitteilungen in der Mitteilungszentrale auf). Im Bild-Modus kommt ein Hinweis mit „Ansehen“, wenn das fertige Bild nicht zu sehen ist.
- **Einstellungen** (⌘, oder das Zahnrad neben ⌘): wann Qwen entlädt, Standardformat für neue Bilder, Mitteilungen und Tab-Titel, ab wann „nachts“ ist und wie lang die Abkühlpause dauert, eine Frist für den Papierkorb (Standard: nie; mit Frist löscht Cloudfree Studio ältere Bilder endgültig und fragt vorher), Grundanweisung und Personas. Die Bild-Engine bleibt fest eingestellt; die Seite zeigt nur, was sie nutzt. Gespeichert in `daten/einstellungen.json`.

## Betrieb (Akku, Speicher, Logdatei, Diagnose, Export)

Die Zeile „Betrieb“ unten in der Seitenleiste zeigt Strom und freien Platz und öffnet die Diagnose: Zustand, Messwerte (Zeit bis zum ersten Token, Sekunden pro Schritt), Versionen, die letzten Fehler und den Export. Prompts und Chat-Texte stehen dort nie. „Zeit bis zum ersten Token, wenn Qwen erst laden muss“ zählt vom Absenden bis zum ersten Wort, also mit Ladezeit.

- **Mac wach halten:** Während ein Bild rechnet oder Qwen antwortet, läuft `caffeinate -i`. Zugeklappt auf Akku schläft das MacBook trotzdem.
- **Akku:** Vor einem Final auf Akku fragt Cloudfree Studio nach („Trotzdem jetzt“ oder „Später rechnen“). Unter 20 % auf Akku startet kein neuer Auftrag; am Netzteil oder ab 25 % geht es weiter. Ist diese Pause schon aktiv, heißt der Knopf „Einreihen“: Das Final wartet dann in der Schlange, bis es weitergeht.
- **Später rechnen:** Ein so markiertes Final (Mond-Knopf in der Warteschlange) startet erst am Netzteil, wenn nichts anderes wartet, mit 3 Minuten Abkühlpause nach dem letzten Lauf.
- **Speicherwächter und Platz:** Vor dem Start der Engine müssen 10 GB (Entwurf) bzw. 11 GB (Final) Arbeitsspeicher frei sein; sonst wartet der Auftrag sichtbar, höchstens 10 Minuten. „Abbrechen“ und der Mond-Knopf („Später rechnen“) wirken auch in dieser Wartezeit. Unter 2 GB freiem Platz startet kein Render; das prüft Cloudfree Studio, bevor es Qwen entlädt, damit dein Chat geladen bleibt.
- **Logdatei:** `daten/logs/studio.log` (1 MB × 5, auch die rotierten Dateien nur für dich lesbar), ohne Prompts und ohne Geheimnisse.
- **Abgestürzte Antworten:** Eine entstehende Antwort wird alle 3 s gesichert. Nach einem Absturz steht sie als „Abgebrochen“ mit „Neu erzeugen“ im Chat.
- **Kaputte Chat-Dateien** (unlesbares JSON oder Nachrichten ohne Rolle/Text) werden nach `daten/defekt/chats/` kopiert und in der Seitenleiste gemeldet; das Original bleibt liegen.
- **Bild-Worker:** Stürzt er ab, startet Cloudfree Studio ihn neu und reiht hängende Aufträge wieder ein.
- **Export:** „Archiv herunterladen“ liefert ein ZIP mit Chats (JSON und Markdown) und Bildern samt Metadaten. Ohne Papierkorb, Logs, Modelle und Zugangsdaten. Verschwindet ein Bild während des Exports (z. B. in den Papierkorb), fehlt nur dieses; `LIESMICH.txt` nennt es unter „Übersprungen“.

- **Antwort reißt ab:** Wacht der Mac auf oder lädt der Tab neu, holt Cloudfree Studio die fehlenden Teile der laufenden Antwort nach und schreibt live weiter, ohne Lücke und ohne doppelten Text.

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

Während der Prüfung liegt `engine/.pruefung.lock`. Cloudfree Studio startet dann keinen Bildauftrag (Seitenleiste: „Pausiert · Engine-Prüfung“) und lädt Qwen nicht; ein Chat meldet „Die Bild-Engine wird gerade geprüft“ und lässt sich danach mit „Neu erzeugen“ wiederholen. Antwortet Cloudfree Studio nicht eindeutig (Fehlerseite, Zeitüberschreitung), bricht das Skript lieber ab (Exit 3), statt neben Cloudfree Studio zu rechnen. Die Sperre wird vor jedem Bild neu geprüft. `--referenz-anlegen` zusammen mit `--freigeben` geht nur für die schon freigegebene Version: Eine neue Version wird immer zuerst gegen die alte Referenz geprüft.

Die Versionsnummer der eingebauten, geprüften Fassung steht nur in `server/src/studio_server/engine.py` (`ENGINE_VERSION`, `ENGINE_SHA256`). Für diese Version gilt immer die eingebaute Prüfsumme; ein Eintrag in `engine/freigaben.json` kann sie nicht überschreiben.

## Bild-Engine

Die Bild-Engine läuft pro Bildauftrag als eigener Prozess. Ist das Bild fertig (oder abgebrochen), endet der Prozess und der ganze Speicher des Bildmodells ist wieder frei. Vor jedem Bildauftrag entlädt Cloudfree Studio das Textmodell, weil beide nicht gleichzeitig in 32 GB passen. Jedes Bild merkt sich in seinen Metadaten, welche Engine es gerechnet hat; die Zeiten misst Cloudfree Studio je Preset und Bildgröße.

**Die Zeiten stehen live in Cloudfree Studio** (Fußzeile der Seitenleiste → „Bild-Engine“). Dort steht je Preset entweder „n Läufe“ (Mittel der echten Läufe in Cloudfree Studio) oder „Richtwert“ (noch kein Lauf in 1216×896). Gemessen wird mit der Cloudfree-Studio-Uhr vom Start des Prozesses bis zum fertigen Bild, also inklusive Programmstart, Laden und Speichern. Das ist die Zeit, die man wartet. Fehlgeschlagene Läufe (auch graue oder einfarbige Bilder) zählen nicht.

Ohne eigene Läufe zeigt Cloudfree Studio die Messung vom 16.12.2026 im Terminal als Richtwert: Entwurf 45 s (gemessen 41–54 s), Final 257 s. Der letzte Lauf in Cloudfree Studio am selben Tag (1216×896, lüfterloses MacBook Air M5) brauchte 44 s für den Entwurf und 214 s für das Final, bei ~15,5 GB System-Spitze; Engine und Modelle belegen 24,4 GB auf der Platte. Diese beiden Cloudfree-Studio-Zeiten stammen noch aus der Selbstauskunft des Programms („Total generation time“); seitdem misst Cloudfree Studio mit der eigenen Uhr, die Werte können deshalb um wenige Sekunden steigen.

### Entscheidung vom 16.12.2026

Bis zum 16.12.2026 konnte Cloudfree Studio zwischen der Draw Things Engine und MLX (mflux) umschalten. Der Besitzer hat sich an diesem Tag für die Draw Things Engine entschieden (1,7× schneller beim Entwurf, 2× beim Final, Schrift im Bild in 4 von 4 Testbildern richtig, 24,4 GB statt 37,5 GB). Messung, Bildvergleich und Begründung stehen in `~/Projekte/studio/medien/vergleich-2026-12-16/ENTSCHEIDUNG.md`.

Die mflux-Umgebung, die 8-Bit-Kopien und die Hugging-Face-Originale liegen im Papierkorb unter `~/.Trash/studio-mflux-2026-12-16`, bis der Besitzer ihn leert. Der mflux-Code und die Engine-Wahl sind aus Cloudfree Studio entfernt. Ältere Bilder, die mit mflux entstanden sind, zeigen im Viewer weiter „Engine: MLX (mflux)“.

### Draw Things Engine

Für jeden Bildauftrag startet Cloudfree Studio das Programm `draw-things-cli` (Version v26.1128.0) als eigenen Prozess, immer mit `--local --offline --no-download-missing`: kein Netz, keine Cloud, keine Downloads. Ist das Bild fertig, endet der Prozess und der Speicher des Bildmodells ist wieder frei. Die Draw-Things-App muss dafür nicht laufen.

Benötigte Dateien:

- Programm: `~/Projekte/studio/engine/aktuell/draw-things-cli` (Symlink auf `engine/v26.1128.0/`, ausführbar)
- Modelle in `~/Projekte/studio/modelle/drawthings/`:
  - `qwen_image_2.1_turbo_i8x.ckpt` (Entwurf, „Qwen Image 2.1 Turbo“)
  - `qwen_image_2.1_i8x.ckpt` (Final, „Qwen Image 2.1“)
  - `qwen_3_vl_8b_instruct_i8x.ckpt` (Text-Encoder, für beide)
  - `qwen_image_2.1_vae_f16.ckpt` (VAE, für beide)

Cloudfree Studio legt in diesem Ordner eine `custom.json` an (bzw. ergänzt sie), damit die Engine die beiden Qwen-Image-Modelle auch ohne Netz findet.

Einstellungen (gemessen, bitte nicht ändern): Entwurf 8 Schritte, Shift 6,5; Final 40 Schritte, Shift 1 mit auflösungsabhängigem Shift. Beide: CFG 1, Sampler „DDIM Trailing“, Seed-Modus „Scale Alike“, kein Hires-Fix. Final als Verfeinerung: Basismodell, 24 Schritte, Stärke 0,55 mit dem Entwurf als `--image`. Upscaler nur für „Hochskalieren“ (optional, `realesrgan_x2plus_f16.ckpt` und `realesrgan_x4plus_f16.ckpt` im selben Ordner, je ~34 MB).

## Fehlerbehebung: Bild-Engine

Zeigt Cloudfree Studio „Bild-Engine nicht bereit“, warten Bildaufträge, bis alles da ist. Cloudfree Studio prüft die Engine alle 10 Sekunden erneut; der Chat funktioniert weiter.

- **„Bild-Engine fehlt“ / „nicht ausführbar“:** Pfad prüfen (`STUDIO_ENGINE_BIN`), ggf. `chmod +x` auf die Datei.
- **„… fehlt“ / „… ist unvollständig“:** Modelldatei fehlt oder wird noch kopiert. Cloudfree Studio vergleicht die Dateigröße mit der erwarteten Größe.
- **„… ist nicht lesbar“:** Zugriffsrechte prüfen. Den Modellordner nie in den Container der Draw-Things-App legen (`~/Library/Containers/…`): Den kann die Engine nicht lesen und liefert dann nur graues Rauschen. Cloudfree Studio verweigert diesen Ordner deshalb.
- **„nur graues Rauschen geliefert“:** Die Engine konnte die Gewichte nicht lesen, obwohl die Dateien da sind. Cloudfree Studio verwirft solche Bilder.
- **„ein leeres, einfarbiges Bild geliefert“:** Die Engine hat eine einfarbige Fläche (z. B. ganz schwarz) gespeichert und trotzdem Erfolg gemeldet. Cloudfree Studio verwirft solche Bilder; der Auftrag endet mit Fehler und zählt nicht in die Zeiten. Zugriffsrechte des Modellordners prüfen und mit anderem Seed erneut versuchen.

Weitere Hinweise:

- **Chat wartet:** Während ein Bild entsteht, ist das Textmodell entladen, weil beide Modelle nicht gleichzeitig in 32 GB passen. Der Chat startet danach automatisch.
- **Arbeitsspeicher vom Textmodell freigeben:** Qwen belegt geladen ~20 GB. Cloudfree Studio gibt sie auf vier Wegen frei: automatisch nach 15 Minuten ohne Nutzung (einstellbar mit `STUDIO_LLM_IDLE_MINUTES`), sofort mit „Entladen“ in der Modell-Pille oben rechts (geht nur, während Qwen nicht antwortet oder lädt), vor jedem Bildauftrag und beim Beenden von Cloudfree Studio. Die nächste Chat-Nachricht lädt Qwen wieder (~4–6 s). Im Fenster der Pille steht, wann Qwen sich entlädt („Entlädt sich automatisch in ~12 min“) und warum es zuletzt entladen wurde.
- **Fortschritt:** Schritt und Phase kommen direkt aus der Engine („Modell lädt“, „rechnet Schritt 3 von 8“, „speichert“). Die Restzeit wird ab zwei fertigen Schritten aus der echten Schrittdauer berechnet, vorher aus den bisherigen Laufzeiten (`daten/timing.json`; ohne eigenen Lauf aus dem Richtwert).
- **Abbrechen:** Wartende und laufende Aufträge lassen sich abbrechen. Ein laufender Auftrag wird sofort beendet (SIGTERM an die Prozessgruppe); es bleibt keine halbe Datei zurück.
- **Wärme:** Das lüfterlose Air wird bei langen Läufen langsamer (Final: Schritte von ~4 auf ~7 s). Die Restzeit folgt deshalb den letzten Schritten, nicht den ersten.
- **Nebenwirkung:** Die Engine legt bei jedem Lauf einen leeren Ordner `~/Documents/Models` an. Cloudfree Studio entfernt ihn danach wieder, wenn er vorher nicht da war und leer ist.
- **Server hart beendet:** Rechnet eine Engine nach einem Absturz des Servers weiter, beendet Cloudfree Studio sie beim nächsten Start.
