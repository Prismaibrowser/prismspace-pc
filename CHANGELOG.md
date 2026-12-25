# Changelog

All notable changes to the PrismSpace desktop application are documented in this file.

## [0.1.0] - 2026-12-25

### Highlights
- **First-Run Onboarding Experience**: Added a 5-step guided setup wizard (`Welcome`, `Personalize PrismSpace`, `AI Provider & API Key Setup`, `Application Behavior`, and `Completion`) with progressive persistence, individual step skipping, Skip Setup, and automatic bypass for existing installations.
- **OS Credential Storage for AI Providers**: Stored user API keys for Groq Cloud, NVIDIA NIM, OpenAI, Anthropic Claude, Google Gemini, OpenRouter, and DeepSeek securely in Windows Credential Manager and Linux Secret Service (GNOME Keyring / KWallet), removing plaintext key persistence from `localStorage` and exposing only masked previews in the UI.
- **Application Settings, Themes & Native Startup**: Extended Settings with `General`, `Appearance` (`System` / `Dark` / `Light` themes and accent colors), `AI Providers`, and `Updates`, plus native system startup registration via `tauri-plugin-autostart` synchronized directly with OS state.
- **Signed GitHub Release Auto-Updater**: Integrated `tauri-plugin-updater` and `tauri-plugin-process` with cryptographic Minisign verification, bundle-aware targets for Windows NSIS (`.exe`), Debian/Ubuntu (`.deb`), and Fedora (`.rpm`), non-blocking 24-hour background update checks, download/verification progress UI, active-workflow safeguards, and graceful backend/SQLite shutdown before restart.
- **Obscura CDP Browser & Multi-Agent Execution Plans**: Replaced Chromium automation with checksum-verified Obscura over Playwright CDP streaming live screencast frames, added structured live `Execution Plan` step tracking across backend and UI, adaptive `1–4` Auto worker sizing, and risk-gated execution approval.
- **Release Automation & Verification**: Added `latest.json` manifest generation and validation, SHA-256 checksums for Windows installers, main-branch-reachable tag verification in GitHub Actions, container hardening for `prismspace-model-api`, and cross-drive Windows static export fixes.
