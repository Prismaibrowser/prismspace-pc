# In-App Signed GitHub Release Updates

PrismSpace implements signed, verified native in-app updates using `tauri-plugin-updater` and `tauri-plugin-process`, backed by GitHub Releases (`https://github.com/Prismaibrowser/prismspace-pc/releases/latest/download/latest.json`).

## Update Check Policy

- Managed in [updater_service.rs](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/src-tauri/src/updater_service.rs) and scheduled cleanly in [lib.rs](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/src-tauri/src/lib.rs).
- **Non-blocking startup check**: Waits 5 seconds after launch and only checks GitHub Releases if `updates.auto_check` is `true` and at least 24 hours have elapsed since `updates.last_check`. Never starts Python to check releases.
- **Offline resilience**: Network errors during scheduled background checks are swallowed silently and retried on the next 24-hour cycle. Manual checks in **Settings -> Updates** remain available even when auto-checking is disabled.

## Platform Targets & Bundle Awareness

`tauri-plugin-updater` v2.14.1 detects the installed package format at runtime via `tauri::utils::platform::bundle_type()`:

- **Windows NSIS**: `windows-x86_64-nsis` / `windows-x86_64` -> `PrismSpace-Setup.exe`
- **Debian / Ubuntu DEB**: `linux-x86_64-deb` -> `prismspace.deb`
- **Fedora / RHEL RPM**: `linux-x86_64-rpm` -> `prismspace.rpm`

A DEB installation never downloads an RPM update, and an RPM installation never downloads a DEB update. Unpackaged `development` builds report in-app updates as unsupported and direct users to GitHub Releases.

## Download, Cryptographic Verification & Install

1. Clicking **Download Update** downloads the target installer through `Update::download` while streaming progress (`prismspace-update-progress` with `downloadedBytes`, `totalBytes`, `percent`, and `phase`).
2. `Update::verify` checks the Minisign signature against `plugins.updater.pubkey` in [tauri.conf.json](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/src-tauri/tauri.conf.json). Any tampered or unsigned artifact is rejected immediately.
3. Clicking **Restart and Install**:
   - Checks `/api/agents` for active workflows (`initialising`, `planning`, `running`). If active runs exist, prompts the user explicitly before cancelling them.
   - Calls `POST /api/system/prepare-update` to cancel active runs cleanly, shut down Obscura CDP browser processes, and run `PRAGMA wal_checkpoint(TRUNCATE)` across SQLite databases, then terminates the Python sidecar.
   - Re-verifies the signature and invokes `Update::install`:
     - **Windows**: Runs the NSIS installer interactively (`passive` mode with UAC prompt for `C:\Program Files\PrismSpace\`) and relaunches automatically.
     - **Linux**: Invokes `dpkg -i` (DEB) or `rpm -U` (RPM) through `pkexec` / sudo authentication prompt without touching `~/.local/share/app.prismspace.desktop/`, then calls `app.restart()`.
4. **Backward Compatibility**: Pre-updater releases lack `tauri-plugin-updater`. Publish the first transition release through GitHub Releases so existing users can manually install it; all subsequent releases update automatically in-app.
