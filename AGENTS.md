# Anleitung für KI-Agenten

Diese Datei richtet sich an KI-Coding-Agenten (Claude Code, Codex, Cursor u. a.), die Cloudfree Studio für einen Menschen einrichten oder daran arbeiten. Menschen lesen besser [docs/INSTALLATION.md](docs/INSTALLATION.md).

## Einrichten (Aufgabe: „Richte Cloudfree Studio ein“)

Führe die Schritte der Reihe nach aus. Frag den Menschen nur dort, wo es unten steht.

1. **Hardware prüfen, bevor du etwas lädst.**
   ```bash
   uname -m                         # muss arm64 sein
   sw_vers -productVersion          # 14 oder höher
   echo $(( $(sysctl -n hw.memsize) / 1073741824 ))   # GB RAM, 32 empfohlen
   df -g ~                          # ~60 GB frei
   ```
   Bei Intel, macOS < 14 oder < 60 GB frei: abbrechen und dem Menschen den Grund nennen.
   Bei < 32 GB RAM: warnen (Modelle passen nicht) und fragen, ob trotzdem weiter.

2. **Werkzeuge.** Prüfe `xcode-select -p`, `uv --version`, `node --version` (≥ 20).
   Fehlt etwas: dem Menschen die Befehle nennen (`xcode-select --install`, `brew install uv node`) und **ihn installieren lassen** – Installationen mit Admin-Rechten oder Dialogen sind seine Entscheidung.

3. **Speicherort.** Standard ist `~/Projekte/studio`. Frag nur, wenn der Mensch einen anderen Ort erwähnt hat oder der Platz dort nicht reicht; dann `export STUDIO_HOME=…` vor jedem Befehl setzen und ihm sagen, er soll es in `~/.zprofile` eintragen.

4. **Download ankündigen.** Sag dem Menschen vor dem nächsten Schritt: ~55 GB von github.com, huggingface.co und static.libnnc.org, Dauer je nach Leitung 30–90 Minuten. Hol sein OK ein.

5. **Setup ausführen** (lange Laufzeit – im Hintergrund starten, wenn dein Werkzeug das kann):
   ```bash
   ./setup.sh
   ```
   Endet es mit Fehlern, erneut starten (Downloads werden fortgesetzt). Bleibt eine Prüfsumme falsch, **nicht** die Prüfung umgehen, sondern dem Menschen melden.

6. **Prüfen:**
   ```bash
   ./setup.sh --pruefen
   cd server && uv run pytest -q && cd ..
   cd web && npx tsc --noEmit -p . && npx vitest run && cd ..
   ```

7. **Starten** und kurz testen:
   ```bash
   ./start.sh &            # oder: ./mac-app/build.sh --install und die App öffnen
   curl -s http://localhost:8790/api/status | head -c 400
   ```
   `engine.ready` muss `true` sein. Danach den Server wieder stoppen (`kill -INT <pid>`), wenn der Mensch ihn nicht laufen lassen will.

8. **Optional Mac-App:** `./mac-app/build.sh --install` (braucht `swiftc`). Frag vorher, ob sie nach `/Applications` soll.

## Regeln für Agenten

- **Nichts außerhalb des Repos und `STUDIO_HOME` anlegen oder ändern.** Keine Shell-Profile bearbeiten ohne Erlaubnis.
- **Keine Daten löschen.** `STUDIO_HOME/daten` (Chats, Einstellungen) und `STUDIO_HOME/medien` (Bilder) gehören dem Menschen. Statt `rm` in den Papierkorb verschieben.
- **Prüfsummen nie abschalten** und keine Modelle aus anderen Quellen nehmen, als `setup.sh` vorgibt.
- **Offline-Prinzip wahren:** Cloudfree Studio selbst darf nichts aus dem Netz laden. Neue Abhängigkeiten, Telemetrie, Remote-Fonts oder CDNs sind tabu. Der Server bindet nur an `127.0.0.1`/`::1`.
- **Port 8790** gehört dem laufenden Studio des Menschen. Für Tests eigene Instanzen mit `STUDIO_HOME=<temp>` und `STUDIO_PORT=88xx` starten.
- **Modelle nicht laden**, solange der Mensch Studio nutzt (Arbeitsspeicher). `GET /api/status` zeigt `llm.state` und die Warteschlange.

## Am Code arbeiten

- Server: `server/src/studio_server/` (FastAPI). Tests: `cd server && uv run pytest -q`, Lint: `uv run ruff check`.
- Oberfläche: `web/src/` (React + TypeScript). `npx tsc --noEmit -p .`, `npm run lint`, `npx vitest run`, Build: `npm run build` (nach `server/static`).
- Mac-App: `mac-app/Sources/` (Swift 6, AppKit). Bauen: `./mac-app/build.sh`.
- Vor jedem Commit läuft `scripts/pre-commit.sh` (ruff, pytest, tsc, ESLint, Vitest); installieren mit `scripts/install-hooks.sh`.
- Verhalten ist in [SPEC.md](SPEC.md) beschrieben, Gestaltung und Barrierefreiheitsregeln in [DESIGN.md](DESIGN.md). Änderungen dort nachziehen.
- UI-Texte sind deutsch. Interne Bezeichner (`studio_server`, `STUDIO_*`, Pfade, API-Routen, localStorage-Keys) nicht umbenennen.
- Barrierefreiheit ist Pflicht: Text ≥ 4,5:1, Bedienelemente und Fokus ≥ 3:1, alles per Tastatur bedienbar, nichts abgeschnitten (siehe DESIGN.md, Abschnitt „Accessibility“).
