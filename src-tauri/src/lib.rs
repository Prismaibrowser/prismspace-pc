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
    time::{Duration, Instant},
};

use tauri::{Emitter, Manager, State};
use tauri_plugin_shell::{
    process::{CommandChild, CommandEvent},
    ShellExt,
};
use uuid::Uuid;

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

struct BackendState {
    endpoint: String,
    token: String,
    child: Mutex<Option<CommandChild>>,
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

fn start_backend(app: &tauri::App) -> Result<BackendState, String> {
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

pub fn run() {
    let builder = tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_single_instance::init(|app, _, _| {
            if let Some(window) = app.get_webview_window("main") {
                let _ = window.show();
                let _ = window.set_focus();
            }
        }))
        .invoke_handler(tauri::generate_handler![
            backend_config,
            backend_status,
            wait_for_backend_ready,
            open_auth_url
        ])
        .setup(|app| {
            let backend = match start_backend(app) {
                Ok(state) => state,
                Err(error) => {
                    eprintln!("PrismSpace backend failed to start: {error}");
                    let fallback_log = app
                        .path()
                        .app_local_data_dir()
                        .unwrap_or_else(|_| PathBuf::from("."))
                        .join("backend.log");
                    BackendState {
                        endpoint: String::new(),
                        token: String::new(),
                        child: Mutex::new(None),
                        readiness: Arc::new(BackendReadiness::failed(fallback_log, error)),
                    }
                }
            };
            app.manage(backend);
            Ok(())
        });

    builder
        .build(tauri::generate_context!())
        .expect("failed to build PrismSpace desktop runtime")
        .run(|app, event| {
            if let tauri::RunEvent::Exit = event {
                if let Some(state) = app.try_state::<BackendState>() {
                    if let Ok(mut child) = state.child.lock() {
                        if let Some(child) = child.take() {
                            let _ = child.kill();
                        }
                    }
                }
            }
        });
}
