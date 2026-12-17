# Contributing

Thanks for your interest. Cloudfree Studio is a small project with clear principles; please read them before proposing larger changes.

## Principles

1. **Local and offline.** Nothing loads from the network at runtime: no telemetry, no CDNs, no remote fonts, no cloud APIs. The only exception is a model or engine download the person starts (in `setup.sh` or the app's model manager), and it fetches only files listed in the catalog. The server binds only to `127.0.0.1`/`::1`.
2. **The hardware is the limit.** Text and image models share memory; new features must respect the "workbench" rule (never two large models at once) and the memory of the computer they run on. The reference machine is a Mac with 32 GB.
3. **Accessible.** WCAG 2.2 AA: contrast, keyboard, screen readers, zoom up to 200 %. Rules in [DESIGN.md](DESIGN.md), section "Accessibility".
4. **Plain language, two languages.** The interface is English by default and German as an option. Every visible text exists in both, in plain words without unexplained jargon.
5. **The data belongs to the person.** Nothing is deleted silently; deleting means the Trash with undo. Existing installs keep their folders.

## Development setup

```bash
cd server && uv sync          # Python environment
cd web && npm ci              # interface packages
scripts/install-hooks.sh      # checks before every commit
```

You don't need any models, engines or downloads to work on the code: server and web tests run with fakes (a fake image engine, a fake chat model and a fake `llama-server`). `./setup.sh --models none` does the same as the three commands above plus building the interface. Run `./setup.sh` with models only if you want to try the real thing.

A test instance next to your own Studio:

```bash
STUDIO_HOME=$(mktemp -d) STUDIO_PORT=8850 ./start.sh
```

An empty `STUDIO_HOME` gets the English folder layout; set `STUDIO_LAYOUT=legacy` to test the older German layout.

## Checks

```bash
scripts/pre-commit.sh --all     # ruff, pytest, tsc, ESLint, Vitest
./mac-app/build.sh              # when mac-app/ changed
```

The same checks run in GitHub Actions for pull requests, plus the Mac app build and an integration test of the llama.cpp backend against the real `llama-server` on Linux. That test downloads a pinned llama.cpp build and a small GGUF model, so it runs only in CI (locally it is skipped).

## Texts and translations

- Web: add every new text to `web/src/i18n/en/<namespace>.ts` and `web/src/i18n/de/<namespace>.ts`, and use it with `t('namespace.group.key')`. A missing German key does not compile, and a test checks that placeholders match. See [web/src/i18n/README.md](web/src/i18n/README.md).
- Server: register messages in both languages with `i18n.register({...})` next to the module and use `msg(key, ...)`. Logs stay English and never go through the catalog.
- Mac app: `mac-app/Sources/L10n.swift`.
- Check both languages at 1440, 1024 and 375 px; nothing may be truncated.

## Commits and pull requests

- Commit messages in English, subject in the form `Area: what changes`.
- One pull request per topic. Update behavior in [SPEC.md](SPEC.md), design in [DESIGN.md](DESIGN.md), usage in the [manual](docs/MANUAL.md) and visible changes in the [changelog](CHANGELOG.md).
- Do not rename internal identifiers (`studio_server`, `studio-server`, `STUDIO_*`, API routes, localStorage keys, JSON keys on disk, the legacy folder names): existing installations would lose data. English aliases for routes may be added, never replace the old ones.
- Use `config.Settings` for every data path; never join folder names yourself.
- New models, engines or downloads only as an entry in `server/src/studio_server/catalog.json`, with a pinned revision or release, size, sha256 and license. `setup.sh` and the app pick them up from there.

## License of contributions

By contributing, you agree that your contribution is licensed under the [Apache License 2.0](LICENSE), like the rest of the project (section 5 of the license).
