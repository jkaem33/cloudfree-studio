# Continuous integration

What runs in GitHub Actions, when, and how to re-run it. The workflows live in `.github/workflows/`; release steps are described in [RELEASING.md](RELEASING.md).

## Principles

- **Nothing heavy on a developer machine.** Everything that needs a real `llama-server`, `sd-cli`, a model or Rust runs only here, from pinned downloads checked by sha256.
- **Pinned actions.** Every `uses:` names a full commit SHA with the version as a comment (`actions/checkout@3d3c42e… # v7.0.1`). A moved tag can therefore never change what runs. Dependabot (`.github/dependabot.yml`) proposes updates for actions, npm, uv and Cargo once a week. Exception: `dtolnay/rust-toolchain` has no releases, so it is pinned to a commit on `master` (comment `# master (YYYY-MM-DD)`), ignored by Dependabot and updated by hand (`git ls-remote https://github.com/dtolnay/rust-toolchain refs/heads/master`); the Rust version itself is set explicitly by `RUST_TOOLCHAIN` in `desktop.yml`.
- **Least privilege.** All workflows default to `contents: read`; only the release's `publish` job gets `contents: write`.
- **No secrets.** No workflow needs a secret except the automatic `GITHUB_TOKEN` for publishing a release.

## When the jobs run

The repository is public, so GitHub's standard runners are free. To save time, CI does not run on every push: only for pull requests, version tags and by hand. In a pull request, the larger Linux and Windows jobs run only if it touches the parts they test (job "Changed paths"). Tags and manual runs always run everything. Skipped jobs count as passed.

## ci.yml – "CI"

Triggers: `pull_request`, `workflow_dispatch` (Actions › CI › Run workflow) and `workflow_call` from the release. Concurrency cancels an older run of the same branch, never a release run.

| Job | Runner | When | What it does |
|---|---|---|---|
| Changed paths (`changes`) | Linux | always | `git diff` against the pull request base; sets `server` (server/, setup.sh, setup.ps1, ci.yml or devices.yml changed) and `scripts` (server/, web/, setup/start/install scripts, `scripts/ci/`, ci.yml). Outside pull requests both are true. |
| Server (ruff, pytest) (`server`) | macOS | always | The Mac as users have it: `uv sync --frozen`, ruff, the whole pytest suite with fakes (MLX installed, no model loaded). Required check. |
| Server (Linux) (`server-linux`) | Linux | `server` | The same tests without MLX (fails if MLX got installed), then a real server start that must report Linux in `/api/status` and stop through `/api/app/shutdown` (`tests/ci_smoke.py`). |
| Server (Windows) (`server-windows`) | Windows | `server` | ruff, the Windows-specific tests, the real start/shutdown smoke test, then the full suite. |
| Web (`web`) | Linux | always | `npm ci` for `web` and `web/tools/eslint`; the **npm audit gate** (also for `web/tools/browser`) and the **advisory gate** for `server/uv.lock` and `desktop/src-tauri/Cargo.lock`; `tsc`, ESLint, Vitest, `npm run build`. |
| Browser (`browsers`) | Linux | always | The built interface on the real server with made-up chats and pictures, in Chromium, Firefox and WebKit (`scripts/ci/browser_check.py`, `web/tools/browser/check.mjs`): errors, axe, sideways scrolling, gallery rows, focus after the viewer, the growing chat list; light, dark and phone. Pictures of failures are attached to the run. |
| Mac app (`mac-app`) | macOS | always | `./mac-app/build.sh` (swiftc). |
| llama.cpp build (macOS) (`llama-cpp-macos`) | macOS | always | Installs the catalog's macOS llama.cpp build the way the app does (download, sha256, unpack) and starts `llama-server --version`. No model. |
| llama.cpp integration (Linux) (`llama-cpp`) | Linux | always | Real `llama-server` plus a tiny pinned GGUF (Qwen3-0.6B Q2_K): load, stream, stop, unload through the chat backend; the catalog's Linux CPU build installed through `model_setup`. |
| llama.cpp integration (Windows) (`llama-cpp-windows`) | Windows | `server` | The same against the catalog's Windows CPU build (`llama-server.exe`). |
| Knowledge embeddings (Linux) (`embeddings-linux`) | Linux | `server` | llama.cpp CPU build and Qwen3-Embedding-0.6B GGUF from the catalog; vectors, ranking, index and search end to end. |
| stable-diffusion.cpp (Linux) (`sdcpp-linux`) | Linux | `server` | Catalog CPU build plus Real-ESRGAN; one real 256×256 render with a tiny CI-only model (SDXS-512). |
| stable-diffusion.cpp (Windows) (`sdcpp-windows`) | Windows | `server` | CPU build renders, Vulkan build must start (`--help`) on a runner without a GPU. |
| Devices (`devices`, in `devices.yml`) | Mac with an Intel processor (macOS 15 and 26), Windows and Linux on arm64 | `server` | The setup script, the real start/shutdown smoke test, a chat with the catalog's llama.cpp and the tiny GGUF, a picture and its enlargement with the catalog's stable-diffusion.cpp (not on macOS 15, which has no build), and the tests that depend on the computer. Can also be started alone (Actions › Devices). |
| install.sh (Linux) (`install-linux`) | Linux | `scripts` | First the `setup.sh --update` smoke test (`scripts/ci/setup_update_smoke.sh`: a temporary repository with two release tags, uv and npm replaced by stubs, no network; checks the marker lines and exit codes, that an update which stopped halfway is finished or undone by the next start, and that `install.sh` takes a release tag and not a branch of the same name). Then the one-line install from this checkout into a fresh `STUDIO_HOME` and a real server start. |
| setup.ps1 / start.ps1 (`powershell-scripts`) | Windows | `scripts` | Parses the PowerShell scripts with Windows PowerShell 5.1 and PowerShell 7 (ASCII only), runs `install.ps1`, `setup.ps1 -Models none/-List/-Verify`, then `start.ps1` and stops it through `/api/app/shutdown`. Then `scripts/ci/setup_update_windows.ps1`: `setup.ps1 -Update` while Studio runs, the finish at the next start, and the way back from a release that cannot be installed. |

### npm audit gate

`.github/scripts/npm_audit.py` runs `npm audit --json` in `web`, `web/tools/eslint` and `web/tools/browser` (this step contacts the npm registry). It fails when an advisory of severity **moderate or higher** affects an installed package, unless the package and its installed version are listed in `ACCEPTED` at the top of the script with a reason and an expiry date. An accepted entry that has expired fails the gate too, so acceptances cannot be forgotten. Low advisories are shown as notes. Packages that are only affected through a dependency are listed but judged through the package that carries the advisory.

To fix a failure: update the dependency (`npm update <pkg>` or `npm audit fix` in that folder, then commit the lockfile). If the advisory does not apply to Studio (for example a dev-server problem in a build tool), add an entry like `{"package": "esbuild", "range": "<0.25.0", "reason": "dev server only, never shipped", "expires": "2027-03-31"}` and keep the expiry within 90 days. The gate's own tests: `python3 -m unittest discover -s .github/scripts -p 'test_*.py'`.

### Advisory gate for Python and Rust

`.github/scripts/lock_audit.py` asks the OSV database (`api.osv.dev`) about every package in `server/uv.lock` and `desktop/src-tauri/Cargo.lock` and judges the answer by the same rules. Its `ACCEPTED` list names single advisories by their id, with a reason and an expiry date, so a new advisory for the same package still fails. An advisory without a rating counts as moderate. Notices that a crate is unmaintained are only shown. If OSV does not answer, the gate fails; re-run the job.

## engine-linux-arm64.yml – "Image engine for Linux on arm64"

stable-diffusion.cpp has no official build for Linux on arm64. This workflow compiles the commit of the catalog's release, starts it on Debian 13 and renders and enlarges a picture with it through Studio's engine code. It runs for pull requests that change it, and by hand. With the id of a finished green run as input, it publishes the file of that run as a pre-release `engine-sd.cpp-<build>`, but only if the catalog names it with the same size and sha256. A pre-release is never "the latest release", so updates and `install.sh` do not see it.

## desktop.yml – "Desktop app"

Triggers: pull requests that change `desktop/**`, this workflow, `start.ps1`, `start.sh`, `scripts/portable.py`, the scripts and lists for the source code, the files of the security modes in `scripts/` and `server/src/studio_server/`, `server/pyproject.toml` or `server/uv.lock`; `workflow_dispatch`; `workflow_call` from the release.

| Job | Runner | What it does |
|---|---|---|
| Desktop (static checks) (`check`) | Linux | Versions of `tauri.conf.json` and `Cargo.toml` match, icons exist, the updater stays off, no remote URL in the bundled UI, every crate pinned exactly (`=x.y.z`), the files of the `.deb` exist, shell syntax. |
| Desktop (windows-x64 / linux-x64) (`build`) | Windows, Linux | Pinned Rust toolchain and Tauri CLI, `cargo tauri build --locked` (`.msi` and `.exe`; `.AppImage` and `.deb`), `cargo test`, on Linux a smoke test of the built app under Xvfb against a fake Studio (`desktop/tests/smoke_linux.sh`), also as the window of Offline and Enterprise (`smoke_modes.sh`). Before that, the locks of the security modes are proven on the real kernel with the Python of the package: `scripts/ci/modes_linux_check.py` (refused without the AppArmor profile, then the lock, the transfer worker and an encrypted workspace) and `scripts/ci/modes_windows_check.py`. The `.msi` and the `.deb` are installed, and `scripts/ci/desktop_start_check.py` opens the installed app with its own server: Studio's page has to appear and stay, and after its window is closed nothing may be left running. The `.deb` is removed again. Uploads the installers as artifacts `installers-*`. A release run uses none of GitHub's caches. |
| Desktop (source code of the packages) (`sources`) | Linux | Collects Studio and the source code of the GPL and LGPL libraries (`scripts/source_bundle.py`), every file checked by SHA-256. The Linux build does the same for the system libraries in the AppImage (`scripts/ci/appimage_sources.py`). |
| Desktop (.deb on Ubuntu 24.04) (`ubuntu-24`) | Linux | Offline and Enterprise are refused without the AppArmor profile, work with the installed package, and the profile is gone after the removal. |

On Windows only the window of Standard is opened: the WebView2 settings of Offline and Enterprise and the dialogs there need a person.

The build first stages the portable server (`scripts/portable.py --smoke`), so the installers contain Python and the interface.

**Gap:** a pull request that changes only `server/src/` or `web/` does not start this workflow, although both are part of the installers. Start it by hand in that case.

## release.yml – "Release"

Trigger: pushing a tag `v*`. It is the only way to publish a release. **Run workflow** with the coming tag is a rehearsal: everything except `publish`; see [RELEASING.md](RELEASING.md) for the steps. Jobs: `versions` (tag matches every version, changelog and notes exist), `checks` (all of `ci.yml` on the tagged commit), `desktop` (all of `desktop.yml`), `mac-app` (release zip, started once in Standard and once in Offline), `gate` (every job succeeded; failed, cancelled or skipped stops the release), `publish` (collects the files, writes `SHA256SUMS.txt`, creates a draft, uploads, verifies the uploaded files against the checksums, publishes; stops if the tag was moved or its commit is not on `main`).

## Re-running

- **One failed job, cause is the runner** (no free macOS runner, network timeout during a download): open the run in the Actions tab and choose **Re-run jobs › Re-run failed jobs**. In a release run this also re-runs `gate` and `publish`.
- **Everything again on the same commit:** **Re-run jobs › Re-run all jobs**, or Actions › CI (or Desktop app) › **Run workflow** on the branch.
- **From the command line:** `gh run list --workflow ci.yml`, then `gh run rerun <run-id> --failed` or `gh run rerun <run-id>`; start a fresh run with `gh workflow run ci.yml --ref <branch>`.
- **A real failure in a release:** fix it on `main`, delete and re-create the tag (see [RELEASING.md](RELEASING.md#when-something-fails)). Never publish by hand.
- **Logs:** each job's log is in the run; the server jobs print the fake `llama-server` logs on failure, the desktop job prints the smoke test's app log.

## Running the same checks locally

```bash
scripts/pre-commit.sh --all                                   # ruff, pytest, tsc, ESLint, Vitest
python3 -m unittest discover -s .github/scripts -p 'test_*.py' # tests of the gates and of the tag check
python3 .github/scripts/npm_audit.py --dir web                 # the gate itself (contacts the npm registry)
python3 .github/scripts/lock_audit.py server/uv.lock           # Python and Rust (contacts api.osv.dev)
bash scripts/ci/setup_update_smoke.sh                          # setup.sh --update, offline
./mac-app/build.sh                                             # Mac app
```

The browser check runs locally only with browsers that are already there: `STUDIO_BROWSER_TOOLS` names a `node_modules` folder with Playwright and axe-core, `--browsers chrome` uses the installed Chrome. The real-engine jobs and the desktop build are not meant to run locally.
