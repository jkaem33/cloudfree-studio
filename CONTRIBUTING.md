# Mitarbeiten

Danke fürs Interesse. Cloudfree Studio ist ein kleines Projekt mit klaren Grundsätzen; bitte lies sie, bevor du größere Änderungen vorschlägst.

## Grundsätze

1. **Lokal und offline.** Zur Laufzeit lädt nichts aus dem Netz: keine Telemetrie, keine CDNs, keine Remote-Fonts, keine Cloud-APIs. Der Server bindet nur an `127.0.0.1`/`::1`.
2. **Der Mac ist die Grenze.** Text- und Bildmodell teilen sich den Arbeitsspeicher; neue Funktionen müssen mit 32 GB auskommen und die „Werkbank“-Regel achten (nie zwei große Modelle gleichzeitig).
3. **Barrierefrei.** WCAG 2.2 AA: Kontrast, Tastatur, Screenreader, Zoom bis 200 %. Regeln in [DESIGN.md](DESIGN.md), Abschnitt „Accessibility“.
4. **Deutsch in der Oberfläche,** klare Sätze, keine Fachbegriffe ohne Erklärung.
5. **Daten gehören dem Menschen.** Nichts löscht still; Löschen heißt Papierkorb mit Rückgängig.

## Entwicklungsumgebung

```bash
./setup.sh                    # einmalig: Abhängigkeiten, Engine, Modelle
scripts/install-hooks.sh      # Prüfungen vor jedem Commit
```

Für Tests und Arbeit am Code brauchst du keine Modelle: Server- und Web-Tests laufen mit Fakes. Es reichen `cd server && uv sync` und `cd web && npm ci`.

Eine Test-Instanz neben dem eigenen Studio:

```bash
STUDIO_HOME=$(mktemp -d) STUDIO_PORT=8850 ./start.sh
```

## Prüfen

```bash
scripts/pre-commit.sh --alles   # ruff, pytest, tsc, ESLint, Vitest
./mac-app/build.sh              # bei Änderungen an mac-app/
```

Dieselben Prüfungen laufen in GitHub Actions für Pull Requests.

## Commits und Pull Requests

- Commit-Nachrichten auf Deutsch, Betreff im Muster `Bereich: was sich ändert`.
- Ein Pull Request pro Thema. Verhalten in [SPEC.md](SPEC.md) nachziehen, Gestaltung in [DESIGN.md](DESIGN.md), Bedienung im [Handbuch](docs/HANDBUCH.md), sichtbare Änderungen im [CHANGELOG](CHANGELOG.md).
- Interne Bezeichner (`studio_server`, `STUDIO_*`, API-Routen, localStorage-Keys) nicht umbenennen – sonst gehen Daten bestehender Installationen verloren.
- Neue Modelle oder Downloads nur mit fester Revision und sha256 in `setup.sh`.
