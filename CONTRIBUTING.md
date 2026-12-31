# Contributing

Thanks for your interest. Cloudfree Studio is a small project with clear principles; please read them before proposing larger changes.

Everyone taking part agrees to the [code of conduct](CODE_OF_CONDUCT.md). Questions and help: [SUPPORT.md](SUPPORT.md). Security problems: [SECURITY.md](SECURITY.md), never as a public issue.

## Principles

1. **Local.** No telemetry, no CDNs, no remote fonts, no cloud APIs. Studio uses the network only after a click of the person: the model search on Hugging Face, model and engine downloads, the update check and an update. The full list is in [SECURITY.md](SECURITY.md#network); a new entry needs a good reason. In the Offline and Enterprise modes the server and the models have no network at all. The server binds only to `127.0.0.1`/`::1`.
2. **The hardware is the limit.** Text and image models share memory; new features must respect the "workbench" rule (never two large models at once) and the memory of the computer they run on. The reference machine is a Mac with 32 GB.
3. **Every system, the Mac unchanged.** Studio runs on macOS (Apple silicon), Windows and Linux. A change for one system must not change what another one does; the Mac path in particular stays exactly as it is unless the change is meant for the Mac.
4. **Accessible.** WCAG 2.2 AA: contrast, keyboard, screen readers, zoom up to 200 %. Rules in [DESIGN.md](DESIGN.md), section "Accessibility".
5. **Plain language, two languages.** The interface is in English and German; a new Studio starts in the language of the computer or the browser. Every visible text exists in both, in plain words without unexplained jargon.
6. **The data belongs to the person.** Nothing is deleted silently; deleting means the Trash with undo. Existing installs keep their folders.

## Development setup

```bash
cd server && uv sync          # Python environment
cd web && npm ci              # interface packages
scripts/install-hooks.sh      # checks before every commit
```

You don't need any models, engines or downloads to work on the code: server and web tests run with fakes (a fake image engine, a fake chat model, a fake `llama-server` and a fake `sd-cli`). `./setup.sh --models none` (Windows: `.\setup.ps1 -Models none`) does the same as the commands above plus building the interface. Run setup with models only if you want to try the real thing.

On Windows, use the same commands in PowerShell; the git hook is a bash script, so install and run it from Git Bash (`bash scripts/install-hooks.sh`) or run the checks by hand.

A test instance next to your own Studio:

```bash
STUDIO_HOME=$(mktemp -d) STUDIO_PORT=8850 ./start.sh
```

```powershell
$env:STUDIO_HOME = "$env:TEMP\studio-test"; $env:STUDIO_PORT = '8850'; .\start.ps1
```

Use a port from 8800 to 8879. The ports 8790 (Studio), 8884 (Enterprise) and 8886 (Offline) belong to the person's own Studio, 8887 to the smoke test of the portable build. An empty `STUDIO_HOME` gets the English folder layout; set `STUDIO_LAYOUT=legacy` to test the older German layout.

## Checks

```bash
scripts/pre-commit.sh --all     # ruff, pytest, tsc, ESLint, Vitest
./mac-app/build.sh              # when mac-app/ changed
```

A change to a Python file in `scripts/` runs the server tests too, because `test_modes.py` and `test_packaging.py` cover the security and packaging scripts. The hook does not build the Mac app or the desktop app: after a change in `mac-app/`, run `./mac-app/build.sh` yourself.

The same checks run in GitHub Actions for pull requests, plus the Mac app build and integration tests against the real engines: llama.cpp (`llama-server` for chat and for knowledge embeddings) and stable-diffusion.cpp (`sd-cli`), on Linux and Windows runners. Those tests download pinned official builds and small models, all checked by sha256, so they run only in CI (locally they are skipped). The desktop app for Windows and Linux is built and unit-tested only in GitHub Actions (`.github/workflows/desktop.yml`); nobody needs Rust on their own computer.

## Platform code

Studio runs on macOS (Apple silicon), Windows and Linux. Where the code lives:

| What | Where |
|---|---|
| Everything that differs per system: process groups and stopping child processes, hidden windows, keep-awake, power and memory readings, Trash and Recycle Bin, the single-instance lock, listen sockets, the default `STUDIO_HOME`, the desktop app's shutdown token | `server/src/studio_server/platform_support.py` |
| Hardware detection and the llama.cpp build per graphics card | `hardware.py` (`llama_build`) |
| The stable-diffusion.cpp build per graphics card, model fit, recommendations | `catalog.py` (`sdcpp_build`, `entry_fit`, `recommend`) |
| Image engines | `engine.py` (base class `ImageEngine` and `DrawThingsEngine` for the Mac), `image_sdcpp.py` (`SdCppEngine`, Windows and Linux), chosen in `image_engines.py` |
| Chat backends | `llm.py` (MLX), `llm_llamacpp.py` (llama.cpp), chosen in `llm_backends.py` |
| Knowledge embeddings | `knowledge.py` (`create_embed_backend`), `embedding_llamacpp.py` |
| What runs on this computer (`/api/status` → `features`) | `app.py` |
| Setup and start | `setup.sh`, `start.sh` (macOS, Linux), `setup.ps1`, `start.ps1` (Windows), sharing `studio_server.model_setup` |
| Model search on Hugging Face | `hub.py` |
| Video, guided pictures, editing sessions (Mac) | `creative.py`, `guided.py`, `native_media.py`, `flux_session.py`, `film.py` |
| Speech, transcription, singing, songs | `audio_tools.py`, `audio_worker.py`, `singer.py`, `song_worker.py` |
| Security modes | `enterprise.py` and `guard_*.py` in the server; `scripts/studio_modes.py`, `scripts/model_worker.py` and one backend per system (`enterprise_launcher.py`, `modes_linux.py`, `modes_windows.py`) around the packaged apps |
| Portable server for the Mac app and the installers | `scripts/portable.py` |
| Desktop app | `desktop/` (Tauri 2) |

Rules:

- Add `if platform_support.IS_WINDOWS:` / `IS_LINUX` branches; do not rewrite the macOS branch. If code moves, the macOS part moves unchanged.
- Never import `mlx`, `mlx_lm` and friends at module level outside the MLX worker modules: the server must import and start on Windows and Linux. `platform_support.mlx_supported()` says whether MLX can run.
- Subprocesses: argument lists only (no `shell=True`), `platform_support.popen_group_kwargs()` for long-running children, `no_window_kwargs()` for short probes, `terminate_tree()` to stop them. Never `os.killpg`, `signal.SIGKILL` or `SIGINT` outside a POSIX branch.
- Files: `pathlib`, `encoding="utf-8"` on every open, short generated names (Windows paths stop at 260 characters), paths only through `config.Settings`.
- New engines only as catalog entries with pinned URL, size, sha256, license and `platforms`; for models see [below](#commits-and-pull-requests).

**Testing without the other system.** You can test Windows and Linux behaviour on a Mac (and the other way round) without that system:

- `platform_support.simulate_os("windows")` (or `"linux"`) switches the OS flags inside a test; the Windows API calls go through one seam (`platform_support._winapi`) that tests replace with a fake (see `FakeWinApi` in `tests/test_platform_support.py`).
- Parsers take recorded input instead of calling the system (`parse_meminfo`, `parse_netstat` and `parse_windows_gpus` take text, `parse_power_supply` a folder shaped like `/sys/class/power_supply`), so their tests feed recorded output.
- Engines are fake programs written in Python: `tests/fake_llama_server.py` (chat and embeddings) and `tests/fake_sd.py` (an `sd-cli` that prints the real progress format and writes a valid PNG). On Windows the tests install them with a `.cmd` wrapper.
- `tests/test_platform_server.py` starts the whole server in a subprocess with a simulated Linux and Windows and checks `/api/status`.
- Tests that need a real system use `@pytest.mark.skipif(sys.platform == "win32", ...)` (POSIX only) or `skipif(sys.platform != "win32")` (Windows only); tests against real engines skip unless CI sets their environment variables.

Nothing in this list needs a download. Do not install llama.cpp, stable-diffusion.cpp, Rust or models on your computer just to run the tests.

## Texts and translations

- Web: add every new text to `web/src/i18n/en/<namespace>.ts` and `web/src/i18n/de/<namespace>.ts`, and use it with `t('namespace.group.key')`. A missing German key does not compile, and a test checks that placeholders match. See [web/src/i18n/README.md](web/src/i18n/README.md).
- Server: register messages in both languages with `i18n.register({...})` next to the module and use `msg(key, ...)`. Logs stay English and never go through the catalog.
- Mac app: `mac-app/Sources/L10n.swift`.
- Check both languages at 1440, 1024 and 375 px; nothing may be truncated.

## Commits and pull requests

- Commit messages in English, subject in the form `Area: what changes`.
- One pull request per topic. When behavior changes, replace the old statement in the documents instead of adding a new one below it. Update behavior in [SPEC.md](SPEC.md), design in [DESIGN.md](DESIGN.md), usage in the [manual](docs/MANUAL.md) and visible changes in the [changelog](CHANGELOG.md).
- Do not rename internal identifiers (`studio_server`, `studio-server`, `STUDIO_*`, API routes, localStorage keys, JSON keys on disk, the legacy folder names): existing installations would lose data. English aliases for routes may be added, never replace the old ones.
- Use `config.Settings` for every data path; never join folder names yourself.
- Models, engines and other downloads that Studio offers come only from `server/src/studio_server/catalog.json`, with a pinned revision or release, size, sha256 and license. `setup.sh`, `setup.ps1` and the app pick them up from there. Add a row to [docs/LICENSES.md](docs/LICENSES.md); a test compares the two. The one other source is the model search: a person can add a model from Hugging Face, which `hub.py` pins to a revision, checks against its SHA-256 and stores in `data/hub-models.json`. Engines never come from there.
- `setup.ps1` and `start.ps1` stay ASCII-only and must run on Windows PowerShell 5.1.
- Dependencies: no new runtime dependency without a good reason (each one is code that runs on people's computers). Check its license, and that of the libraries inside its wheel; a GPL or LGPL part needs a decision before it is added, a line in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) and its source code in `scripts/sources.json` ([docs/RELEASING.md](docs/RELEASING.md#portable-build)). Lockfiles (`server/uv.lock`, `web/package-lock.json`, `web/tools/eslint/package-lock.json`, `web/tools/browser/package-lock.json`, `desktop/src-tauri/Cargo.lock`) are committed. Dependabot proposes updates once a week; CI's gates for npm, Python and Rust fail on moderate or higher advisories unless they are accepted with a reason and an expiry date (see [docs/CI.md](docs/CI.md#npm-audit-gate)).
- GitHub Actions: pin every `uses:` to a full commit SHA with the version as a comment (`uses: actions/checkout@<sha> # v7.0.1`). What each workflow does: [docs/CI.md](docs/CI.md).
- Reports from real Windows and Linux PCs (which graphics card, which build setup picked, what worked) are very welcome as issues: no real PC with a graphics card has run Studio yet.

## License of contributions

By contributing, you agree that your contribution is licensed under the [Apache License 2.0](LICENSE), like the rest of the project (section 5 of the license).
