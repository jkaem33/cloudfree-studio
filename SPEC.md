# Studio – technische Spezifikation (v1)

Privates, lokales KI-Studio für einen Mac (Apple M5, 32 GB). Text-Chat mit einem lokalen Sprachmodell (MLX) und Bildgenerierung über genau eine Bild-Engine: die **Draw Things Engine** (`drawthings`, das quelloffene Kommandozeilenprogramm `draw-things-cli` mit den konvertierten .ckpt-Dateien, ohne App, immer offline). Die zweite Engine MLX (mflux) und die Engine-Wahl wurden nach der Entscheidung vom 16.12.2026 entfernt (Messung und Begründung: `~/Projekte/studio/medien/vergleich-2026-12-16/ENTSCHEIDUNG.md`). Produktwahrheit steht in `PRODUCT.md`, das visuelle Konzept in `.impeccable/surfaces/` (Direction contract).

## Aufbau

```
website/                 Git-Repo (nur Code)
  server/                Python 3.13, uv-Projekt "studio-server" (FastAPI)
    src/studio_server/
    tests/               pytest, nur mit Fakes (kein echtes Modell, keine echte Bild-Engine)
    static/              Build-Ausgabe des Frontends (gitignored)
  web/                   React 19 + Vite + TypeScript
  start.sh               baut das Frontend bei Bedarf und startet den Server
~/Projekte/studio/
  modelle/Qwen3.6-35B-A3B-4bit/   MLX-Textmodell (vorhanden, 19 GB)
  modelle/drawthings/             Bildmodelle (4 .ckpt, siehe unten) + custom.json   (23,8 GB)
  engine/v26.1128.0/              draw-things-cli (0,6 GB)
  medien/.arbeit/                 Arbeitsordner der Bild-Engine (0700, je Lauf ein Unterordner, wird geleert)
  medien/bilder/                  erzeugte Bilder + je eine .json mit Metadaten
  medien/vorschau/                Vorschaubilder (beim ersten Abruf erzeugt)
  medien/papierkorb/              "gelöschte" Bilder (werden nur verschoben)
  daten/                          chats/*.json, jobs.json, zugangscode.txt, sitzungsschluessel.txt, timing.json
```

Alle Pfade über Umgebungsvariablen überschreibbar: `STUDIO_HOME` (Standard `~/Projekte/studio`), `STUDIO_MODEL_DIR`, `STUDIO_ENGINE_BIN` (Standard `~/Projekte/studio/engine/v26.1128.0/draw-things-cli`), `STUDIO_ENGINE_MODELS` (Standard `~/Projekte/studio/modelle/drawthings`), `STUDIO_HOST` (Standard `0.0.0.0`), `STUDIO_PORT` (Standard `8790`), `STUDIO_STATIC_DIR` (Standard `server/static`).

Dazu `STUDIO_LLM_IDLE_MINUTES` (Standard `15`): Minuten ohne Nutzung, nach denen das Textmodell entladen wird. `0` schaltet das aus. Kommazahlen sind erlaubt (`2,5` oder `2.5`), negative Werte gelten als `0`, Werte über 7 Tage (10080) werden auf 10080 begrenzt, Unlesbares fällt auf `15` zurück.

## Speicherregel (wichtig)

Textmodell (~20 GB) und Bildmodell passen nicht gleichzeitig in 32 GB (gemessene System-Spitze während eines Bildes: ~15,5 GB inkl. ~6–7 GB Grundlast). Es gibt eine einzige FIFO-Sperre „Werkbank“ für schwere Arbeit:

- Bildauftrag: Sperre nehmen → Textmodell entladen (`del model`, `gc.collect()`, `mx.clear_cache()`) → Bild-Engine als eigenen Prozess starten → Prozess endet → Sperre freigeben.
- Chat-Antwort / Prompt-Helfer: Sperre nehmen → Textmodell laden, falls nicht geladen (Zustand `loading`) → generieren → Sperre freigeben (Modell bleibt geladen, bis die Leerlaufregel, der Knopf „Entladen“ oder ein Bildauftrag es entlädt).
- Die Bild-Engine läuft pro Auftrag als eigener Prozess. Mit dem Prozessende gibt das Betriebssystem den ganzen Speicher des Bildmodells frei. Das Textmodell wird erst bei der nächsten Chat-Anfrage wieder geladen (gemessen ~4–6 s).
- Wartet eine Chat-Anfrage auf einen laufenden Bildauftrag, sendet der Stream sofort ein Ereignis `waiting` mit Grund und geschätzter Wartezeit.
- Leerlaufregel: Das Textmodell gilt als benutzt, solange es lädt (`loading`), antwortet (`generating`) oder für Arbeit gehalten wird (Chat-Antwort und Prompt-Helfer vom Start bis zum Ende ihres Laufs, auch während sie auf die Werkbank warten). Ist es `ready` und hält es niemand, läuft eine Uhr über `STUDIO_LLM_IDLE_MINUTES`; jede neue Nutzung bricht sie ab, nach dem Ende der letzten Nutzung beginnt sie neu. Läuft sie ab, prüft der Server in derselben Event-Loop-Runde erneut und nimmt die Werkbank ohne Warten. Ist sie belegt (Bildauftrag, der ohnehin entlädt, oder ein Chat), startet die Uhr neu; sonst wird entladen und die Werkbank danach freigegeben (Halter `text`, Grund „Qwen wird entladen.“). Ein Chat, der genau dann startet, wartet kurz und lädt danach neu. So liegt nie ein Entladen zwischen dem Laden und dem ersten Token einer laufenden Anfrage, und Leerlauf-, Knopf- und Bild-Entladen laufen nie doppelt (gemeinsame Entlade-Sperre). Beim Beenden des Servers wird die Uhr endgültig gestoppt.

## Bild-Engine

Schnittstelle `ImageEngine` (`engine.py`), umgesetzt von `DrawThingsEngine`: `check` (Bereitschaft), `build_command`, `new_progress`/`update` (Fortschritt aus der Ausgabe), `generate` (Lauf mit Abbruch), `output_path` und Ergebnisprüfung. Der Server hält genau ein Engine-Objekt. Ein Prozess pro Auftrag in eigener Prozessgruppe, Prompt-Dateien 0600, Arbeitsordner `medien/.arbeit/lauf-*` (0700, wird geleert), minimale Umgebung, PID-Datei für verwaiste Prozesse, Abbruch mit SIGTERM an die Prozessgruppe und nach 5 s SIGKILL, Zeitlimit 30 min, Ablehnung von grauem Rauschen und einfarbigen Flächen.

### Engine-Zustand (Vertrag zwischen Server und Oberfläche)

- `GET /api/status` und das SSE-Ereignis `status` → `engine` = `{"id": "drawthings", "label": "Draw Things Engine", "version": str|null, "ready": bool, "detail": str|null, "models_missing": [str], "estimates": {"entwurf"|"final": {"seconds": number, "count": int, "source": "gemessen"|"Richtwert"}}}`. `estimates` gilt für 1216×896; `source` ist nur „gemessen“, wenn genau diese Größe schon gelaufen ist. Das bisherige `status.estimates` (ganze Sekunden je Preset) bleibt unverändert.
- `models_missing` nennt jede Modelldatei mit Problem, also auch vorhandene, aber unvollständige Dateien. Die Oberfläche zeigt sie im Fenster „Bild-Engine“ als „Betroffene Modelldatei(en)“.
- Es gibt keine Einstellungen mehr: `GET /api/settings` antwortet 404, `PATCH /api/settings` 405, ein SSE-Ereignis `settings` gibt es nicht. `daten/einstellungen.json` wird weder gelesen noch geschrieben.
- Jeder Auftrag trägt `engine` (id, beim Start endgültig) und in der API `engine_label`; jede Bild-Metadatei trägt `engine`, `engine_label`, `engine_version`. Der Viewer zeigt „Engine: Draw Things Engine“ (ältere Bilder mit „Bild-Engine v…“ gelten als Draw Things). Bilder aus der Zeit mit zweiter Engine behalten ihr gespeichertes `engine_label` (z. B. „MLX (mflux)“) und zeigen es weiter an.
- Wartende Aufträge aus einer älteren `jobs.json` mit anderer Engine (z. B. `mflux`) werden beim Laden auf `drawthings` umgestellt, mit neuer Schätzung. Beendete Aufträge behalten ihre Engine (`engine_label` dann `null`).
- Die Engine wird beim Start und alle 10 s ohne laufenden Auftrag geprüft. Fehlt etwas, bleibt ein Auftrag `wartet` mit Hinweis, bis die Engine bereit ist.

### Draw Things Engine (`drawthings`)

`draw-things-cli` v26.1128.0 (github.com/drawthingsai/draw-things-community, sha256 `6e29cdde…cc2b3`). Pro Auftrag ein Prozess (`asyncio.create_subprocess_exec`, Argumentliste, eigene Prozessgruppe, Arbeitsordner `medien/.arbeit/lauf-*`, minimale Umgebung: nur `HOME`, `USER`, `LOGNAME`, `LANG`, `LC_*`, `TMPDIR`, `__CF_USER_TEXT_ENCODING`, `PATH=/usr/bin:/bin:/usr/sbin:/sbin`):

```
draw-things-cli generate --local --offline --no-download-missing --models-dir <STUDIO_ENGINE_MODELS>
  --model <datei> --prompt-file <0600-Datei> (--negative-prompt "" | --negative-prompt-file <0600-Datei>)
  --config-json <vollständige Voreinstellung> --width W --height H --seed S -o <arbeit>/roh.png
```

- Immer `--local --offline --no-download-missing`: kein Cloud-Rechnen, kein Netz, keine Downloads.
- Prompt und Negativ-Prompt gehen über Dateien mit Rechten 0600, nie über die Kommandozeile. Ohne Negativ-Prompt wird `--negative-prompt ""` gesetzt, damit kein empfohlener Negativ-Prompt greift.
- `--config-json` setzt alles: `steps`, `guidanceScale` 1, `sampler` 16 (DDIM Trailing), `shift`, `resolutionDependentShift`, `seedMode` 2 (Scale Alike), `hiresFix` false, `upscaler` "", keine LoRAs, kein Refiner, `tiledDiffusion`/`tiledDecoding`/`teaCache` aus. Sampler und Seed-Modus sind Zahlen (Enum-Index), ein String scheitert mit „Failed to parse configuration“.
- Modelldateien in `STUDIO_ENGINE_MODELS`: `qwen_image_2.1_turbo_i8x.ckpt`, `qwen_image_2.1_i8x.ckpt`, `qwen_3_vl_8b_instruct_i8x.ckpt`, `qwen_image_2.1_vae_f16.ckpt`. Studio legt dort `custom.json` an, damit die Modelle offline aufgelöst werden. Der Container der Draw-Things-App ist als Modellordner verboten (die Engine liest ihn nicht und liefert graues Rauschen).
- Prüfung beim Start und alle 10 s ohne laufenden Auftrag: Programm ausführbar, alle 4 Dateien vollständig (Größe) und gültig (SQLite-Kopf), `custom.json` vorhanden.
- Ergebnis: Die Engine schreibt Alpha-Werte; Studio prüft die Größe, verwirft graues Rauschen (Engine konnte die Gewichte nicht lesen, Exit 0) und einfarbige Flächen jeder Helligkeit (`is_blank`, z. B. Schwarz aus NaN, ebenfalls Exit 0) mit einem Hinweis und speichert als RGB-PNG. Verworfene Bilder zählen nicht in `timing.json`.

Voreinstellungen (Rezept vom 15.12.2026, pixelgleich mit den Referenzbildern aus der App: PSNR 85/90 dB, max. Abweichung 2; Zeiten gemessen am 16.12.2026, 1216×896, Seed 42, Wanduhr):

| Preset | Modell-Datei | Steps | Shift | auflösungsabh. Shift | gemessen |
|---|---|---|---|---|---|
| `entwurf` | `qwen_image_2.1_turbo_i8x.ckpt` | 8 | 6.5 | false | 41–54 s (Richtwert 45 s; ~5–8 s bis Schritt 1) |
| `final` | `qwen_image_2.1_i8x.ckpt` | 40 | 1.0 | true | 257 s (Richtwert 257 s; Schritte 4,0 → 7,0 s durch Wärme) |

Beide: `guidance_scale` 1.0, Sampler `DDIM Trailing`, Seed-Modus `Scale Alike`. Größen: 1216×896 (Quer), 896×1216 (Hoch), 1024×1024 (Quadrat), 1344×768 (Breit), 768×1344 (Story).

### Fortschritt, Zeiten, Abbruch

Fortschritt ist **echt**: Draw Things meldet „Sampling... k / N“. Daraus entstehen `phase` (`laedt_modell` → `rechnet` → `speichert`), `step` (Schritt k, der gerade läuft), `progress` (fertige Schritte / N, höchstens 0,99 vor dem Ende) und `remaining_seconds` (ab 2 fertigen Schritten aus der echten Schrittdauer plus Dekodieren (~7 s), vorher aus `daten/timing.json`). Gemessene Dauer pro (Engine, Preset, Megapixel) in `daten/timing.json` (Rechte 0600): Studio-Wanduhr vom Prozessstart bis zum Ende (nicht die Selbstauskunft der Engine). Schlüssel `"<engine>:<preset>@<megapixel>"`, z. B. `"drawthings:entwurf@1.09"`; ältere Schlüssel ohne Engine (`"entwurf@1.09"`) gelten als `drawthings`. Schlüssel unbekannter Engines (z. B. `"mflux:…"` aus der Zeit mit zweiter Engine) werden beim Lesen ohne Fehler ignoriert und beim nächsten Schreiben verworfen. Ein Eintrag enthält nur echte Läufe (`seconds` = gleitendes Mittel ab der ersten Messung, `count`, `runs` = letzte 20, `last`); ohne Lauf gilt der Richtwert aus der Messtabelle (45 s / 257 s). `status.engine.estimates` liefert daraus `{entwurf|final: {seconds, count, source: "gemessen"|"Richtwert"}}` bei 1216×896.

Abbrechen geht auch für laufende Aufträge: SIGTERM an die Prozessgruppe, nach 5 s SIGKILL. Die Engine schreibt die PNG erst am Ende, Reste im Arbeitsordner (und die `config.sqlite3`-Reste der Engine im Benutzer-Temp-Ordner) werden gelöscht, die Werkbank wird frei, der nächste Auftrag startet. Ein Lauf über 30 Minuten wird genauso beendet und schlägt fehl.

Verwaiste Engine: Studio schreibt PID und Startzeit des Laufs nach `medien/.arbeit/engine.pid`. Überlebt eine Engine einen harten Serverabbruch, beendet Studio sie beim nächsten Start (gleiche PID und Startzeit), bevor der Arbeitsordner geleert wird. Legt die Draw Things Engine nebenbei einen leeren Ordner `~/Documents/Models` neu an, entfernt Studio ihn nach dem Lauf wieder.

Fehlen Programm oder Modelle der Engine: Auftrag bleibt `wartet` mit deutschem Hinweis („Bild-Engine nicht bereit – …“) und wird erneut versucht. Ein Entwurf läuft auch, wenn nur das Final-Modell fehlt.

## Textmodell

`mlx_lm.load(STUDIO_MODEL_DIR)`; Prompt über `tokenizer.apply_chat_template(messages, add_generation_prompt=True, tokenize=False, enable_thinking=<bool>)`; Streaming über `mlx_lm.stream_generate(..., sampler=make_sampler(temp=0.7, top_p=0.8, top_k=20))`, `max_tokens` 4096. Generierung läuft in einem Thread, Tokens gehen über eine asyncio-Queue an den SSE-Stream. Denkblöcke `<think>…</think>` werden als eigene Ereignisse `thinking` gestreamt und getrennt gespeichert. Abbruch durch den Nutzer (Stop-Knopf) beendet die Generierung nach dem nächsten Token. Kennzahlen pro Antwort: Tokens/s, Dauer.

Prompt-Helfer: Systemprompt (Englisch) macht aus einer kurzen Idee (oft Deutsch) einen detaillierten englischen Bild-Prompt für Qwen Image 2.1: Motiv, Komposition, Licht, Objektiv, Material, Stimmung; Text im Bild wörtlich in Anführungszeichen; nur der Prompt, ohne Vorrede. Denken aus. Antwort gestreamt.

## API (alle Routen unter `/api`, JSON, Fehler als `{"detail": "<deutscher Text>"}`)

- `GET /api/status` → `{"llm": {"model": "Qwen3.6 35B-A3B", "state": "unloaded|loading|ready|generating", "idle_unload_minutes": number, "unload_at": str|null, "last_unload_reason": "leerlauf|manuell|bild"|null}, "engine": {"id": "drawthings", "label": "Draw Things Engine", "version": str|null, "ready": bool, "detail": str|null, "models_missing": [str], "estimates": {"entwurf"|"final": {"seconds", "count", "source"}}}, "queue": {"waiting": n, "running": job|null}, "workbench": "frei|text|bild", "estimates": {"entwurf": s, "final": s}, "images_total": n}` (siehe „Engine-Zustand“ oben)
  - `llm.idle_unload_minutes`: Wert von `STUDIO_LLM_IDLE_MINUTES` (`0` = aus; ganze Zahl, wenn ganz). `llm.unload_at`: geplante Leerlauf-Entladung als ISO-8601-UTC-Zeit (`…Z`) oder `null`, wenn keine ansteht (entladen, in Benutzung oder Regel aus). `llm.last_unload_reason`: warum das Modell in diesem Serverlauf zuletzt entladen wurde (`leerlauf`, `manuell` = Knopf, `bild` = für einen Bildauftrag) oder `null`. Ändert sich `state`, `unload_at` oder `last_unload_reason`, kommt ein Ereignis `status`.
- `POST /api/llm/unload` → entlädt das Textmodell (Knopf „Entladen“ in der Modell-Pille). Gleicher Zugang wie alle POST-Routen (Sitzung im LAN, Origin-Prüfung). `ready` → entladen, 200 mit dem `llm`-Objekt aus `status`; `unloaded` → 200 ohne Wirkung, gleiche Form; `loading`, `generating` oder für Arbeit gehalten → 409 „Qwen ist gerade beschäftigt. Entladen geht, sobald die Antwort fertig ist.“ Bricht die Anfrage ab, wird das Entladen trotzdem fertig.
- `GET /api/presets` → `{"engine": id, "presets": [{id, label, steps, model, model_name, expected_seconds: {quer, hoch, quadrat, breit, story}}], "sizes": [{id, width, height}]}` (Modell, Steps und Zeiten der Engine).
- `GET /api/events` (SSE) → Ereignisse `status`, `job` (Auftrag geändert, inkl. echtem Fortschritt höchstens alle 0,5 s während des Laufs), `image` (neues Bild), `image_deleted` (`{id}`).
- Chats: `GET /api/chats` (id, title, updated_at, Vorschau) · `POST /api/chats` · `GET /api/chats/{id}` · `PATCH /api/chats/{id}` (title) · `DELETE /api/chats/{id}` (verschiebt nach `daten/chats/papierkorb/`).
- `POST /api/chats/{id}/messages` `{"content": str, "thinking": bool}` → SSE: `waiting`, `loading`, `thinking`, `token`, `done` (mit `stats`), `error`. Speichert Nutzer- und Antworttext. Titel automatisch aus der ersten Nachricht (max. 48 Zeichen).
- `POST /api/chats/{id}/stop` → beendet laufende Antwort.
- `POST /api/prompt-helper` `{"idea": str}` → SSE wie oben, Ergebnis im `done`-Ereignis als `prompt`.
- Aufträge: `POST /api/jobs` `{"prompt", "negative_prompt"?, "preset": "entwurf|final", "width", "height", "seed"?, "parent_id"?}` → Auftrag (`seed` zufällig 0…2^32−1, falls leer; andere Größen als die fünf erlaubten: 422). `GET /api/jobs/{id}`. `GET /api/jobs` (wartend, laufend, die letzten 20 fertigen/fehlgeschlagenen). `DELETE /api/jobs/{id}` (wartend oder laufend; laufend: Prozess wird beendet, Antwort erst danach; beendete Aufträge: 409). `POST /api/jobs/{id}/final` → neuer `final`-Auftrag mit gleichem Prompt, Seed und Größe, `parent_id` gesetzt.
- Auftragszustände: `wartet`, `laedt_modell` (Textmodell wird entladen), `druckt` (läuft in der Bild-Engine), `fertig`, `fehler`, `abgebrochen`. Felder: `id`, `sheet` („B-0042“, fortlaufend, nie wiederverwendet), `prompt`, `preset`, `width`, `height`, `seed`, `state`, `created_at`, `started_at`, `finished_at`, `expected_seconds`, `engine`, `engine_label`, `phase` (`wartet|laedt_modell|rechnet|speichert|null`), `progress` (0–1, echt), `step` (int|null), `step_estimate`, `steps`, `remaining_seconds`, `estimated` (true, solange noch kein echter Schritt da ist), `note`, `image_id`, `error`, `parent_id`.
- Galerie: `GET /api/images?cursor=&limit=` (neueste zuerst, mit Metadaten) · `GET /api/images/{id}` · `DELETE /api/images/{id}` (verschiebt nach `medien/papierkorb/`) · Dateien unter `GET /media/{dateiname}`, Vorschaubilder unter `GET /media/vorschau/{dateiname}` (`thumb_url`; beide nur Dateinamen aus `medien/bilder`, kein Pfad-Durchgriff).
- Zugang: `POST /api/login` `{"code"}` · `POST /api/logout` · `GET /api/session` → `{"local": bool, "authenticated": bool}`.

## Zugang im Heimnetz

- Server lauscht auf `0.0.0.0:8790`, damit iPhone/iPad im WLAN zugreifen können. Die Bild-Engine öffnet keinen Port.
- Anfragen von `127.0.0.1`/`::1` **mit** Host-Header `localhost`, `127.0.0.1` oder `[::1]` brauchen keinen Code (Schutz gegen DNS-Rebinding).
- Alle anderen brauchen ein Sitzungs-Cookie `studio_session` (HttpOnly, SameSite=Strict, 30 Tage), das `POST /api/login` gegen den Zugangscode ausgibt. Der Code (8 Zeichen, gut lesbar, ohne 0/O/1/l) wird beim ersten Start erzeugt, in `daten/zugangscode.txt` (Rechte 600) gespeichert und beim Start in der Konsole mit der LAN-Adresse ausgegeben.
- Login-Bremse: nach 5 Fehlversuchen pro IP 60 s Sperre. Vergleich zeitkonstant.
- Zustandsändernde Anfragen prüfen `Origin`, falls vorhanden, gegen den Host.

## Frontend

React 19 + Vite + TypeScript, ohne UI-Framework-Zwang; Icons `lucide-react`. Deutsche Oberfläche. Zwei Modi, Chat und Bild, umgeschaltet wie Chat/Code in der Claude-Desktop-App: Desktop zwei Spalten (Seitenleiste 260 px mit Umschalter „Chat | Bild“ · Hauptbereich des Modus), URLs `/chat`, `/chat/:id`, `/bild`, `/bild/:imageId`, `⌘1`/`⌘2`. Galerie liegt im Bild-Modus (Feed nach Tagen, laufender Auftrag als erste Kachel). iPhone (≤ 820 px): Tab-Leiste unten (Chat · Bild), Seitenleiste als Schublade je Modus, Viewer mit Wischen zum nächsten Bild. Echtzeit über `EventSource` (`/api/events`) und `fetch`-Streams für Chat. Markdown in Antworten (Listen, Code, Fett). Tastatur: Enter sendet, Shift+Enter Zeilenumbruch, `⌘K` neuer Chat, `⌘↵` Generieren. Leere Zustände, Fehlerzustände und Ladezustände für jede Fläche. `prefers-reduced-motion` respektieren. Immer hell, unabhängig vom System: `color-scheme: only light` in `tokens.css` und als Meta-Tag, `theme-color` `#ffffff`, keine `prefers-color-scheme`-Regeln; auch der Bild-Viewer ist hell.

## Tests und Start

- `cd server && uv run pytest` – Fake-Engine (Python-Skript mit echtem Ausgabeformat inkl. ANSI-Codes, Abbruch per SIGTERM, Fehlerfälle) und LLM (Generator-Fake). Die Fake-Engine kann auch graues Rauschen sowie ganz schwarze oder weiße Bilder liefern (werden verworfen, kein Eintrag in `timing.json`). Abgedeckt: Engine-Zustand (`status.engine` mit Version und Zeiten, auch im Ereignis `status`; `/api/settings` 404/405), alte Aufträge mit Engine `mflux` (wartende laufen auf `drawthings`), Umstellung von `timing.json` (alte Schlüssel, unbekannte Engines verworfen, Rechte 0600), Sperre/Speicherregel, Leerlauf-Entladung und Knopf (`tests/test_llm_idle.py`: Uhr, Abbruch durch Nutzung, Wettläufe mit Chat und Bildauftrag, 409, Zugang, Obergrenze, Serverende), Warteschlange, Schätzung, Zugang (lokal, LAN, Rebinding, Bremse), Pfad-Durchgriff `/media`, Chat-Speicherung.
- `./start.sh` – installiert/baut bei Bedarf und startet `uv run studio-server`; gibt lokale und LAN-Adresse plus Zugangscode aus.
