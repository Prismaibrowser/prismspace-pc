mod prism_assistant;
mod secrets_manager;
mod settings_store;
mod updater_service;

use std::{
    collections::VecDeque,
    fs::File,
    io::{Read, Write},
    net::{TcpListener, TcpStream},
    path::PathBuf,
    sync::{
        atomic::{AtomicBool, Ordering},
        Arc, Mutex,
    },
    thread,
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};

use serde::Serialize;
use tauri::{AppHandle, Emitter, Manager, State};
use tauri_plugin_autostart::ManagerExt as AutostartManagerExt;
use tauri_plugin_shell::{
    process::{CommandChild, CommandEvent},
    ShellExt,
};
use uuid::Uuid;

use secrets_manager::{
    loopback_post_json, provider_descriptor, AiProviderCredentialStatus,
    AiProviderStatusSnapshot, SecretsManager,
};
use settings_store::{utc_timestamp_iso, AppSettings, AppSettingsPatch, SettingsStore};
use updater_service::{
    current_app_meta, download_pending_update, install_ready_update, run_update_check,
    shutdown_backend_for_update, AppMetaInfo, UpdateCheckResult, UpdaterState,
};

const BACKEND_STARTUP_TIMEOUT: Duration = Duration::from_secs(90);

fn oauth_encryption_key() -> Result<String, String> {
    let entry = keyring::Entry::new("app.prismspace.desktop", "oauth-token-encryption")
        .map_err(|error| format!("Could not access the OS credential store: {error}"))?;
    match entry.get_password() {
        Ok(key) => Ok(key),
        Err(keyring::Error::NoEntry) => {
            let mut bytes = [0_u8; 32];
            bytes[..16].copy_from_slice(Uuid::new_v4().as_bytes());
            bytes[16..].copy_from_slice(Uuid::new_v4().as_bytes());
            let key = base64::Engine::encode(&base64::engine::general_purpose::URL_SAFE, bytes);
            entry.set_password(&key).map_err(|error| {
                format!(
                    "Could not save the OAuth encryption key in the OS credential store: {error}"
                )
            })?;
            Ok(key)
        }
        Err(error) => Err(format!(
            "Could not read the OAuth encryption key from the OS credential store: {error}"
        )),
    }
}

struct BackendReadiness {
    ready: AtomicBool,
    exited_code: Mutex<Option<Option<i32>>>,
    error: Mutex<Option<String>>,
    recent_logs: Mutex<VecDeque<String>>,
    log_path: PathBuf,
}

impl BackendReadiness {
    fn new(log_path: PathBuf) -> Self {
        Self {
            ready: AtomicBool::new(false),
            exited_code: Mutex::new(None),
            error: Mutex::new(None),
            recent_logs: Mutex::new(VecDeque::with_capacity(40)),
            log_path,
        }
    }

    fn failed(log_path: PathBuf, error_message: String) -> Self {
        Self {
            ready: AtomicBool::new(false),
            exited_code: Mutex::new(Some(None)),
            error: Mutex::new(Some(error_message)),
            recent_logs: Mutex::new(VecDeque::new()),
            log_path,
        }
    }

    fn push_log_line(&self, line: &str) {
        let trimmed = line.trim();
        if trimmed.is_empty() {
            return;
        }
        if let Ok(mut logs) = self.recent_logs.lock() {
            if logs.len() >= 40 {
                logs.pop_front();
            }
            logs.push_back(trimmed.to_string());
        }
    }

    fn format_failure(&self, base: &str) -> String {
        let tail = self
            .recent_logs
            .lock()
            .ok()
            .map(|logs| logs.iter().cloned().collect::<Vec<_>>().join(" | "))
            .unwrap_or_default();
        if tail.is_empty() {
            format!("{base} (see {})", self.log_path.display())
        } else {
            format!("{base}: {tail} (see {})", self.log_path.display())
        }
    }
}

pub struct BackendState {
    pub endpoint: String,
    pub token: String,
    pub child: Mutex<Option<CommandChild>>,
    readiness: Arc<BackendReadiness>,
}

#[derive(serde::Serialize)]
#[serde(rename_all = "camelCase")]
struct BackendConfig {
    endpoint: String,
    token: String,
}

#[derive(serde::Serialize)]
#[serde(rename_all = "camelCase")]
struct BackendStatus {
    ready: bool,
    starting: bool,
    error: Option<String>,
    log_path: String,
}

#[tauri::command]
fn open_auth_url(url: String) -> Result<(), String> {
    let parsed = url::Url::parse(&url).map_err(|_| "Invalid authentication URL".to_string())?;
    let allowed = parsed.scheme() == "https"
        && ((parsed.host_str() == Some("accounts.google.com")
            && parsed.path().starts_with("/o/oauth2/"))
            || (parsed.host_str() == Some("github.com") && parsed.path() == "/login/device"));
    if !allowed {
        return Err("Authentication URL is outside the allowed provider endpoints".into());
    }
    open::that(parsed.as_str()).map_err(|error| error.to_string())
}

fn is_allowed_external_url(parsed: &url::Url) -> bool {
    let host = parsed.host_str().unwrap_or("");
    parsed.scheme() == "https"
        && (host == "console.groq.com"
            || host == "build.nvidia.com"
            || host == "platform.openai.com"
            || host == "console.anthropic.com"
            || host == "aistudio.google.com"
            || host == "openrouter.ai"
            || host == "platform.deepseek.com"
            || host == "ollama.com"
            || (host == "huggingface.co"
                && (parsed.path().starts_with("/nvidia/personaplex-7b-v1")
                    || parsed.path().starts_with("/convaiinnovations/laya")))
            || (host == "nandhakishorm.github.io" && parsed.path().starts_with("/laya"))
            || (host == "github.com"
                && (parsed.path().starts_with("/Prismaibrowser/prismspace-pc")
                    || parsed.path().starts_with("/k2-fsa/sherpa-onnx")
                    || parsed.path().starts_with("/NVIDIA/personaplex")
                    || parsed.path().starts_with("/NandhaKishorM/laya"))))
}

fn is_allowed_search_url(parsed: &url::Url) -> bool {
    let host = parsed.host_str().unwrap_or("");
    let is_google_domain = host == "www.google.com"
        || host == "scholar.google.com"
        || host == "news.google.com"
        || host == "books.google.com"
        || host == "patents.google.com"
        || host == "maps.google.com"
        || host.starts_with("www.google.");
    parsed.scheme() == "https"
        && (is_google_domain
            || matches!(
                host,
                "search.brave.com"
                    | "duckduckgo.com"
                    | "html.duckduckgo.com"
                    | "www.youtube.com"
                    | "youtube.com"
                    | "www.bing.com"
                    | "search.yahoo.com"
                    | "yandex.com"
                    | "www.baidu.com"
                    | "www.startpage.com"
                    | "www.perplexity.ai"
                    | "kagi.com"
            ))
}

fn is_allowed_media_external_url(parsed: &url::Url) -> bool {
    if parsed.scheme() != "https" {
        return false;
    }
    let Some(host) = parsed.host_str() else {
        return false;
    };
    let lower = host.to_lowercase();
    if lower == "localhost"
        || lower == "127.0.0.1"
        || lower == "::1"
        || lower.ends_with(".local")
        || lower.starts_with("10.")
        || lower.starts_with("192.168.")
    {
        return false;
    }
    if let Ok(ip) = lower.parse::<std::net::IpAddr>() {
        return match ip {
            std::net::IpAddr::V4(v4) => {
                !(v4.is_loopback() || v4.is_private() || v4.is_link_local() || v4.is_unspecified())
            }
            std::net::IpAddr::V6(v6) => !(v6.is_loopback() || v6.is_unspecified()),
        };
    }
    true
}

#[tauri::command]
fn open_external_url(url: String) -> Result<(), String> {
    let parsed = url::Url::parse(&url).map_err(|_| "Invalid external URL".to_string())?;
    if !is_allowed_external_url(&parsed) {
        return Err("URL is outside the allowed PrismSpace external domains".into());
    }
    open::that(parsed.as_str()).map_err(|error| error.to_string())
}

#[tauri::command]
fn open_search_url(url: String) -> Result<(), String> {
    let parsed = url::Url::parse(&url).map_err(|_| "Invalid search URL".to_string())?;
    if !is_allowed_search_url(&parsed) {
        return Err("URL is outside the allowed PrismSpace search engines".into());
    }
    open::that(parsed.as_str()).map_err(|error| error.to_string())
}

#[tauri::command]
fn open_media_url(url: String) -> Result<(), String> {
    let parsed = url::Url::parse(&url).map_err(|_| "Invalid media URL".to_string())?;
    if !is_allowed_media_external_url(&parsed) {
        return Err("Only public HTTPS URLs may be opened in the system browser".into());
    }
    open::that(parsed.as_str()).map_err(|error| error.to_string())
}

#[tauri::command]
fn reveal_in_file_manager(app: AppHandle, path: String) -> Result<(), String> {
    let requested = PathBuf::from(path.trim());
    if requested.as_os_str().is_empty() || !requested.exists() {
        return Err("File path does not exist.".into());
    }
    let canon_target = requested.canonicalize().map_err(|e| e.to_string())?;
    let data_root = app
        .path()
        .app_local_data_dir()
        .map_err(|e| e.to_string())?
        .canonicalize()
        .map_err(|e| e.to_string())?;
    if !canon_target.starts_with(&data_root) {
        return Err("Access denied: file is outside PrismSpace data directory.".into());
    }
    #[cfg(target_os = "windows")]
    {
        std::process::Command::new("explorer")
            .arg(format!("/select,{}", canon_target.display()))
            .spawn()
            .map_err(|e| e.to_string())?;
        return Ok(());
    }
    #[cfg(not(target_os = "windows"))]
    {
        let folder = canon_target.parent().unwrap_or(&canon_target);
        open::that(folder).map_err(|e| e.to_string())
    }
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
struct StartupStatePayload {
    enabled: bool,
    supported: bool,
    error: Option<String>,
}

#[tauri::command]
fn get_app_settings(settings_store: State<'_, SettingsStore>) -> AppSettings {
    settings_store.get()
}

#[tauri::command]
fn update_app_settings(
    app: AppHandle,
    patch: AppSettingsPatch,
    settings_store: State<'_, SettingsStore>,
) -> Result<AppSettings, String> {
    let voice_or_bg_changed = patch.voice.is_some() || patch.background.is_some();
    let next = settings_store.apply_patch(patch)?;
    if voice_or_bg_changed {
        prism_assistant::update_tray_indicator(&app, &next, None);
        prism_assistant::refresh_global_shortcut(
            &app,
            next.voice.global_shortcut.clone(),
            next.voice.enabled && next.voice.global_shortcut_enabled,
        );
        prism_assistant::sync_wake_word_async(app.clone(), next.clone());
    }
    let _ = app.emit("prism:settings-updated", next.clone());
    Ok(next)
}

#[tauri::command]
fn complete_onboarding(
    skipped: bool,
    settings_store: State<'_, SettingsStore>,
    secrets: State<'_, SecretsManager>,
) -> Result<AppSettings, String> {
    let configured = secrets.configured_provider_ids();
    settings_store.update(|s| {
        s.onboarding.completed = true;
        s.onboarding.completed_at = Some(utc_timestamp_iso());
        s.onboarding.skipped = skipped;
        s.onboarding.current_step = 5;
        s.providers.configured = configured;
    })
}

#[tauri::command]
fn reset_onboarding(settings_store: State<'_, SettingsStore>) -> Result<AppSettings, String> {
    settings_store.update(|s| {
        s.onboarding.completed = false;
        s.onboarding.completed_at = None;
        s.onboarding.skipped = false;
        s.onboarding.current_step = 0;
    })
}

#[tauri::command]
fn ai_provider_list_status(
    secrets: State<'_, SecretsManager>,
    settings_store: State<'_, SettingsStore>,
) -> AiProviderStatusSnapshot {
    let snapshot = secrets.status_snapshot();
    let configured: Vec<String> = snapshot
        .providers
        .iter()
        .filter(|p| p.configured)
        .map(|p| p.provider.clone())
        .collect();
    let _ = settings_store.update(|s| {
        s.providers.configured = configured;
    });
    snapshot
}

fn push_runtime_credential_if_running(
    backend: &BackendState,
    env_key: &str,
    value: Option<&str>,
) {
    if backend.endpoint.is_empty() {
        return;
    }
    let payload = serde_json::json!({
        "env_key": env_key,
        "value": value.unwrap_or(""),
        "remove": value.is_none(),
    });
    let _ = loopback_post_json(
        &backend.endpoint,
        &backend.token,
        "/api/internal/runtime-credentials",
        &payload.to_string(),
        Duration::from_secs(3),
    );
}

#[tauri::command]
fn ai_provider_set_key(
    provider: String,
    api_key: String,
    secrets: State<'_, SecretsManager>,
    settings_store: State<'_, SettingsStore>,
    backend: State<'_, BackendState>,
) -> Result<AiProviderCredentialStatus, String> {
    let status = secrets.set_key(&provider, &api_key)?;
    push_runtime_credential_if_running(&backend, &status.env_key, Some(api_key.trim()));
    let configured = secrets.configured_provider_ids();
    let _ = settings_store.update(|s| {
        s.providers.configured = configured;
    });
    Ok(status)
}

#[tauri::command]
fn ai_provider_remove_key(
    provider: String,
    secrets: State<'_, SecretsManager>,
    settings_store: State<'_, SettingsStore>,
    backend: State<'_, BackendState>,
) -> Result<AiProviderCredentialStatus, String> {
    let status = secrets.remove_key(&provider)?;
    push_runtime_credential_if_running(&backend, &status.env_key, None);
    let configured = secrets.configured_provider_ids();
    let _ = settings_store.update(|s| {
        s.providers.configured = configured;
    });
    Ok(status)
}

#[tauri::command]
async fn ai_provider_test_key(
    provider: String,
    api_key: Option<String>,
    secrets: State<'_, SecretsManager>,
    backend: State<'_, BackendState>,
) -> Result<serde_json::Value, String> {
    let desc = provider_descriptor(&provider)
        .ok_or_else(|| format!("Unsupported AI provider: {provider}"))?;
    let secret = match api_key {
        Some(raw) if !raw.trim().is_empty() => raw.trim().to_string(),
        _ => secrets
            .read_secret_internal(desc.id)
            .ok_or_else(|| format!("No API key configured for {}", desc.id))?,
    };
    let endpoint = backend.endpoint.clone();
    let token = backend.token.clone();
    let provider_id = desc.id.to_string();

    tauri::async_runtime::spawn_blocking(move || {
        let payload = serde_json::json!({
            "provider": provider_id,
            "apiKey": secret,
        });
        let (_status, body) = loopback_post_json(
            &endpoint,
            &token,
            "/api/byok/verify",
            &payload.to_string(),
            Duration::from_secs(20),
        )?;
        serde_json::from_str::<serde_json::Value>(&body)
            .map_err(|_| "Unexpected response while verifying API key.".to_string())
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
fn get_startup_state(
    app: AppHandle,
    settings_store: State<'_, SettingsStore>,
) -> StartupStatePayload {
    match app.autolaunch().is_enabled() {
        Ok(enabled) => {
            let _ = settings_store.update(|s| {
                s.startup.enabled = enabled;
            });
            StartupStatePayload {
                enabled,
                supported: true,
                error: None,
            }
        }
        Err(err) => StartupStatePayload {
            enabled: settings_store.get().startup.enabled,
            supported: false,
            error: Some(format!("Could not inspect system startup registration: {err}")),
        },
    }
}

#[tauri::command]
fn set_startup_enabled(
    enabled: bool,
    app: AppHandle,
    settings_store: State<'_, SettingsStore>,
) -> Result<StartupStatePayload, String> {
    let mgr = app.autolaunch();
    let action_res = if enabled { mgr.enable() } else { mgr.disable() };
    if let Err(err) = action_res {
        let actual = mgr.is_enabled().unwrap_or(false);
        let _ = settings_store.update(|s| {
            s.startup.enabled = actual;
        });
        return Err(format!("Could not update startup registration: {err}"));
    }

    let actual = mgr
        .is_enabled()
        .map_err(|err| format!("Startup updated, but OS state could not be verified: {err}"))?;
    let _ = settings_store.update(|s| {
        s.startup.enabled = actual;
    });
    if actual != enabled {
        return Err(
            "The operating system did not reflect the requested startup registration state."
                .to_string(),
        );
    }

    Ok(StartupStatePayload {
        enabled: actual,
        supported: true,
        error: None,
    })
}

#[tauri::command]
fn get_app_meta(app: AppHandle, settings_store: State<'_, SettingsStore>) -> AppMetaInfo {
    let path_str = settings_store.settings_path().display().to_string();
    current_app_meta(&app, &path_str)
}

#[tauri::command]
async fn check_for_app_update(app: AppHandle, manual: bool) -> Result<UpdateCheckResult, String> {
    run_update_check(&app, manual).await
}

#[tauri::command]
async fn download_app_update(app: AppHandle) -> Result<UpdateCheckResult, String> {
    download_pending_update(&app).await
}

#[tauri::command]
async fn install_downloaded_update(
    app: AppHandle,
    force_stop_active_runs: bool,
) -> Result<(), String> {
    install_ready_update(&app, force_stop_active_runs).await
}

#[tauri::command]
fn dismiss_update_version(
    version: String,
    settings_store: State<'_, SettingsStore>,
) -> Result<AppSettings, String> {
    settings_store.update(|s| {
        s.updates.dismissed_version = Some(version);
    })
}

#[tauri::command]
fn backend_config(state: State<'_, BackendState>) -> BackendConfig {
    BackendConfig {
        endpoint: state.endpoint.clone(),
        token: state.token.clone(),
    }
}

#[tauri::command]
fn backend_status(state: State<'_, BackendState>) -> BackendStatus {
    let ready = state.readiness.ready.load(Ordering::Acquire);
    let error = state
        .readiness
        .error
        .lock()
        .ok()
        .and_then(|guard| guard.clone());
    let exited = state
        .readiness
        .exited_code
        .lock()
        .ok()
        .is_some_and(|guard| guard.is_some());
    BackendStatus {
        ready,
        starting: !ready && !exited && error.is_none(),
        error,
        log_path: state.readiness.log_path.display().to_string(),
    }
}

#[tauri::command]
async fn wait_for_backend_ready(state: State<'_, BackendState>) -> Result<(), String> {
    let readiness = Arc::clone(&state.readiness);
    tauri::async_runtime::spawn_blocking(move || {
        let deadline = Instant::now() + BACKEND_STARTUP_TIMEOUT;
        while Instant::now() < deadline {
            if readiness.ready.load(Ordering::Acquire) {
                return Ok(());
            }
            if let Ok(guard) = readiness.error.lock() {
                if let Some(err) = guard.as_ref() {
                    return Err(err.clone());
                }
            }
            if let Ok(guard) = readiness.exited_code.lock() {
                if let Some(code) = *guard {
                    return Err(readiness.format_failure(&format!(
                        "The local PrismSpace backend exited before becoming ready (code {code:?})"
                    )));
                }
            }
            thread::sleep(Duration::from_millis(100));
        }
        Err(readiness.format_failure("The local PrismSpace backend did not become ready in time"))
    })
    .await
    .map_err(|error| error.to_string())?
}

fn reserve_loopback_port() -> Result<u16, String> {
    let listener = TcpListener::bind(("127.0.0.1", 0)).map_err(|error| error.to_string())?;
    listener
        .local_addr()
        .map(|address| address.port())
        .map_err(|error| error.to_string())
}

fn health_check(port: u16) -> bool {
    let Ok(mut stream) = TcpStream::connect_timeout(
        &format!("127.0.0.1:{port}")
            .parse()
            .expect("valid loopback address"),
        Duration::from_millis(250),
    ) else {
        return false;
    };
    let _ = stream.set_read_timeout(Some(Duration::from_millis(250)));
    if stream
        .write_all(b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
        .is_err()
    {
        return false;
    }
    let mut response = [0_u8; 128];
    matches!(stream.read(&mut response), Ok(read) if response[..read].starts_with(b"HTTP/1.1 200") || response[..read].starts_with(b"HTTP/1.0 200"))
}

fn append_log_line(log_file: &Mutex<Option<File>>, prefix: &str, bytes: &[u8], readiness: &BackendReadiness) {
    let text = String::from_utf8_lossy(bytes);
    for line in text.lines() {
        readiness.push_log_line(line);
    }
    if let Ok(mut guard) = log_file.lock() {
        if let Some(file) = guard.as_mut() {
            let _ = writeln!(file, "[{prefix}] {}", text.trim_end());
            let _ = file.flush();
        }
    }
}

fn start_backend(app: &tauri::App, secrets: &SecretsManager) -> Result<BackendState, String> {
    let port = reserve_loopback_port()?;
    let token = Uuid::new_v4().to_string();
    let data_dir: PathBuf = app
        .path()
        .app_local_data_dir()
        .map_err(|error| error.to_string())?;
    let fernet_key = oauth_encryption_key().ok();
    let resource_dir: PathBuf = app
        .path()
        .resource_dir()
        .map_err(|error| error.to_string())?;
    std::fs::create_dir_all(&data_dir).map_err(|error| error.to_string())?;
    let tools_dir = data_dir.join("tools");
    let workspace_dir = data_dir.join("workspace");
    let user_skills = data_dir.join("agent-skills").join("custom");
    std::fs::create_dir_all(&tools_dir).map_err(|error| error.to_string())?;
    std::fs::create_dir_all(&workspace_dir).map_err(|error| error.to_string())?;
    std::fs::create_dir_all(&user_skills).map_err(|error| error.to_string())?;

    let log_path = data_dir.join("backend.log");
    let log_file = Arc::new(Mutex::new(File::create(&log_path).ok()));
    let readiness = Arc::new(BackendReadiness::new(log_path));

    let obscura_bin_name = if cfg!(windows) {
        "obscura.exe"
    } else {
        "obscura"
    };
    let bundled_obscura = resource_dir.join("obscura").join(obscura_bin_name);

    let inherited_safe_env = [
        "PATH",
        "HOME",
        "USERPROFILE",
        "SystemRoot",
        "WINDIR",
        "TEMP",
        "TMP",
        "XDG_RUNTIME_DIR",
        "DBUS_SESSION_BUS_ADDRESS",
        "PULSE_SERVER",
        "PIPEWIRE_REMOTE",
        "PIPEWIRE_RUNTIME_DIR",
        "ALSA_CONFIG_PATH",
        "DISPLAY",
        "WAYLAND_DISPLAY",
        "LANG",
        "LC_ALL",
    ]
    .into_iter()
    .filter_map(|key| std::env::var_os(key).map(|value| (key, value)));

    let command = app
        .shell()
        .sidecar("prismspace-backend")
        .map_err(|error| error.to_string())?
        .env_clear()
        .envs(inherited_safe_env)
        .env("HIVE_BIND_HOST", "127.0.0.1")
        .env("HIVE_PORT", port.to_string())
        .env("HIVE_DESKTOP_TOKEN", &token)
        .env("PRISM_DESKTOP_MODE", "1")
        .env(
            "GOOGLE_CLIENT_ID",
            option_env!("PRISM_GOOGLE_DESKTOP_CLIENT_ID").unwrap_or(""),
        )
        .env("GOOGLE_CLIENT_SECRET", "")
        .env(
            "GOOGLE_REDIRECT_URI",
            format!("http://127.0.0.1:{port}/api/auth/google/callback"),
        )
        .env(
            "PRISM_GITHUB_OAUTH_CLIENT_ID",
            option_env!("PRISM_GITHUB_OAUTH_CLIENT_ID").unwrap_or(""),
        )
        .env("PRISM_GITHUB_OAUTH_CLIENT_SECRET", "")
        .env("PRISM_DATA_DIR", &data_dir)
        .env("PRISM_RESOURCE_DIR", &resource_dir)
        .env("PRISM_MODEL_DIR", resource_dir.join("model"))
        .env("PRISM_SKILLS_DIR", resource_dir.join("agent-skills"))
        .env("PRISM_CUSTOM_SKILLS_DIR", user_skills)
        .env("PRISM_TOOLS_DIR", tools_dir)
        .env("PRISM_VOICE_MODELS_DIR", data_dir.join("voice-models"))
        .env("PRISM_ORPO_DB_PATH", data_dir.join(".orpo_memory.db"))
        .env(
            "PRISM_ORPO_PREF_JSONL",
            data_dir.join("runtime_preferences.jsonl"),
        )
        .env("PRISM_WORKSPACE_DIR", workspace_dir)
        .env("SQLITE_DB_PATH", data_dir.join("prismspace.db"))
        .env(
            "ALLOWED_ORIGINS",
            "tauri://localhost,http://tauri.localhost",
        );
    let command = if bundled_obscura.is_file() {
        command.env("PRISM_OBSCURA_BIN", &bundled_obscura)
    } else {
        command
    };
    let command = if let Some(key) = fernet_key {
        command.env("FERNET_KEY", key)
    } else {
        command
    };
    let command = command.envs(secrets.collect_runtime_env());
    let command = command.set_process_group(true).kill_on_drop(true);
    let (mut events, child) = command.spawn().map_err(|error| error.to_string())?;

    let monitor = app.handle().clone();
    let event_readiness = Arc::clone(&readiness);
    let event_log = Arc::clone(&log_file);
    tauri::async_runtime::spawn(async move {
        while let Some(event) = events.recv().await {
            match event {
                CommandEvent::Stdout(bytes) => {
                    append_log_line(&event_log, "stdout", &bytes, &event_readiness);
                }
                CommandEvent::Stderr(bytes) => {
                    append_log_line(&event_log, "stderr", &bytes, &event_readiness);
                }
                CommandEvent::Error(err) => {
                    append_log_line(&event_log, "error", err.as_bytes(), &event_readiness);
                    if let Ok(mut guard) = event_readiness.error.lock() {
                        if guard.is_none() {
                            *guard = Some(event_readiness.format_failure(&format!(
                                "Failed to run PrismSpace backend: {err}"
                            )));
                        }
                    }
                }
                CommandEvent::Terminated(payload) => {
                    if let Ok(mut guard) = event_readiness.exited_code.lock() {
                        *guard = Some(payload.code);
                    }
                    if !event_readiness.ready.load(Ordering::Acquire) {
                        if let Ok(mut guard) = event_readiness.error.lock() {
                            if guard.is_none() {
                                *guard = Some(event_readiness.format_failure(&format!(
                                    "The local PrismSpace backend exited before becoming ready (code {:?})",
                                    payload.code
                                )));
                            }
                        }
                    }
                    let _ = monitor.emit("prismspace-backend-exited", payload.code);
                    break;
                }
                _ => {}
            }
        }
    });

    let probe_handle = app.handle().clone();
    let probe_readiness = Arc::clone(&readiness);
    thread::spawn(move || {
        let deadline = Instant::now() + BACKEND_STARTUP_TIMEOUT;
        while Instant::now() < deadline {
            if probe_readiness
                .exited_code
                .lock()
                .ok()
                .is_some_and(|guard| guard.is_some())
            {
                return;
            }
            if health_check(port) {
                probe_readiness.ready.store(true, Ordering::Release);
                let _ = probe_handle.emit("prismspace-backend-ready", true);
                return;
            }
            thread::sleep(Duration::from_millis(150));
        }
        if !probe_readiness.ready.load(Ordering::Acquire) {
            if let Ok(mut guard) = probe_readiness.error.lock() {
                if guard.is_none() {
                    *guard = Some(
                        probe_readiness
                            .format_failure("The local PrismSpace backend did not become ready"),
                    );
                }
            }
            let _ = probe_handle.emit("prismspace-backend-exited", Option::<i32>::None);
        }
    });

    Ok(BackendState {
        endpoint: format!("http://127.0.0.1:{port}"),
        token,
        child: Mutex::new(Some(child)),
        readiness,
    })
}

fn parse_utc_iso_epoch(ts: &str) -> Option<u64> {
    let s = ts.trim();
    if s.len() < 19 {
        return None;
    }
    let y: i64 = s.get(0..4)?.parse().ok()?;
    let m: i64 = s.get(5..7)?.parse().ok()?;
    let d: i64 = s.get(8..10)?.parse().ok()?;
    let h: u64 = s.get(11..13)?.parse().ok()?;
    let min: u64 = s.get(14..16)?.parse().ok()?;
    let sec: u64 = s.get(17..19)?.parse().ok()?;
    if !(1..=12).contains(&m) || !(1..=31).contains(&d) {
        return None;
    }
    let y_adj = y - if m <= 2 { 1 } else { 0 };
    let era = if y_adj >= 0 { y_adj } else { y_adj - 399 } / 400;
    let yoe = (y_adj - era * 400) as u64;
    let doy = (153 * (if m > 2 { m - 3 } else { m + 9 }) as u64 + 2) / 5 + (d as u64) - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    let days = era * 146_097 + (doe as i64) - 719_468;
    if days < 0 {
        return None;
    }
    Some((days as u64) * 86_400 + h * 3_600 + min * 60 + sec)
}

fn should_run_scheduled_update_check(last_check: Option<&str>) -> bool {
    let Some(raw) = last_check else {
        return true;
    };
    let Some(prev) = parse_utc_iso_epoch(raw) else {
        return true;
    };
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    now.saturating_sub(prev) >= 86_400
}

pub fn run() {
    let builder = tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_process::init())
        .plugin(tauri_plugin_autostart::Builder::new().build())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .plugin(tauri_plugin_single_instance::init(|app, _, _| {
            prism_assistant::open_main_window(app);
        }))
        .on_menu_event(|app, event| {
            prism_assistant::handle_tray_menu_event(app, event.id().as_ref());
        })
        .invoke_handler(tauri::generate_handler![
            backend_config,
            backend_status,
            wait_for_backend_ready,
            open_auth_url,
            open_external_url,
            open_search_url,
            open_media_url,
            reveal_in_file_manager,
            get_app_meta,
            get_app_settings,
            update_app_settings,
            complete_onboarding,
            reset_onboarding,
            ai_provider_list_status,
            ai_provider_set_key,
            ai_provider_remove_key,
            ai_provider_test_key,
            get_startup_state,
            set_startup_enabled,
            check_for_app_update,
            download_app_update,
            install_downloaded_update,
            dismiss_update_version,
            prism_assistant::show_prism_assistant_cmd,
            prism_assistant::hide_prism_assistant_cmd,
            prism_assistant::resize_prism_assistant_cmd,
            prism_assistant::open_main_to_agent_cmd,
            prism_assistant::open_main_to_settings_cmd,
            prism_assistant::get_prism_shortcut_status
        ])
        .on_window_event(|window, event| {
            if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                let app = window.app_handle();
                if window.label() == "prism-assistant" {
                    api.prevent_close();
                    prism_assistant::hide_prism_assistant(app);
                    return;
                }
                if window.label() == "main" {
                    let prism_state = app.state::<prism_assistant::PrismAssistantState>();
                    let quitting = prism_state.quitting.load(Ordering::Acquire);
                    if !quitting {
                        let settings = app.state::<SettingsStore>().get();
                        let keep_in_tray = settings.background.run_in_background
                            || (settings.voice.enabled && settings.voice.wake_word_enabled);
                        if keep_in_tray {
                            api.prevent_close();
                            let _ = window.hide();
                        } else {
                            // Hidden prism-assistant window stays mounted, so exit explicitly
                            // rather than leaving a headless zombie process behind.
                            api.prevent_close();
                            prism_state.quitting.store(true, Ordering::Release);
                            prism_assistant::shutdown_prism_assistant(app);
                            shutdown_backend_for_update(app);
                            app.exit(0);
                        }
                    }
                }
            }
        })
        .setup(|app| {
            let data_dir = app
                .path()
                .app_local_data_dir()
                .unwrap_or_else(|_| PathBuf::from("."));
            let settings_store = SettingsStore::load_or_init(&data_dir);
            let secrets_manager = SecretsManager::new();
            let updater_state = UpdaterState::new();
            let initial_settings = settings_store.get();
            let prism_state = prism_assistant::PrismAssistantState::new(
                initial_settings.voice.global_shortcut.clone(),
                initial_settings.voice.enabled && initial_settings.voice.global_shortcut_enabled,
            );

            // Synchronize startup state cleanly with actual OS registration without mutating it.
            if let Ok(actual_startup) = app.autolaunch().is_enabled() {
                let configured_ids = secrets_manager.configured_provider_ids();
                let _ = settings_store.update(|s| {
                    s.startup.enabled = actual_startup;
                    s.providers.configured = configured_ids;
                });
            }

            let backend = match start_backend(app, &secrets_manager) {
                Ok(state) => state,
                Err(error) => {
                    eprintln!("PrismSpace backend failed to start: {error}");
                    let fallback_log = data_dir.join("backend.log");
                    BackendState {
                        endpoint: String::new(),
                        token: String::new(),
                        child: Mutex::new(None),
                        readiness: Arc::new(BackendReadiness::failed(fallback_log, error)),
                    }
                }
            };
            app.manage(settings_store);
            app.manage(secrets_manager);
            app.manage(updater_state);
            app.manage(prism_state);
            app.manage(backend);

            let initial_after_sync = app.state::<SettingsStore>().get();
            #[cfg(target_os = "linux")]
            for label in ["main", "prism-assistant"] {
                if let Some(win) = app.get_webview_window(label) {
                    let _ = win.with_webview(|webview| {
                        use webkit2gtk::{
                            glib::prelude::Cast, PermissionRequestExt, SettingsExt,
                            UserMediaPermissionRequest, UserMediaPermissionRequestExt, WebViewExt,
                        };
                        let wk = webview.inner();
                        if let Some(wk_settings) = WebViewExt::settings(&wk) {
                            wk_settings.set_enable_media_stream(true);
                            wk_settings.set_media_playback_requires_user_gesture(false);
                        }
                        wk.connect_permission_request(|_wv, req| {
                            if let Some(media) = req.downcast_ref::<UserMediaPermissionRequest>() {
                                if media.is_for_audio_device() {
                                    media.allow();
                                    return true;
                                }
                            }
                            false
                        });
                    });
                }
            }
            prism_assistant::setup_tray(app.handle(), &initial_after_sync);
            let _ = prism_assistant::apply_global_shortcut_on_main_thread(
                app.handle(),
                initial_after_sync.voice.global_shortcut.clone(),
                initial_after_sync.voice.enabled && initial_after_sync.voice.global_shortcut_enabled,
            );
            prism_assistant::start_global_hotkey_listener(app.handle().clone());
            prism_assistant::start_wake_event_bridge(app.handle().clone());

            // Non-blocking periodic background update checker (24h interval, respects auto_check)
            let update_handle = app.handle().clone();
            thread::spawn(move || {
                thread::sleep(Duration::from_secs(5));
                loop {
                    let should_check = {
                        let store = update_handle.state::<SettingsStore>();
                        let s = store.get();
                        s.updates.auto_check
                            && should_run_scheduled_update_check(s.updates.last_check.as_deref())
                    };
                    if should_check {
                        let _ = tauri::async_runtime::block_on(run_update_check(
                            &update_handle,
                            false,
                        ));
                    }
                    // Sleep in clean 1-hour increments with zero busy looping or Python involvement.
                    for _ in 0..24 {
                        thread::sleep(Duration::from_secs(3_600));
                    }
                }
            });

            Ok(())
        });

    builder
        .build(tauri::generate_context!())
        .expect("failed to build PrismSpace desktop runtime")
        .run(|app, event| {
            if let tauri::RunEvent::Exit = event {
                prism_assistant::shutdown_prism_assistant(app);
                shutdown_backend_for_update(app);
            }
        });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn update_schedule_respects_24h_cooldown() {
        assert!(should_run_scheduled_update_check(None));
        let now_iso = utc_timestamp_iso();
        assert!(!should_run_scheduled_update_check(Some(&now_iso)));
        assert!(should_run_scheduled_update_check(Some("2020-01-01T00:00:00Z")));
    }

    #[test]
    fn install_detection_returns_expected_arch_and_target() {
        let (install_type, target, _) = updater_service::detect_install_info();
        assert!(!install_type.is_empty());
        assert!(target.is_some());
    }

    #[test]
    fn search_and_laya_url_allowlists_enforce_https_and_expected_hosts() {
        let google = url::Url::parse("https://www.google.com/search?q=prismspace").unwrap();
        assert!(is_allowed_search_url(&google));

        let http_google = url::Url::parse("http://www.google.com/search?q=prismspace").unwrap();
        assert!(!is_allowed_search_url(&http_google));

        let untrusted = url::Url::parse("https://evil.example.com/?q=test").unwrap();
        assert!(!is_allowed_search_url(&untrusted));

        let laya_docs = url::Url::parse("https://nandhakishorm.github.io/laya/staged-adoption/").unwrap();
        assert!(is_allowed_external_url(&laya_docs));

        let laya_repo = url::Url::parse("https://github.com/NandhaKishorM/laya").unwrap();
        assert!(is_allowed_external_url(&laya_repo));

        let yt = url::Url::parse("https://www.youtube.com/watch?v=dQw4w9WgXcQ").unwrap();
        assert!(is_allowed_media_external_url(&yt));

        let loopback_media = url::Url::parse("https://127.0.0.1:8000/secret").unwrap();
        assert!(!is_allowed_media_external_url(&loopback_media));
    }
}
