# Changelog

All notable changes to the PrismSpace desktop application are documented in this file.

## [0.1.2] - 2026-12-29

### Highlights
- **Document, Media & Research Workflows**: Added document workspaces and PDF/Excel processing, media workflows, and expanded research and search capabilities.
- **Voice & Local AI Improvements**: Improved voice assistant audio and routing, expanded the decision engine and ORPO evaluation flow, and added LAYA model setup and weights controls.
- **Reliability & UI Fixes**: Addressed React 19 compatibility and 3D badge rendering issues, hardened Lanyard geometry against invalid values, and refined assistant and settings workflows.

## [0.1.1] - 2026-12-27

### Highlights
- **Local Voice Assistant & Ollama Provider**: Added turn-based local speech-to-text, wake-word detection (`"Prism"`), and Piper VITS text-to-speech via `sherpa-onnx` (`1.13.8` with built-in `espeak-ng` phonemization), plus first-class local Ollama model discovery, pulls, and agent routing without API keys.
- **Evaluate & ORPO Improvement Loop**: Added structured run tracing, deterministic evaluation checks, isolated offline replay simulation, human approval gates, and a redesigned beginner-friendly **Evaluate** view with task quality charts, feedback readiness progress, and before/after comparison bars.
- **Typed Decision Engine & Slim Desktop Builds**: Added a pre-execution typed decision layer with bundled distilled weights (`distilled_decision_weights.npz`) and lightweight default installers that exclude heavyweight ML training libraries.
- **Provider Key Verification & UI Polish**: Fixed `/api/byok/verify` desktop sidecar verification (`httpx` import and safe error handling), simplified Onboarding and Settings copy, removed cluttered status badges and legacy migration prompts, and updated CI/packaging scripts.

## [0.1.0] - 2026-12-25

### Highlights
- **First-Run Onboarding Experience**: Added a 5-step guided setup wizard (`Welcome`, `Personalize PrismSpace`, `AI Provider & API Key Setup`, `Application Behavior`, and `Completion`) with progressive persistence, individual step skipping, Skip Setup, and automatic bypass for existing installations.
- **OS Credential Storage for AI Providers**: Stored user API keys for Groq Cloud, NVIDIA NIM, OpenAI, Anthropic Claude, Google Gemini, OpenRouter, and DeepSeek securely in Windows Credential Manager and Linux Secret Service (GNOME Keyring / KWallet), removing plaintext key persistence from `localStorage` and exposing only masked previews in the UI.
- **Application Settings, Themes & Native Startup**: Extended Settings with `General`, `Appearance` (`System` / `Dark` / `Light` themes and accent colors), `AI Providers`, and `Updates`, plus native system startup registration via `tauri-plugin-autostart` synchronized directly with OS state.
- **Signed GitHub Release Auto-Updater**: Integrated `tauri-plugin-updater` and `tauri-plugin-process` with cryptographic Minisign verification, bundle-aware targets for Windows NSIS (`.exe`), Debian/Ubuntu (`.deb`), and Fedora (`.rpm`), non-blocking 24-hour background update checks, download/verification progress UI, active-workflow safeguards, and graceful backend/SQLite shutdown before restart.
- **Obscura CDP Browser & Multi-Agent Execution Plans**: Replaced Chromium automation with checksum-verified Obscura over Playwright CDP streaming live screencast frames, added structured live `Execution Plan` step tracking across backend and UI, adaptive `1–4` Auto worker sizing, and risk-gated execution approval.
- **Release Automation & Verification**: Added `latest.json` manifest generation and validation, SHA-256 checksums for Windows installers, main-branch-reachable tag verification in GitHub Actions, container hardening for `prismspace-model-api`, and cross-drive Windows static export fixes.
