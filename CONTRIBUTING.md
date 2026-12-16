# Contributing

Thanks for your interest. Cloudfree Studio is a small project with clear principles; please read them before proposing larger changes.

## Principles

1. **Local and offline.** Nothing loads from the network at runtime: no telemetry, no CDNs, no remote fonts, no cloud APIs. The server binds only to `127.0.0.1`/`::1`.
2. **The Mac is the limit.** Text and image models share memory; new features must fit into 32 GB and respect the "workbench" rule (never two large models at once).
3. **Accessible.** WCAG 2.2 AA: contrast, keyboard, screen readers, zoom up to 200 %. Rules in [DESIGN.md](DESIGN.md), section "Accessibility".
4. **Plain language** in the interface; no jargon without explanation.
5. **The data belongs to the person.** Nothing is deleted silently; deleting means the trash with undo.

## Development setup

```bash
./setup.sh                    # once: dependencies, engine, models
scripts/install-hooks.sh      # checks before every commit
```

You don't need any models for tests or for working on the code: server and web tests run with fakes. `cd server && uv sync` and `cd web && npm ci` are enough.

A test instance next to your own Studio:

```bash
STUDIO_HOME=$(mktemp -d) STUDIO_PORT=8850 ./start.sh
```

## Checks

```bash
scripts/pre-commit.sh --all     # ruff, pytest, tsc, ESLint, Vitest
./mac-app/build.sh              # when mac-app/ changed
```

The same checks run in GitHub Actions for pull requests.

## Commits and pull requests

- Commit messages in English, subject in the form `Area: what changes`.
- One pull request per topic. Update behavior in [SPEC.md](SPEC.md), design in [DESIGN.md](DESIGN.md), usage in the [manual](docs/MANUAL.md) and visible changes in the [changelog](CHANGELOG.md).
- Do not rename internal identifiers (`studio_server`, `STUDIO_*`, API routes, localStorage keys): existing installations would lose data.
- New models or downloads only with a pinned revision and sha256 in `setup.sh`.
