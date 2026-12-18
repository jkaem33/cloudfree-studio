# Contributing

Thanks for your interest. Cloudfree Studio is a small project with clear principles; please read them before proposing larger changes.

Everyone taking part agrees to the [code of conduct](CODE_OF_CONDUCT.md). Questions and help: [SUPPORT.md](SUPPORT.md). Security problems: [SECURITY.md](SECURITY.md), never as a public issue.

## Principles

1. **Local and offline.** Nothing loads from the network at runtime: no telemetry, no CDNs, no remote fonts, no cloud APIs. The only exception is a model or engine download the person starts (in `setup.sh` or the app's model manager), and it fetches only files listed in the catalog. The server binds only to `127.0.0.1`/`::1`.
2. **The hardware is the limit.** Text and image models share memory; new features must respect the "workbench" rule (never two large models at once) and the memory of the computer they run on. The reference machine is a Mac with 32 GB.
3. **Every system, the Mac unchanged.** Studio runs on macOS (Apple silicon), Windows and Linux. A change for one system must not change what another one does; the Mac path in particular stays exactly as it is unless the change is meant for the Mac.
4. **Accessible.** WCAG 2.2 AA: contrast, keyboard, screen readers, zoom up to 200 %. Rules in [DESIGN.md](DESIGN.md), section "Accessibility".
5. **Plain language, two languages.** The interface is English by default and German as an option. Every visible text exists in both, in plain words without unexplained jargon.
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

An empty `STUDIO_HOME` gets the English folder layout; set `STUDIO_LAYOUT=legacy` to test the older German layout.

## Checks

```bash
scripts/pre-commit.sh --all     # ruff, pytest, tsc, ESLint, Vitest
./mac-app/build.sh              # when mac-app/ changed
```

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
| Desktop app | `desktop/` (Tauri 2) |

Rules:

- Add `if platform_support.IS_WINDOWS:` / `IS_LINUX` branches; do not rewrite the macOS branch. If code moves, the macOS part moves unchanged.
- Never import `mlx`, `mlx_lm` and friends at module level outside the MLX worker modules: the server must import and start on Windows and Linux. `platform_support.mlx_supported()` says whether MLX can run.
- Subprocesses: argument lists only (no `shell=True`), `platform_support.popen_group_kwargs()` for long-running children, `no_window_kwargs()` for short probes, `terminate_tree()` to stop them. Never `os.killpg`, `signal.SIGKILL` or `SIGINT` outside a POSIX branch.
- Files: `pathlib`, `encoding="utf-8"` on every open, short generated names (Windows paths stop at 260 characters), paths only through `config.Settings`.
- New engines or models only as catalog entries with pinned URL, size, sha256, license and `platforms`.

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
- One pull request per topic. Update behavior in [SPEC.md](SPEC.md), design in [DESIGN.md](DESIGN.md), usage in the [manual](docs/MANUAL.md) and visible changes in the [changelog](CHANGELOG.md).
- Do not rename internal identifiers (`studio_server`, `studio-server`, `STUDIO_*`, API routes, localStorage keys, JSON keys on disk, the legacy folder names): existing installations would lose data. English aliases for routes may be added, never replace the old ones.
- Use `config.Settings` for every data path; never join folder names yourself.
- New models, engines or downloads only as an entry in `server/src/studio_server/catalog.json`, with a pinned revision or release, size, sha256 and license. `setup.sh`, `setup.ps1` and the app pick them up from there.
- `setup.ps1` and `start.ps1` stay ASCII-only and must run on Windows PowerShell 5.1.
- Dependencies: no new runtime dependency without a good reason (each one is code that runs on people's computers). Lockfiles (`server/uv.lock`, `web/package-lock.json`, `web/tools/eslint/package-lock.json`, `desktop/src-tauri/Cargo.lock`) are committed. Dependabot proposes updates once a week; CI's npm audit gate fails on moderate or higher advisories unless they are accepted with a reason and an expiry date (see [docs/CI.md](docs/CI.md#npm-audit-gate)).
- GitHub Actions: pin every `uses:` to a full commit SHA with the version as a comment (`uses: actions/checkout@<sha> # v4.4.0`). What each workflow does and costs: [docs/CI.md](docs/CI.md).
- Reports from real Windows and Linux PCs (which graphics card, which build setup picked, what worked) are very welcome as issues: no real PC has run the 2.0 path yet.

## License of contributions

By contributing, you agree that your contribution is licensed under the [Apache License 2.0](LICENSE), like the rest of the project (section 5 of the license).
