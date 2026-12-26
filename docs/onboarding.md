# PrismSpace First-Run Onboarding

PrismSpace displays a 6-step onboarding wizard ([OnboardingWizard.tsx](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/components/OnboardingWizard.tsx)) strictly on a user's first launch.

## Behavior & Persistence

- Onboarding completion metadata is stored atomically in `settings.json` inside the desktop app's per-user local data directory (`SettingsStore` in [settings_store.rs](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/src-tauri/src/settings_store.rs)):
  - **Windows**: `%LOCALAPPDATA%\app.prismspace.desktop\settings.json`
  - **Linux**: `~/.local/share/app.prismspace.desktop/settings.json`
- **Existing User Protection**: When `settings.json` does not exist yet (such as after upgrading from an earlier release), `SettingsStore::load_or_init` checks for existing PrismSpace databases (`prismspace.db`, `.swarm_runs.db`, `.swarm_checkpoints.db`, `user_tokens.db`, `secure_settings.db`, `hive_runs.db`). If any exist, `onboarding.completed` is initialized to `true` so existing users are never pushed through setup again.
- **Progressive Persistence**: Moving between steps updates `onboarding.current_step`, and preferences (theme, accent color, clock settings, wallpaper, API keys, local Ollama, local voice, update checking, and startup) save immediately so restarting mid-onboarding resumes cleanly.
- **Optionality**: Every customization, AI provider, local Ollama/voice, and behavior step supports **Skip this step**, **Configure later**, or **Skip Setup** cleanly without blocking application usage.

## Screen Sequence

1. **Welcome**: Displays the PrismSpace emblem, overview of multi-agent swarm execution, **Get Started**, and **Skip Setup**.
2. **Personalize PrismSpace**: Live preview plus Theme (`System`, `Dark`, `Light`), accent color presets, clock format (`12-hour` / `24-hour`), clock typeface, greeting toggle, and wallpaper + opacity.
3. **Cloud AI Providers (BYOK)**: Dynamic cards built from `BYOK_PROVIDERS` ([byok-storage.ts](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/lib/byok-storage.ts)) with show/hide, official console links, Save/Replace/Remove, and Test Connection backed by OS credential storage.
4. **Local AI & Voice (Optional)**: Optional setup for **Local Ollama** (`http://localhost:11434`, zero API keys) and **Turn-Based Local Voice (`sherpa-onnx`)**, with explicit Skip/Configure Later support.
5. **Application Behavior**: Independent toggles for **Automatically check for updates** (default: enabled) and **Start PrismSpace when my computer starts** (default: disabled).
6. **Completion**: Summary of selected appearance, configured cloud providers (no raw API keys), Ollama/Voice status, update check status, startup status, and **Finish**.
