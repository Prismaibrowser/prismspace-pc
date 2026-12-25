# Native System Startup (Autostart)

PrismSpace integrates native OS login startup using the official Tauri 2 autostart plugin (`tauri-plugin-autostart`).

## OS Mechanisms

- **Windows 10/11**: Registers/removes a per-user startup entry for the installed PrismSpace executable without requiring a background Windows service.
- **Linux (Debian, Ubuntu, Fedora)**: Creates/removes the standard XDG desktop entry in `$XDG_CONFIG_HOME/autostart/` (default `~/.config/autostart/`).

## UI & State Synchronization

- Exposed via `get_startup_state` and `set_startup_enabled` commands in [lib.rs](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/src-tauri/src/lib.rs).
- Permissions `autostart:allow-enable`, `autostart:allow-disable`, and `autostart:allow-is-enabled` are declared in [default.json](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/src-tauri/capabilities/default.json).
- On startup and every toggle action in Onboarding Screen 4 or Settings -> General, PrismSpace queries `app.autolaunch().is_enabled()` directly from the OS so `settings.json` (`startup.enabled`) always matches actual OS state.
- If OS registration fails (for example, restricted desktop environment or read-only XDG autostart directory), an explicit error banner is displayed and the toggle reverts cleanly to the true OS state.
