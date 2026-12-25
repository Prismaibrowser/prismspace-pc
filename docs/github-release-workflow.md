# GitHub Actions Desktop Release Workflow

Desktop installers and signed updates are built and published in [build-desktop.yml](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/.github/workflows/build-desktop.yml).

## Main-Branch Source Verification

Every job (`windows`, `deb`, `rpm`, and `release`) fetches `origin/main` and runs `git merge-base --is-ancestor "$GITHUB_SHA" origin/main`. Feature branches or tags not reachable from `main` cannot publish production installers or GitHub Releases.

## Release Pipeline Steps

1. Update version consistently in [package.json](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/package.json), [tauri.conf.json](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/src-tauri/tauri.conf.json), and [Cargo.toml](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/src-tauri/Cargo.toml).
2. Trigger release build by pushing a `vX.Y.Z` tag pointing to a `main` commit (matching `tauri.conf.json` version), or running **Workflow Dispatch** on `main` with `publish_release: true`.
3. Parallel platform jobs run:
   - `windows` (`windows-latest`): Packages Python sidecar + Obscura, smoke-tests CDP, builds Next.js static export, builds signed NSIS (`PrismSpace-Setup.exe` + `.sig`), and computes `PrismSpace-Setup.exe.sha256`.
   - `deb` (`ubuntu-latest`): Builds signed Debian package (`prismspace.deb` + `.sig`).
   - `rpm` (`fedora:45` container): Builds signed Fedora RPM package (`prismspace.rpm` + `.sig`).
4. Aggregation job `release` (`needs: [windows, deb, rpm]`):
   - Downloads all signed platform artifacts.
   - Runs [generate-latest-json.mjs](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/scripts/generate-latest-json.mjs) to generate and validate `latest.json` (`windows-x86_64`, `windows-x86_64-nsis`, `linux-x86_64-deb`, `linux-x86_64-rpm`).
   - Publishes or updates the GitHub Release using built-in `GITHUB_TOKEN` (`permissions: contents: write`) with all 8 release assets.

## Required GitHub Secrets & Variables

- **Secrets**: `TAURI_SIGNING_PRIVATE_KEY`, `TAURI_SIGNING_PRIVATE_KEY_PASSWORD`
- **Variables (`build_oauth` environment)**: `PRISM_GOOGLE_DESKTOP_CLIENT_ID`, `PRISM_GITHUB_OAUTH_CLIENT_ID`
