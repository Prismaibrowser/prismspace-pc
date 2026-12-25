# Onboarding, Settings & Updater Troubleshooting

## OS Credential Store Unavailable on Linux
- **Symptom**: Warning banner stating `OS credential storage is unavailable` and keys fall back to `session_memory`.
- **Cause**: Secret Service daemon (`gnome-keyring-daemon` or `kwalletd6`) is not running or D-Bus session keyring is locked (common in minimal headless window managers).
- **Fix**: Ensure GNOME Keyring or KWallet is installed and unlocked for the login session, then restart PrismSpace. In session-only fallback mode, PrismSpace deliberately refuses to write plaintext keys to disk.

## Startup Registration Fails
- **Linux**: Verify `~/.config/autostart` (`$XDG_CONFIG_HOME/autostart`) exists and is writable by your user.
- **Windows**: Verify standard user access to `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`. Any OS registration failure is surfaced inline and synced back to the true OS state.

## Update Check or Signature Errors
- **Error `Could not check GitHub Releases for updates`**: Verify HTTPS connectivity to `github.com` and confirm a release containing `latest.json` exists under `Prismaibrowser/prismspace-pc`.
- **Error `Refusing unverified update artifact` / signature mismatch**: The downloaded installer does not match `plugins.updater.pubkey` in [tauri.conf.json](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/src-tauri/tauri.conf.json) or the release `.sig` was regenerated with a different key. Download the signed release directly from GitHub Releases.
- **Linux DEB/RPM permission denied**: Package upgrades require system administrator authentication via `pkexec` / PolicyKit (`dpkg -i` on Ubuntu/Debian, `rpm -U` on Fedora). Ensure a desktop PolicyKit agent is running or install manually from GitHub Releases.
- **Windows UAC cancellation**: Installing to `C:\Program Files\PrismSpace\` requires approving the standard UAC elevation prompt during `Restart and Install`.

## Resetting First-Run Onboarding (QA / Testing)
- Quit PrismSpace cleanly and either invoke `reset_onboarding` or remove `settings.json` inside `~/.local/share/app.prismspace.desktop/` (Linux) / `%LOCALAPPDATA%\app.prismspace.desktop\` (Windows) when no database files exist.
