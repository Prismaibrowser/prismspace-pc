# Application Settings & Persistence

All onboarding options and application preferences can be edited anytime in the **Settings** dialog ([SettingsModal.tsx](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/components/SettingsModal.tsx)).

## Storage Locations

- **Windows**: `%LOCALAPPDATA%\app.prismspace.desktop\settings.json`
- **Linux**: `~/.local/share/app.prismspace.desktop/settings.json`

Settings are written atomically via temporary files (`settings.json.tmp.<uuid>`) + rename in [settings_store.rs](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/src-tauri/src/settings_store.rs), preventing partial writes or silent resets across restarts and upgrades.

## Sections

### General
- **Launch PrismSpace at startup**: Synchronized directly with OS startup registration via `tauri-plugin-autostart`.
- **Automatically check for updates**: Enables/disables periodic 24-hour background GitHub Release checks.
- **Installed version & package type**: Displays current semantic version and detected installer type (`nsis`, `deb`, `rpm`, `development`, or `web`) plus **Check for updates now**.
- **Dashboard & Greetings** and **Local Workspace Data**: Existing greeting toggles and IndexedDB workspace counters.

### Appearance
- **Theme & Accent**: `System`, `Dark`, and `Light` modes applied cleanly to `document.documentElement` via [ThemeRuntimeSync.tsx](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/components/ThemeRuntimeSync.tsx), plus accent color presets (`#00df81`, `#38bdf8`, `#fbbf24`, `#f43f5e`, `#ffffff`).
- **Wallpaper & Surface Opacity**: Static presets, animated backgrounds, custom uploads (`<= 50MB` in IndexedDB), wallpaper opacity (`0–100%`), and DevTools/panel translucency (`10–100%`).

### AI Providers
- Lists all integrated providers (`Groq Cloud`, `NVIDIA NIM`, `OpenAI`, `Anthropic Claude`, `Google Gemini`, `OpenRouter`, `DeepSeek API`).
- Shows masked status (`gsk_ab...9x1z`), Add / Replace / Remove actions, official console links, and Test Connection backed by OS credential storage.

### Updates
- Toggle automatic update checking, run manual **Check for Updates Now**, inspect GitHub release notes and publication date, track download progress and signature verification, and click **Restart to Update** when ready.
- Settings mutations conflicting with active downloads or installations are disabled while an update operation is active.

### Clock & Profile
- Preserves existing 12/24-hour format, 16 clock typefaces, color presets, and 3D Lanyard ID badge identity preferences.
