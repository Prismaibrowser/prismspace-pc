use std::sync::{
    atomic::{AtomicBool, Ordering},
    Mutex,
};

use serde::Serialize;
use tauri::{AppHandle, Emitter, Manager};
use tauri_plugin_updater::{Update, UpdaterExt};

use crate::{
    secrets_manager::{loopback_get_json, loopback_post_json},
    settings_store::{utc_timestamp_iso, SettingsStore},
    BackendState,
};

pub const GITHUB_RELEASES_URL: &str = "https://github.com/Prismaibrowser/prismspace-pc/releases";

pub struct CachedUpdate {
    pub update: Update,
    pub verified_bytes: Option<Vec<u8>>,
}

pub struct UpdaterState {
    pub checking: AtomicBool,
    pub busy: AtomicBool,
    pub pending: Mutex<Option<CachedUpdate>>,
}

impl UpdaterState {
    pub fn new() -> Self {
        Self {
            checking: AtomicBool::new(false),
            busy: AtomicBool::new(false),
            pending: Mutex::new(None),
        }
    }
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct AppMetaInfo {
    pub version: String,
    pub product_name: String,
    pub os: String,
    pub arch: String,
    pub install_type: String,
    pub updater_target: Option<String>,
    pub supports_in_app_updates: bool,
    pub releases_url: String,
    pub settings_path: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct UpdateCheckResult {
    /// "available" | "up_to_date" | "unsupported" | "error" | "skipped"
    pub status: String,
    pub available: bool,
    pub current_version: String,
    pub version: Option<String>,
    pub date: Option<String>,
    pub body: Option<String>,
    pub target: Option<String>,
    pub release_url: String,
    pub checked_at: Option<String>,
    pub downloaded: bool,
    pub error: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct UpdateProgressEvent {
    pub phase: String,
    pub downloaded_bytes: u64,
    pub total_bytes: Option<u64>,
    pub percent: Option<u8>,
    pub version: String,
}

pub fn detect_install_info() -> (String, Option<String>, bool) {
    let base_target = tauri_plugin_updater::target();
    match tauri::utils::platform::bundle_type() {
        Some(bundle) => {
            let name = bundle.to_string();
            let specific_target = base_target.map(|base| format!("{base}-{name}"));
            let supported = matches!(name.as_str(), "deb" | "rpm" | "nsis");
            (name, specific_target, supported)
        }
        None => {
            #[cfg(target_os = "linux")]
            {
                let exe = std::env::current_exe().ok();
                let in_usr = exe
                    .as_ref()
                    .and_then(|p| p.to_str())
                    .is_some_and(|p| p.starts_with("/usr/"));
                if in_usr {
                    // Best-effort Linux system check if binary is under /usr without bundle metadata
                    if std::path::Path::new("/etc/fedora-release").exists()
                        || std::path::Path::new("/etc/redhat-release").exists()
                    {
                        return (
                            "rpm".to_string(),
                            base_target.map(|b| format!("{b}-rpm")),
                            true,
                        );
                    }
                    if std::path::Path::new("/var/lib/dpkg/status").exists() {
                        return (
                            "deb".to_string(),
                            base_target.map(|b| format!("{b}-deb")),
                            true,
                        );
                    }
                }
            }
            ("development".to_string(), base_target, false)
        }
    }
}

pub fn current_app_meta(app: &AppHandle, settings_path: &str) -> AppMetaInfo {
    let pkg = app.package_info();
    let (install_type, updater_target, supports_in_app_updates) = detect_install_info();
    AppMetaInfo {
        version: pkg.version.to_string(),
        product_name: pkg.name.clone(),
        os: std::env::consts::OS.to_string(),
        arch: std::env::consts::ARCH.to_string(),
        install_type,
        updater_target,
        supports_in_app_updates,
        releases_url: GITHUB_RELEASES_URL.to_string(),
        settings_path: settings_path.to_string(),
    }
}

pub async fn run_update_check(
    app: &AppHandle,
    manual: bool,
) -> Result<UpdateCheckResult, String> {
    let settings_store = app.state::<SettingsStore>();
    let updater_state = app.state::<UpdaterState>();
    let current_version = app.package_info().version.to_string();

    if updater_state.busy.load(Ordering::Acquire) {
        return Err("An update download or installation is already in progress.".to_string());
    }
    if updater_state
        .checking
        .compare_exchange(false, true, Ordering::AcqRel, Ordering::Acquire)
        .is_err()
    {
        return Ok(UpdateCheckResult {
            status: "skipped".to_string(),
            available: false,
            current_version,
            version: None,
            date: None,
            body: None,
            target: None,
            release_url: GITHUB_RELEASES_URL.to_string(),
            checked_at: settings_store.get().updates.last_check,
            downloaded: false,
            error: None,
        });
    }

    let result = perform_check_inner(app, &settings_store, &updater_state, manual).await;
    updater_state.checking.store(false, Ordering::Release);
    result
}

async fn perform_check_inner(
    app: &AppHandle,
    settings_store: &SettingsStore,
    updater_state: &UpdaterState,
    manual: bool,
) -> Result<UpdateCheckResult, String> {
    let current_version = app.package_info().version.to_string();
    let (_, _, supports_in_app) = detect_install_info();
    if !supports_in_app {
        let checked_at = settings_store.get().updates.last_check;
        return Ok(UpdateCheckResult {
            status: "unsupported".to_string(),
            available: false,
            current_version,
            version: None,
            date: None,
            body: None,
            target: None,
            release_url: GITHUB_RELEASES_URL.to_string(),
            checked_at,
            downloaded: false,
            error: if manual {
                Some(
                    "In-app signed updates require a packaged installer (Windows NSIS, Debian .deb, or Fedora .rpm)."
                        .to_string(),
                )
            } else {
                None
            },
        });
    }

    if !manual && !settings_store.get().updates.auto_check {
        return Ok(UpdateCheckResult {
            status: "skipped".to_string(),
            available: false,
            current_version,
            version: None,
            date: None,
            body: None,
            target: None,
            release_url: GITHUB_RELEASES_URL.to_string(),
            checked_at: settings_store.get().updates.last_check,
            downloaded: false,
            error: None,
        });
    }

    let updater = match app.updater() {
        Ok(u) => u,
        Err(err) => {
            return Ok(UpdateCheckResult {
                status: "error".to_string(),
                available: false,
                current_version,
                version: None,
                date: None,
                body: None,
                target: None,
                release_url: GITHUB_RELEASES_URL.to_string(),
                checked_at: settings_store.get().updates.last_check,
                downloaded: false,
                error: Some(format!("Updater initialization failed: {err}")),
            });
        }
    };

    match updater.check().await {
        Ok(Some(update)) => {
            let now = utc_timestamp_iso();
            let _ = settings_store.update(|s| {
                s.updates.last_check = Some(now.clone());
            });
            let ver = update.version.clone();
            let date_str = update.date.map(|d| d.to_string());
            let body = update.body.clone();
            let target = update.target.clone();
            let release_url = format!("{GITHUB_RELEASES_URL}/tag/v{ver}");

            let mut already_downloaded = false;
            if let Ok(mut guard) = updater_state.pending.lock() {
                if let Some(existing) = guard.as_ref() {
                    if existing.update.version == ver && existing.verified_bytes.is_some() {
                        already_downloaded = true;
                    } else {
                        *guard = Some(CachedUpdate {
                            update,
                            verified_bytes: None,
                        });
                    }
                } else {
                    *guard = Some(CachedUpdate {
                        update,
                        verified_bytes: None,
                    });
                }
            }

            let payload = UpdateCheckResult {
                status: "available".to_string(),
                available: true,
                current_version,
                version: Some(ver),
                date: date_str,
                body,
                target: Some(target),
                release_url,
                checked_at: Some(now),
                downloaded: already_downloaded,
                error: None,
            };
            let _ = app.emit("prismspace-update-status", &payload);
            Ok(payload)
        }
        Ok(None) => {
            let now = utc_timestamp_iso();
            let _ = settings_store.update(|s| {
                s.updates.last_check = Some(now.clone());
            });
            if let Ok(mut guard) = updater_state.pending.lock() {
                *guard = None;
            }
            let payload = UpdateCheckResult {
                status: "up_to_date".to_string(),
                available: false,
                current_version,
                version: None,
                date: None,
                body: None,
                target: None,
                release_url: GITHUB_RELEASES_URL.to_string(),
                checked_at: Some(now),
                downloaded: false,
                error: None,
            };
            let _ = app.emit("prismspace-update-status", &payload);
            Ok(payload)
        }
        Err(err) => {
            let payload = UpdateCheckResult {
                status: "error".to_string(),
                available: false,
                current_version,
                version: None,
                date: None,
                body: None,
                target: None,
                release_url: GITHUB_RELEASES_URL.to_string(),
                checked_at: settings_store.get().updates.last_check,
                downloaded: false,
                error: Some(format!("Could not check GitHub Releases for updates: {err}")),
            };
            if manual {
                let _ = app.emit("prismspace-update-status", &payload);
            }
            Ok(payload)
        }
    }
}

pub async fn download_pending_update(app: &AppHandle) -> Result<UpdateCheckResult, String> {
    let updater_state = app.state::<UpdaterState>();
    let settings_store = app.state::<SettingsStore>();
    if updater_state
        .busy
        .compare_exchange(false, true, Ordering::AcqRel, Ordering::Acquire)
        .is_err()
    {
        return Err("An update operation is already in progress.".to_string());
    }

    let res = download_pending_inner(app, &updater_state, &settings_store).await;
    updater_state.busy.store(false, Ordering::Release);
    res
}

async fn download_pending_inner(
    app: &AppHandle,
    updater_state: &UpdaterState,
    settings_store: &SettingsStore,
) -> Result<UpdateCheckResult, String> {
    let update = {
        let guard = updater_state
            .pending
            .lock()
            .map_err(|_| "Updater state lock poisoned".to_string())?;
        guard
            .as_ref()
            .map(|c| c.update.clone())
            .ok_or_else(|| "No pending update metadata found. Check for updates first.".to_string())?
    };

    let ver = update.version.clone();
    let date_str = update.date.map(|d| d.to_string());
    let body = update.body.clone();
    let target = update.target.clone();
    let release_url = format!("{GITHUB_RELEASES_URL}/tag/v{ver}");
    let current_version = app.package_info().version.to_string();

    let mut downloaded_total: u64 = 0;
    let emit_handle = app.clone();
    let ver_progress = ver.clone();
    let _ = emit_handle.emit(
        "prismspace-update-progress",
        UpdateProgressEvent {
            phase: "downloading".to_string(),
            downloaded_bytes: 0,
            total_bytes: None,
            percent: Some(0),
            version: ver_progress.clone(),
        },
    );

    let app_for_finish = app.clone();
    let ver_finish = ver.clone();
    let bytes = update
        .download(
            move |chunk_len, content_length| {
                downloaded_total += chunk_len as u64;
                let percent = content_length.and_then(|total| {
                    if total > 0 {
                        Some(((downloaded_total.saturating_mul(100)) / total).min(100) as u8)
                    } else {
                        None
                    }
                });
                let _ = emit_handle.emit(
                    "prismspace-update-progress",
                    UpdateProgressEvent {
                        phase: "downloading".to_string(),
                        downloaded_bytes: downloaded_total,
                        total_bytes: content_length,
                        percent,
                        version: ver_progress.clone(),
                    },
                );
            },
            move || {
                let _ = app_for_finish.emit(
                    "prismspace-update-progress",
                    UpdateProgressEvent {
                        phase: "verifying".to_string(),
                        downloaded_bytes: downloaded_total,
                        total_bytes: Some(downloaded_total),
                        percent: Some(100),
                        version: ver_finish.clone(),
                    },
                );
            },
        )
        .await
        .map_err(|err| format!("Update download or signature verification failed: {err}"))?;

    if let Ok(mut guard) = updater_state.pending.lock() {
        *guard = Some(CachedUpdate {
            update,
            verified_bytes: Some(bytes),
        });
    }

    let _ = app.emit(
        "prismspace-update-progress",
        UpdateProgressEvent {
            phase: "ready".to_string(),
            downloaded_bytes: downloaded_total,
            total_bytes: Some(downloaded_total),
            percent: Some(100),
            version: ver.clone(),
        },
    );

    Ok(UpdateCheckResult {
        status: "available".to_string(),
        available: true,
        current_version,
        version: Some(ver),
        date: date_str,
        body,
        target: Some(target),
        release_url,
        checked_at: settings_store.get().updates.last_check,
        downloaded: true,
        error: None,
    })
}

pub fn count_active_workflows(backend: &BackendState) -> usize {
    if backend.endpoint.is_empty() {
        return 0;
    }
    let Ok((status, body)) = loopback_get_json(
        &backend.endpoint,
        &backend.token,
        "/api/agents",
        std::time::Duration::from_secs(2),
    ) else {
        return 0;
    };
    if status != 200 {
        return 0;
    }
    let Ok(val) = serde_json::from_str::<serde_json::Value>(&body) else {
        return 0;
    };
    val.as_array()
        .map(|items| {
            items
                .iter()
                .filter(|item| {
                    matches!(
                        item.get("status").and_then(|s| s.as_str()),
                        Some("initialising" | "planning" | "running")
                    )
                })
                .count()
        })
        .unwrap_or(0)
}

pub fn shutdown_backend_for_update(app: &AppHandle) {
    if let Some(backend) = app.try_state::<BackendState>() {
        if !backend.endpoint.is_empty() {
            let _ = loopback_post_json(
                &backend.endpoint,
                &backend.token,
                "/api/system/prepare-update",
                "{}",
                std::time::Duration::from_secs(5),
            );
        }
        if let Ok(mut guard) = backend.child.lock() {
            if let Some(child) = guard.take() {
                let _ = child.kill();
            }
        }
    }
}

pub async fn install_ready_update(
    app: &AppHandle,
    force_stop_active_runs: bool,
) -> Result<(), String> {
    let updater_state = app.state::<UpdaterState>();
    if updater_state
        .busy
        .compare_exchange(false, true, Ordering::AcqRel, Ordering::Acquire)
        .is_err()
    {
        return Err("An update operation is already in progress.".to_string());
    }

    let install_res = install_ready_inner(app, &updater_state, force_stop_active_runs).await;
    if install_res.is_err() {
        updater_state.busy.store(false, Ordering::Release);
    }
    install_res
}

async fn install_ready_inner(
    app: &AppHandle,
    updater_state: &UpdaterState,
    force_stop_active_runs: bool,
) -> Result<(), String> {
    if !force_stop_active_runs {
        if let Some(backend) = app.try_state::<BackendState>() {
            let active = count_active_workflows(&backend);
            if active > 0 {
                return Err(format!(
                    "ACTIVE_WORKFLOWS:{active}:There are {active} active AI workflows running. Finish or confirm stopping them before installing the update."
                ));
            }
        }
    }

    let (update, bytes) = {
        let mut guard = updater_state
            .pending
            .lock()
            .map_err(|_| "Updater state lock poisoned".to_string())?;
        let cached = guard
            .take()
            .ok_or_else(|| "No downloaded update is ready to install.".to_string())?;
        let Some(bytes) = cached.verified_bytes else {
            let u = cached.update;
            *guard = Some(CachedUpdate {
                update: u,
                verified_bytes: None,
            });
            return Err("The update has not been downloaded and verified yet.".to_string());
        };
        (cached.update, bytes)
    };

    // Re-verify cryptographic signature cleanly before stopping services or installing
    update
        .verify(&bytes)
        .map_err(|err| format!("Refusing unverified update artifact: {err}"))?;

    let ver = update.version.clone();
    let _ = app.emit(
        "prismspace-update-progress",
        UpdateProgressEvent {
            phase: "installing".to_string(),
            downloaded_bytes: bytes.len() as u64,
            total_bytes: Some(bytes.len() as u64),
            percent: Some(100),
            version: ver,
        },
    );

    // Flush SQLite checkpoints, close Obscura & stop Python sidecar cleanly
    shutdown_backend_for_update(app);

    let app_clone = app.clone();
    tauri::async_runtime::spawn_blocking(move || {
        update
            .install(bytes)
            .map_err(|err| format!("Update installation failed: {err}"))
    })
    .await
    .map_err(|err| format!("Update installer task panicked: {err}"))??;

    // On Linux DEB/RPM, update.install() finishes cleanly after package manager install and requires relaunch.
    #[cfg(not(windows))]
    {
        app_clone.restart();
    }

    #[cfg(windows)]
    {
        let _ = app_clone;
        Ok(())
    }
}
