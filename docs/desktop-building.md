# Building PrismSpace Desktop

Desktop builds require a native build host for each OS. The Python backend is packaged on the target OS because PyInstaller does not cross-compile.

## Backend sidecar

Install the backend requirements and PyInstaller into a clean Python 3.11 environment, then run one command on each platform:

```bash
python -m pip install -r backend/requirements-desktop-build.txt
python scripts/package-desktop-backend.py --target linux-x64
```

On Windows, use `--target windows-x64`. The script downloads and SHA-256-verifies the pinned Obscura release (`v0.2.9`) into `desktop/obscura/`, bundles the `sherpa-onnx` Python runtime for local speech processing, and writes the Tauri-compatible target-triple binary under `src-tauri/binaries/`. It clears secret environment variables before starting PyInstaller and only includes a non-secret MCP template. It does not include `.env`, SQLite databases, virtual environments, training datasets, or large ASR/TTS speech models (users download those explicitly into per-user app data via Settings or Onboarding).

For standalone backend or test runs outside Tauri packaging, stage Obscura first with:

```bash
python scripts/install_obscura.py
```

The backend resolves the binary from `PRISM_OBSCURA_BIN`, `PRISM_RESOURCE_DIR/obscura/`, `desktop/obscura/`, or `PATH`, starts it bound to `127.0.0.1`, connects Playwright via `connect_over_cdp`, and streams live CDP `Page.screencastFrame` frames to the Agent Swarm UI.

The first implementation uses PyInstaller one-file because Tauri's current sidecar launcher expects one executable. This still needs measurements against an onedir layout and clean-machine runtime tests. Large model files are packaged separately by Tauri resources.

## Packaging status and remaining validation

- The sidecar build script downloads and SHA-256-verifies the pinned Obscura release into `desktop/obscura/`, which Tauri bundles under app resources (`obscura/`). The workflow runs an Obscura CDP smoke test (`--smoke-browser`) on Windows and Linux. Note that Obscura runs headless-only (live frames stream via CDP screencast into the UI), blocks loopback/private-network targets by default unless `PRISM_OBSCURA_ALLOW_PRIVATE_NETWORK=1` is set (for local fixtures), and disables `file://` URLs unless `PRISM_OBSCURA_ALLOW_FILE_ACCESS=1` is set.
- Desktop metadata maps the built-in Gmail, Drive, GitHub, filesystem, and browser tools to their existing Python in-process implementations. It does not start `npx` servers, so the installed app needs no Node runtime. These built-in paths are covered by the agent tool dispatcher; arbitrary user-added external MCP servers are not packaged.
- A missing backend sidecar prevents `tauri build`; build and smoke-test it on the target OS first.
- `.github/workflows/build-desktop.yml` defines main-only Windows NSIS, Ubuntu DEB, and Fedora RPM jobs. The Windows job builds the installer and sidecar, but install, launch, upgrade, and uninstall behavior still needs validation on a clean Windows machine. Live OAuth also needs provider registrations and a user consent session.
- Existing SQLite files can now be imported from the legacy backend/project folder. Existing OAuth tokens are decrypted with the user-entered old `FERNET_KEY` and re-encrypted with the desktop OS key. MCP values in the old `backend/hive/tools/.env` are imported into encrypted desktop settings. The importer backs up existing target DBs, preserves source files, and skips transient OAuth state. Exercise it against representative user copies before relying on it for production data.
- The desktop has no runtime dependency on Node for built-in MCP integrations. User-added external stdio MCP servers may still require their own runtimes and are not bundled.
- `npm run desktop:build` and `npm run desktop:dev` read `GOOGLE_CLIENT_ID` and `PRISM_GITHUB_OAUTH_CLIENT_ID` from `backend/.env` and pass them as public Rust compile-time configuration. CI passes them from repository variables `PRISM_GOOGLE_DESKTOP_CLIENT_ID` and `PRISM_GITHUB_OAUTH_CLIENT_ID` (GitHub forbids variable names starting with `GITHUB_`). OAuth client secrets are not passed to the desktop app.

## Clean Windows validation

Before calling the Windows installer production-ready, use a clean Windows VM with no Node.js or Python installed. Install the NSIS artifact, launch PrismSpace, confirm the sidecar starts and browser smoke behavior works, then exercise OAuth with registered desktop clients. Create and reopen user data, upgrade over that install, and verify data remains. Uninstall and verify app files are removed while user data remains. Repeat installation and startup after reboot. Record the Windows version, installer SHA-256, app version, and results for each step. This validation requires an actual Windows desktop session and real OAuth provider configuration; a successful CI compile alone does not establish it.

## Frontend

`npm ci && npm run desktop:frontend` exports the static UI into `out/`. `npm run desktop:build` then invokes Tauri and packages the frontend, Rust shell, Python sidecar, and configured model/resource files.

## Signed Updates & Release Automation

See [updater-signing.md](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/docs/updater-signing.md), [application-updates.md](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/docs/application-updates.md), and [github-release-workflow.md](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/docs/github-release-workflow.md) for setting `TAURI_SIGNING_PRIVATE_KEY` and `TAURI_SIGNING_PRIVATE_KEY_PASSWORD`, generating signed `.sig` bundles, producing `latest.json`, and publishing GitHub Releases.
