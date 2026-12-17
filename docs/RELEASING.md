# Releasing Cloudfree Studio

A release is published by one thing only: pushing a version tag. `.github/workflows/release.yml` then checks, builds and publishes, and it publishes **only if every check passed on exactly the tagged commit**. Never create or publish a release by hand.

## Steps

1. Pick the version (SemVer) and set it everywhere:
   `server/pyproject.toml` (then `cd server && uv lock`), `web/package.json` (then `cd web && npm install --package-lock-only`), `desktop/src-tauri/Cargo.toml`, `desktop/src-tauri/tauri.conf.json`, `mac-app/Info.plist.in` (`CFBundleShortVersionString`).
2. Move the `[Unreleased]` entries in `CHANGELOG.md` under `## [X.Y.Z] – <date>` and add the link at the bottom.
3. Write `docs/release-notes/vX.Y.Z.md`: the text of the GitHub release (highlights, install, known limits).
4. Check locally: `python3 scripts/release_check.py vX.Y.Z` (versions, changelog section, notes) and the usual checks (`scripts/pre-commit.sh --all`).
5. Before the tag, run CI on `main` by hand (Actions › CI › Run workflow, and Actions › Desktop app › Run workflow) and fix everything until it is green. The tag run repeats all of it.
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
| `desktop` | all of `desktop.yml`: the Windows (`.msi`, `.exe`) and Linux (`.AppImage`, `.deb`) installers |
| `mac-app` | the Mac app zip, built with `mac-app/build.sh --release` (no machine path inside, version checked) |
| `gate` | passes only if every job above **succeeded**; failed, cancelled and skipped jobs all stop the release |
| `publish` | collects the files, writes `SHA256SUMS.txt`, creates the release as a draft, uploads, downloads everything again and checks it against the checksums, then publishes it. It never overwrites an existing release. |

## When something fails

- **A real failure:** fix it on `main`, delete the tag (`git push origin :refs/tags/vX.Y.Z` and `git tag -d vX.Y.Z`), and tag the fixed commit again. Nothing was published, so nothing needs to be withdrawn.
- **The runner, not the code** (for example "The job was not acquired by Runner … even after multiple attempts", which happens when GitHub has no free macOS runner): open the run and use **Re-run failed jobs**. The gate and the publish job run again afterwards.
- Do not work around the gate by publishing by hand. A release exists only when everything was green on its own commit.
