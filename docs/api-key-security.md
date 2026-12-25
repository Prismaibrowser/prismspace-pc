# AI Provider API Key Security

PrismSpace separates **user AI provider API keys**, **OAuth tokens**, and **update signing keys**, never storing AI provider keys in plaintext in `localStorage`, `sessionStorage`, SQLite, public JSON files, logs, or installer resources.

## Desktop Credential Storage

Handled in Rust by [secrets_manager.rs](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/src-tauri/src/secrets_manager.rs) using `keyring`:

- **Windows**: Windows Credential Manager (`app.prismspace.desktop` / `ai-provider-<provider>`).
- **Linux**: Secret Service API via GNOME Keyring or KWallet (`sync-secret-service`).

## Runtime Flow

1. When a user saves a key in Onboarding, Settings -> AI Providers, or [ByokModal.tsx](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/components/ByokModal.tsx), the frontend invokes `ai_provider_set_key`.
2. Rust stores the secret in the OS credential store and returns **only a masked indicator** (`sk-ant...9876`) plus metadata (`configured: true`, `source: "os_keyring"`). Raw keys are never returned back to the WebView after saving.
3. Rust pushes the credential into the running local Python backend over authenticated loopback HTTP (`POST /api/internal/runtime-credentials` with `Authorization: Bearer <HIVE_DESKTOP_TOKEN>`) and injects configured keys into the sidecar's process environment on launch (`start_backend` in [lib.rs](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/src-tauri/src/lib.rs)).
4. **Test Connection** (`ai_provider_test_key`) for saved keys reads the secret inside Rust memory and calls `/api/byok/verify` over loopback without returning the secret to JavaScript.

## Fallback & Legacy Migration

- **If OS Keyring Is Unavailable**: `SecretsManager` reports `keyringAvailable: false` with a clear explanation to the UI and retains the key in process memory for the active session only—never falling back silently to plaintext disk storage.
- **Legacy Migration**: On startup, [byok-storage.ts](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/lib/byok-storage.ts) checks for legacy `localStorage['prism_byok_api_keys']`, migrates keys into OS credential storage, and deletes the legacy `localStorage` entry.
- **Local Development**: `.env` loading remains supported when running outside `PRISM_DESKTOP_MODE=1`; production `.env` secrets are never bundled in installers.
- **OAuth Isolation**: Google and GitHub OAuth keys remain strictly isolated via [user_secrets.py](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/backend/user_secrets.py) (`oauth-token-encryption` keyring key + Fernet encryption).
