# PrismSpace desktop migration audit

Audit date: 2026-12-22

## Current application

- The frontend is Next.js 14.2.35 with React 18.3.1 and the App Router (`app/`). It has client-side React UI, static public assets, 26 Route Handler files under `app/api/`, and application routes under `app/`.
- Most `app/api/agent-swarm/*` and Google/GitHub auth handlers are live proxy endpoints to FastAPI. The UI and these routes currently expect the `HIVE_API_URL` setting and default to port 7433. Other routes include BYOK verification and document scraping.
- The Python service is `backend/muliti-agent.py`, a FastAPI app run through Uvicorn. It hosts Hive orchestration, SSE logs, workspace/file operations, browser automation, MCP integrations, model routing, and Google/GitHub OAuth. It has 13 Python source files at the backend root and a large dependency set in `backend/requirements.txt`.
- Python dependencies include FastAPI/Uvicorn, HTTP clients, four LLM provider SDKs, cryptography, LangGraph and SQLite checkpoints, NumPy/Pandas/scikit-learn/FAISS/XGBoost, and Playwright (driving the pinned Obscura headless browser over CDP). The built-in MCP actions run in Python; desktop configuration normalizes their display metadata so the app does not spawn `npx` servers. The sidecar build downloads and SHA-256-verifies Obscura into `desktop/obscura/`, with packaged CDP smoke tests defined in CI.
- The backend loads `backend/.env` with `python-dotenv`. Backend model inference resolves assets relative to the repository's `model/` directory. Its runtime workspace and skills paths also refer to repository-relative resources.

## Next.js desktop compatibility

The installed Next.js package is 14.2.35. The repository instruction asks for guides under `node_modules/next/dist/docs/`, but that directory is absent in this installed package and no neighboring Next package in this checkout contains it. The version-matched Next.js 14 static export and Route Handler guides were consulted instead.

Static export can produce the UI assets, but it cannot provide runtime API routes. Next.js 14 supports only static GET Route Handlers in export mode; these 26 handlers include POST, DELETE, dynamic request data, OAuth callbacks, proxies, and runtime checks. Setting `output: "export"` now would remove services the current UI depends on. Desktop production export must follow migration of those functions to FastAPI or Tauri commands and conversion of frontend calls to a desktop API client. No server-side rendering or Server Actions were found in the inspected app entry files, but the route handlers must be reviewed individually during that migration.

## Python, model, and resource inventory

Model artifacts detected by extension and actual file size:

| Resource | Format | Size | Current role / packaging note |
|---|---|---:|---|
| `model/Prismspace_model/semantic_model/artifacts/faiss.index` | FAISS index | ~763 MiB | Semantic retrieval; large runtime resource |
| `model/Prismspace_model/orpo/artifacts/adapter_model.safetensors` | Safetensors adapter | ~38.5 MiB | ORPO/reward model adapter; requires its tokenizer/config and inference dependencies |
| `model/Prismspace_model/model_router/artifacts/model_router.joblib` | Joblib | ~1.1 MiB | Model router |
| `model/Prismspace_model/semantic_model/artifacts/faiss.vectorizer.joblib` | Joblib | ~379 KiB | Semantic vectorizer |
| `model/Prismspace_model/orpo/artifacts/training_args.bin` | PyTorch serialization | ~6 KiB | Training metadata, not evidence of a standalone inference model |

The repository also contains training datasets and parquet files under `model/Prismspace_model/**/datasets`. These are not runtime assets and must not be bundled indiscriminately. No ONNX, GGUF, or standalone PyTorch weight file was found in the artifact scan. The full inference loading path and runtime-only asset closure still need verification before producing a self-contained installer.

Backend persistence currently uses `backend/.swarm_checkpoints.db`, `backend/.swarm_runs.db`, `backend/.orpo_memory.db`, and `backend/user_tokens.db`; code resolves these beside source modules. The first three are ignored runtime data, while a local `user_tokens.db` is present. `SQLITE_DB_PATH` is configurable for the SQL MCP tool and defaults to `./prismspace.db`. These paths need an explicit per-user app data migration before packaging: writable data cannot remain beside installed binaries. Existing DBs must be copied transactionally and retained through upgrades. No central migration framework or backup/restore flow was found in the audited paths.

## Environment variable inventory

Only variable names were inspected; secret values were not copied into this document or emitted in command output.

| Variable(s) | Used by | Classification | Desktop location / decision |
|---|---|---|---|
| `GOOGLE_CLIENT_ID`, `PRISM_GITHUB_OAUTH_CLIENT_ID` | Google/GitHub OAuth modules | Public identifier | Public desktop config only if provider setup supports the selected desktop flow |
| `GOOGLE_CLIENT_SECRET`, `PRISM_GITHUB_OAUTH_CLIENT_SECRET` | Python OAuth code exchange | Server-only credentials | Must remain on a trusted remote auth service. A packaged desktop executable cannot protect these values |
| `GOOGLE_REDIRECT_URI`, `PRISM_GITHUB_OAUTH_REDIRECT_URI` | OAuth redirect and code exchange | Public protocol configuration | Must be changed to registered desktop loopback/custom-scheme redirect handling and verified state/PKCE flow |
| `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `GROQ_API_KEY`, `DEEPSEEK_API_KEY`, `NVIDIA_API_KEY`, `OPENROUTER_API_KEY`, `GOOGLE_API_KEY` | Python providers/model routing | Sensitive provider credentials | User-owned credentials in OS credential storage; never installer/build values |
| `FERNET_KEY` | Encryption for OAuth tokens in `backend/user_tokens.db` | Sensitive user encryption key | Per-install user secret in OS credential storage; migration must preserve access to existing encrypted tokens |
| `GITHUB_PERSONAL_ACCESS_TOKEN`, `GITHUB_TOKEN`, `GOOGLE_ACCESS_TOKEN`, `GOOGLE_DRIVE_CREDENTIALS`, `GDRIVE_API_KEY` | MCP/provider fallbacks | Sensitive user credentials | OS credential storage or remove only after equivalent UI/settings migration |
| `METRICS_TOKEN`, `GRAFANA_CLOUD_API_KEY`, `RENDER_METRICS_TOKEN`, `RAILWAY_METRICS_TOKEN`, `CLOUDFLARE_METRICS_TOKEN` | Metrics / monitoring configuration | Server/operations secrets | Not included in desktop build; only use in corresponding hosted monitoring service |
| `GRAFANA_CLOUD_PROMETHEUS_URL`, `GRAFANA_CLOUD_PROMETHEUS_USER`, `RENDER_METRICS_HOST`, `RAILWAY_METRICS_HOST`, `CLOUDFLARE_METRICS_HOST` | Monitoring deployment | Operations configuration | Hosted monitoring configuration, not desktop app config |
| `HIVE_API_URL`, `HIVE_BIND_HOST`, `HIVE_PORT`, `HIVE_DESKTOP_TOKEN`, `ALLOWED_ORIGINS`, `PRISM_BACKEND_RELOAD`, `PRISM_OBSCURA_BIN`, `HIVE_TERMINAL_SHELL`, `SQLITE_DB_PATH` | Frontend proxy/backend startup/runtime | Runtime configuration; `HIVE_DESKTOP_TOKEN` is a sensitive per-launch credential | Desktop-managed endpoint, loopback policy, bundled Obscura binary path, data paths, and platform settings; no hardcoded frontend endpoint/token |
| `NEXT_PUBLIC_SITE_URL`, `NEXT_PUBLIC_POSTHOG_HOST`, `NEXT_PUBLIC_POSTHOG_PROJECT_TOKEN`, `POSTHOG_HOST`, `POSTHOG_PROJECT_TOKEN` | Next metadata/telemetry | Public config or telemetry credential | Keep public values explicitly classified; desktop telemetry opt-in/configuration requires product decision |

The root `.env.local` and `backend/.env` are local configuration files and must never be copied into installers. `.env.example` and `backend/.env.example` contain placeholders only. The backend example now documents GitHub OAuth plus the loopback bind, port, and per-launch token settings; not every optional fallback variable referenced by code is listed there.

## Authentication audit and desktop decisions

The existing Google and GitHub flows are implemented in Python and proxied through Next.js Route Handlers. The modules write encrypted user tokens to `backend/user_tokens.db`; their shared Fernet key was previously supplied through `FERNET_KEY`. Login creates a cryptographically random, provider-bound OAuth state with a ten-minute expiry and callbacks consume it once. Desktop Google uses PKCE and the system browser with a dynamic loopback redirect; desktop GitHub uses the OAuth App device flow. Neither flow packages a client secret. On desktop, Rust loads or creates the Fernet key in Windows Credential Manager or Linux Secret Service and passes it only to the backend process. When that credential store is unavailable, general app startup continues and OAuth returns a clear error.

Google must be configured with a desktop OAuth client; GitHub Device Flow must be enabled on the existing OAuth App. Linux needs a running Secret Service implementation (such as GNOME Keyring or KWallet) for OAuth token encryption. The legacy data importer now asks for the old `FERNET_KEY` and re-encrypts OAuth token rows with the desktop OS-stored key. It can also import values from the old `backend/hive/tools/.env` into encrypted desktop settings. User data import has not yet been exercised with representative production databases or on Windows.

## Database and upgrade decisions

Keep existing SQLite schemas and application operations. The desktop settings UI now offers a non-destructive import of supported legacy SQLite DBs from the old backend or project folder. Each existing target DB is backed up before merging; imported rows do not replace existing IDs; source files remain untouched. Token columns are re-encrypted during import, and transient OAuth state is skipped. Installer packaging must include no populated runtime DBs or local tokens. The importer still needs platform-specific testing against copies of representative databases.

## Required migration sequence

1. Move runtime DB/workspace/config paths to the platform app data directory with a one-time, non-destructive copy and backup.
2. Design the local backend's loopback bind, port allocation, per-launch bearer token, health handshake, shutdown, and crash policy in Rust; avoid accepting the current unrestricted `0.0.0.0` default.
3. Add authenticated backend request middleware and restrict CORS to the actual Tauri origin. The current FastAPI routes do not establish a per-launch desktop API token.
4. Migrate the 26 Next.js handlers, especially BYOK verification, scraping, OAuth callbacks, and every agent-swarm proxy/stream/file operation, to FastAPI or narrowly scoped Tauri commands. Preserve response shapes and streaming.
5. Update the existing UI to use one desktop-aware API client, while retaining web behavior if the web app remains supported.
6. Configure Next.js 14 static export only after the runtime route migration. Verify all pages render without build-time access to user data or secrets.
7. Establish PyInstaller hidden imports/data collection from actual imports and runtime resource usage. Build separately on Windows and Linux. The desktop bundle includes checksum-verified Obscura binaries driven over Playwright `connect_over_cdp`; built-in MCP features run in-process without Node. Verify packaged Obscura CDP launch in CI and on clean target machines.
8. Bundle only runtime model files and required licenses. Measure installer size; the FAISS artifact alone is about 763 MiB before compression.
9. Add Tauri 2 sidecar naming/config, NSIS/DEB/RPM packaging, icons, and main-only cross-platform workflows. RPM must build in a Fedora-compatible environment.
10. Validate clean installs, first-run data migration, OAuth, streaming, local binding/token enforcement, persistence, process cleanup, and upgrades on all target operating systems. Windows installation and real OAuth remain unvalidated until run in a clean Windows desktop session with registered provider clients.

## Implementation status

Implemented foundations:

- FastAPI defaults to `127.0.0.1`; `HIVE_BIND_HOST` and `HIVE_PORT` allow explicit deployment overrides. `HIVE_DESKTOP_TOKEN` enables bearer-token checks for `/api/*`, leaving `/health` available for startup probes.
- Google and GitHub OAuth logins create provider-bound random state values in SQLite and callbacks consume them once within ten minutes.
- Desktop Google uses a system-browser loopback callback with PKCE and one-time completion polling. Desktop GitHub uses the OAuth device flow, with its device code shown to the user. The frontend stores only the returned account ID; OAuth tokens remain in the backend data directory.
- Runtime database, workspace, custom-skill, and model paths now accept desktop resource/data-directory configuration while preserving the existing source-tree defaults.
- A Tauri 2 shell configuration and Rust process supervisor exist. It allocates a loopback port, generates a session token, launches the platform sidecar, waits for `/health`, exposes endpoint/token only through a Tauri command, monitors exit, and kills the process group at shutdown.
- The desktop frontend client can add the Rust-issued bearer token and route the existing agent-swarm calls directly to FastAPI. SSE log streaming uses authenticated `fetch` in Tauri and keeps `EventSource` on the web.
- `scripts/build-desktop-frontend.mjs` builds static assets in a temporary project copy without modifying the source tree or including the Next API routes. This lets the web build continue using its server routes.

The conversion is still incomplete. A PyInstaller entry point, native-host sidecar build script, and main-only Windows/Ubuntu/Fedora GitHub Actions workflow now exist, and the sidecar script stages checksum-verified Obscura binaries with CDP browser smoke tests in CI. Built-in MCP integrations use in-process Python implementations, removing their `npx` dependency. Legacy database/token and MCP secret import flows are implemented but have not yet been exercised with representative user data. OAuth has not been exercised against real provider registrations. The API client routes agent-swarm operations, BYOK verification, account status, OAuth, and the scraper endpoint to FastAPI. The scraper has parser and URL-safety unit tests but has not been exercised against live websites. Build-size and secret inspection, Windows/Fedora package validation, and a clean Windows install/upgrade/uninstall test remain outstanding. The Rust process supervisor and app-data wiring have only had compile-level checks, not packaged runtime tests. See [desktop-building.md](desktop-building.md) for the current sidecar build procedure and limitations.

Verification completed: TypeScript checking passed; four OAuth-state and seven scraper unit tests passed; Python compilation passed; `cargo check` passed using a temporary config override to omit the as-yet-unbuilt sidecar; `npm run desktop:frontend` produced a static export; and `npm run build` passed for the existing web app. The web build reported React hook dependency and `<img>` lint warnings in `components/AgentSwarm.tsx`, `components/SwarmBrowserWindow.tsx`, and `components/SwarmReplyBar.tsx`. No desktop installer has been built or security-inspected.

## References

- [Next.js 14 static exports](https://nextjs.org/docs/14/app/building-your-application/deploying/static-exports)
- [Next.js 14 Route Handlers](https://nextjs.org/docs/14/app/building-your-application/routing/route-handlers)
