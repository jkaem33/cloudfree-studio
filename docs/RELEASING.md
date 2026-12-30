# Releasing Cloudfree Studio

A release is published by one thing only: pushing a version tag. `.github/workflows/release.yml` then checks, builds and publishes, and it publishes **only if every check passed on exactly the tagged commit**. Never create or publish a release by hand.

## Steps

1. Pick the version (SemVer) and set it everywhere:
   `server/pyproject.toml` (then `cd server && uv lock`), `web/package.json` (then `cd web && npm install --package-lock-only`), `desktop/src-tauri/Cargo.toml`, `desktop/src-tauri/tauri.conf.json`, `mac-app/Info.plist.in` (`CFBundleShortVersionString`).
2. Move the `[Unreleased]` entries in `CHANGELOG.md` under `## [X.Y.Z] – <date>` and add the link at the bottom. The release check stops if the section or its date is missing; it does not look at the link.
3. Write `docs/release-notes/vX.Y.Z.md`: the text of the GitHub release (highlights, install, known limits). Check that the pictures in `docs/assets/` still show the current interface and logo.
4. Check locally: `python3 scripts/release_check.py vX.Y.Z` (versions, changelog section, notes) and the usual checks (`scripts/pre-commit.sh --all`).
5. Before the tag, rehearse on `main`: Actions › Release › Run workflow, with the coming tag. It runs every check and builds every file, but publishes nothing. Fix everything until it is green; the tag run repeats all of it.
   Then download the artifact `mac-app` of that run and start this app on a Mac with the newest macOS. A local build is not enough: the release is built with an older Xcode, and 3.0.0 ended right after the start only in that build.
6. Commit, then tag and push:
   ```bash
   git tag -a vX.Y.Z -m "Cloudfree Studio X.Y.Z"
   git push origin main vX.Y.Z
   ```

## What the release workflow does

| Job | What it checks or builds |
|---|---|
| `versions` | the tag is `vX.Y.Z` and matches every version above; the changelog section and the release notes exist (`scripts/release_check.py`) |
| `checks` | all of `ci.yml` (server on macOS, Linux and Windows, web, Mac app, real llama.cpp and stable-diffusion.cpp jobs, embeddings, installers) on the tagged commit |
| `desktop` | all of `desktop.yml`: the Windows (`.msi`, `.exe`) and Linux (`.AppImage`, `.deb`) installers and the two archives with the source code. Built without GitHub's caches, so it takes longer than in a pull request |
| `mac-app` | the Mac app zip: builds the interface, stages the portable server, builds with `mac-app/build.sh --release` (no machine path inside, version checked), starts the finished app once in Standard and once in Offline and watches each for 20 seconds (`scripts/app_smoke.py`; the app keeps nothing in that time, `CLOUDFREE_TRIAL`). It runs on macOS 15, so the app needs macOS 15 or later. uv, Node.js and Xcode have exact versions there; raise them on purpose and check the result. |
| `gate` | passes only if every job above **succeeded**; failed, cancelled and skipped jobs all stop the release |
| `publish` | collects the files (it stops if an installer or a source archive is missing), writes `SHA256SUMS.txt`, creates the release as a draft, uploads, downloads everything again and checks it against the checksums, then publishes it. It never overwrites an existing release. Before the draft and again before publishing it stops if the tag no longer names the checked commit or the commit is not on `main` (`.github/scripts/check_tag.sh`). |

## When something fails

- **A real failure:** fix it on `main`, delete the tag (`git push origin :refs/tags/vX.Y.Z` and `git tag -d vX.Y.Z`), and tag the fixed commit again. Nothing was published, so nothing needs to be withdrawn.
- **The runner, not the code** (for example "The job was not acquired by Runner … even after multiple attempts", which happens when GitHub has no free macOS runner): open the run and use **Re-run failed jobs**. The gate and the publish job run again afterwards.
- Do not work around the gate by publishing by hand. A release exists only when everything was green on its own commit.

## Portable build

The Mac zip and the desktop installers contain a portable server. To build one by hand (uv on the `PATH`, on the system it is meant for):

```bash
npm --prefix web run build
uv run --no-project --python 3.13 python scripts/portable.py build/Studio --smoke
STUDIO_PORTABLE_RUNTIME="$PWD/build/Studio" ./mac-app/build.sh --release   # Mac
```

`portable.py` copies CPython, the frozen packages, the interface and the license files into the new folder. On a Mac it writes the macOS version that the native libraries need to `macos.txt`; `build.sh` puts it into `Info.plist`. `--smoke` checks the imports and starts the server on port 8887. License texts that a Python package does not bring along come from `scripts/licenses/` into `notices/python/`; `LIST.txt` there names every package and the ones whose text is still missing. Texts for code inside npm packages (`scripts/licenses/core-js.txt`) go to `notices/node_modules/<package>/`. After an update of `pdfjs-dist`, look at the version of core-js in it; `test_packaging.py` reports a difference.

**License of the packages.** Each package as a whole is passed on under the GPL-3.0, because the server loads GPL libraries ([THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md#libraries-under-the-gpl)). `portable.py` puts `PACKAGE-LICENSE.md` and `GPL-3.0.txt` into every package. The source code goes into the same release:

- `scripts/source_bundle.py OUT` writes `Cloudfree-Studio-<version>-source.tar` (about 450 MB) from this commit, `server/uv.lock` and `scripts/sources.json`.
- `scripts/ci/appimage_sources.py` writes `Cloudfree-Studio-<version>-appimage-source.tar` on the runner that builds the AppImage.

**After an update of PyAV, pillow-heif, sherpa-onnx, espeakng-loader, OpenCV or SciPy** a test and `source_bundle.py` stop, because `sources.json` belongs to the old version. Compare the list with the build scripts of the new version (PyAV: `scripts/ffmpeg-latest.json`, then `scripts/pkg.py` of pyav-ffmpeg at that tag; pillow-heif: `libheif/build_libs.py`; sherpa-onnx: `cmake/*.cmake`; espeakng-loader: `.github/workflows/` of its repository and `cmake/deps.cmake` of eSpeak NG), and only then change the version there. As long as a release can be downloaded, its source files stay too. The source archive of 3.3.1 also stays for later releases: `bwlame` has disappeared from GitHub (25 December 2026), and `source_bundle.py` takes it from there (`copy` in `sources.json`).

## Signing (optional)

The release files are not signed for distribution. `scripts/sign_installer.py` can sign a local copy with your own certificate:

```bash
python3 scripts/sign_installer.py ARTIFACT NEW_DIRECTORY --identity IDENTITY          # checks only
python3 scripts/sign_installer.py ARTIFACT NEW_DIRECTORY --identity IDENTITY --sign
```

- **Mac:** a `.app` from a release build and a Developer ID Application identity in the Keychain. The app gets the microphone right from `mac-app/Resources/Cloudfree.entitlements`; dictation needs it. Notarizing and stapling are separate steps.
- **Windows:** an MSI or EXE, SignTool on the `PATH` and the thumbprint of a certificate. This signs the installer, not the programs inside.
- **Linux:** a DEB or AppImage and the fingerprint of a GPG key. Publish the `.asc` file with it.

Signing can contact a time server. Calculate the checksums again afterwards. The release workflow does not use local copies.
