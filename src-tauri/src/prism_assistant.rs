use std::{
    cell::RefCell,
    io::{BufRead, BufReader, Write},
    net::{SocketAddr, TcpStream},
    str::FromStr,
    sync::{
        atomic::{AtomicBool, Ordering},
        Mutex,
    },
    thread,
    time::Duration,
};

use global_hotkey::{hotkey::HotKey, GlobalHotKeyEvent, GlobalHotKeyManager, HotKeyState};
use serde::Serialize;
use tauri::{AppHandle, Emitter, LogicalPosition, LogicalSize, Manager, Position, Size};
use tray_icon::{
    menu::{Menu, MenuEvent, MenuItem, PredefinedMenuItem},
    Icon as TrayNativeIcon, MouseButton, MouseButtonState, TrayIcon, TrayIconBuilder,
    TrayIconEvent,
};

use crate::{
    secrets_manager::loopback_post_json,
    settings_store::{AppSettings, SettingsStore},
    updater_service::shutdown_backend_for_update,
    BackendState,
};

const TRAY_ID: &str = "prism-tray";

thread_local! {
    static MAIN_HOTKEY_MANAGER: RefCell<Option<GlobalHotKeyManager>> = const { RefCell::new(None) };
    static REGISTERED_HOTKEY: RefCell<Option<(u32, HotKey)>> = const { RefCell::new(None) };
    static MAIN_TRAY_ICON: RefCell<Option<TrayIcon>> = const { RefCell::new(None) };
    static MAIN_TOGGLE_WAKE_ITEM: RefCell<Option<MenuItem>> = const { RefCell::new(None) };
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct GlobalShortcutStatus {
    pub supported: bool,
    pub registered: bool,
    pub shortcut: String,
    pub enabled: bool,
    pub platform_note: Option<String>,
    pub error: Option<String>,
}

pub struct PrismAssistantState {
    pub quitting: AtomicBool,
    pub shortcut_status: Mutex<GlobalShortcutStatus>,
}

impl PrismAssistantState {
    pub fn new(initial_shortcut: String, initial_enabled: bool) -> Self {
        Self {
            quitting: AtomicBool::new(false),
            shortcut_status: Mutex::new(GlobalShortcutStatus {
                supported: true,
                registered: false,
                shortcut: initial_shortcut,
                enabled: initial_enabled,
                platform_note: detect_shortcut_platform_note(),
                error: None,
            }),
        }
    }
}

fn detect_shortcut_platform_note() -> Option<String> {
    #[cfg(target_os = "linux")]
    {
        let session_type = std::env::var("XDG_SESSION_TYPE")
            .unwrap_or_default()
            .to_lowercase();
        let has_display = std::env::var("DISPLAY")
            .map(|v| !v.trim().is_empty())
            .unwrap_or(false);
        if session_type == "wayland" && !has_display {
            return Some(
                "Wayland session detected without XWayland DISPLAY; global shortcuts are unsupported by native Wayland. Use the 'Prism' wake word, system tray menu, or in-app shortcut."
                    .to_string(),
            );
        }
        if session_type == "wayland" {
            return Some(
                "Wayland session detected: global shortcuts only work for XWayland windows on some compositors. Use the 'Prism' wake word or system tray menu if the shortcut does not fire globally."
                    .to_string(),
            );
        }
    }
    None
}

fn normalize_shortcut_for_hotkey(raw: &str) -> String {
    let replacement = if cfg!(target_os = "macos") {
        "Super"
    } else {
        "Ctrl"
    };
    raw.replace("CommandOrControl", replacement)
        .replace("CmdOrCtrl", replacement)
}

pub fn position_assistant_window(window: &tauri::WebviewWindow) {
    let monitor = window
        .current_monitor()
        .ok()
        .flatten()
        .or_else(|| window.primary_monitor().ok().flatten());
    let Some(monitor) = monitor else {
        let _ = window.center();
        return;
    };

    let scale = monitor.scale_factor().max(1.0);
    let work = monitor.work_area();
    let area_x = (work.position.x as f64) / scale;
    let area_y = (work.position.y as f64) / scale;
    let area_w = (work.size.width as f64) / scale;
    let area_h = (work.size.height as f64) / scale;

    let win_size = window
        .outer_size()
        .map(|s| ((s.width as f64) / scale, (s.height as f64) / scale))
        .unwrap_or((460.0, 540.0));

    let x = area_x + ((area_w - win_size.0).max(0.0) / 2.0);
    let y = (area_y + 42.0).min(area_y + (area_h - win_size.1).max(0.0));

    let _ = window.set_position(Position::Logical(LogicalPosition::new(x, y)));
}

pub fn show_prism_assistant(app: &AppHandle, trigger: &str) {
    if let Some(win) = app.get_webview_window("prism-assistant") {
        position_assistant_window(&win);
        let _ = win.set_always_on_top(true);
        let _ = win.show();
        let _ = win.unminimize();
        let _ = win.set_focus();
        let _ = win.emit(
            "prism:assistant-activated",
            serde_json::json!({ "trigger": trigger }),
        );
    } else if let Some(main_win) = app.get_webview_window("main") {
        let _ = main_win.show();
        let _ = main_win.set_focus();
        let _ = main_win.emit(
            "prism:assistant-activated",
            serde_json::json!({ "trigger": trigger }),
        );
    }
}

pub fn hide_prism_assistant(app: &AppHandle) {
    if let Some(win) = app.get_webview_window("prism-assistant") {
        let _ = win.emit("prism:assistant-deactivated", serde_json::json!({}));
        let _ = win.hide();
    }
}

pub fn toggle_prism_assistant(app: &AppHandle, trigger: &str) {
    if let Some(win) = app.get_webview_window("prism-assistant") {
        if win.is_visible().unwrap_or(false) {
            hide_prism_assistant(app);
            return;
        }
    }
    show_prism_assistant(app, trigger);
}

fn show_and_focus_main_window(app: &AppHandle) {
    let win = if let Some(existing) = app.get_webview_window("main") {
        existing
    } else if let Some(cfg) = app.config().app.windows.iter().find(|w| w.label == "main") {
        match tauri::WebviewWindowBuilder::from_config(app, cfg).and_then(|b| b.build()) {
            Ok(rebuilt) => rebuilt,
            Err(_) => return,
        }
    } else {
        return;
    };
    let _ = win.set_skip_taskbar(false);
    let _ = win.unminimize();
    let _ = win.show();
    // Bounce always-on-top briefly so Windows 11 brings an idle/tray window cleanly to foreground
    let _ = win.set_always_on_top(true);
    let _ = win.set_focus();
    let _ = win.set_always_on_top(false);
}

pub fn open_main_window(app: &AppHandle) {
    let handle = app.clone();
    let _ = app.run_on_main_thread(move || {
        show_and_focus_main_window(&handle);
    });
}

pub fn handle_tray_menu_event(app: &AppHandle, menu_id: &str) {
    match menu_id {
        "ask-prism" => show_prism_assistant(app, "tray"),
        "open-main" => show_and_focus_main_window(app),
        "toggle-wake" => {
            let store = app.state::<SettingsStore>();
            let updated = store.update(|s| {
                let next = !(s.voice.enabled && s.voice.wake_word_enabled);
                if next {
                    s.voice.enabled = true;
                    s.voice.wake_word_enabled = true;
                } else {
                    s.voice.wake_word_enabled = false;
                }
            });
            if let Ok(next_settings) = updated {
                update_tray_indicator(app, &next_settings, None);
                sync_wake_word_async(app.clone(), next_settings.clone());
                let _ = app.emit("prism:settings-updated", next_settings);
            }
        }
        "voice-settings" => open_main_to_settings(app, "voice"),
        "quit" => {
            app.state::<PrismAssistantState>()
                .quitting
                .store(true, Ordering::Release);
            shutdown_prism_assistant(app);
            shutdown_backend_for_update(app);
            app.exit(0);
        }
        _ => {}
    }
}

pub fn open_main_to_agent(app: &AppHandle, payload: serde_json::Value) {
    let handle = app.clone();
    let _ = app.run_on_main_thread(move || {
        hide_prism_assistant(&handle);
        show_and_focus_main_window(&handle);
        if let Some(win) = handle.get_webview_window("main") {
            let _ = win.emit("prism:navigate-agent", payload);
        }
    });
}

pub fn open_main_to_settings(app: &AppHandle, section: &str) {
    let handle = app.clone();
    let sec = section.to_string();
    let _ = app.run_on_main_thread(move || {
        hide_prism_assistant(&handle);
        show_and_focus_main_window(&handle);
        if let Some(win) = handle.get_webview_window("main") {
            let _ = win.emit(
                "prism:open-settings-native",
                serde_json::json!({ "section": sec }),
            );
        }
    });
}

pub fn resize_prism_assistant(app: &AppHandle, width: f64, height: f64) {
    if let Some(win) = app.get_webview_window("prism-assistant") {
        let w = width.clamp(380.0, 620.0);
        let h = height.clamp(240.0, 740.0);
        let _ = win.set_size(Size::Logical(LogicalSize::new(w, h)));
        position_assistant_window(&win);
    }
}

pub fn update_tray_indicator(app: &AppHandle, settings: &AppSettings, wake_state: Option<&str>) {
    let wake_active = settings.voice.enabled && settings.voice.wake_word_enabled;
    let tooltip = match (wake_active, wake_state) {
        (true, Some("listening")) => format!(
            "PrismSpace — Listening for \"{}\"",
            settings.voice.wake_phrase
        ),
        (true, Some("suppressed")) => "PrismSpace — Prism active".to_string(),
        (true, Some("error")) => "PrismSpace — Wake-word microphone unavailable".to_string(),
        (true, _) => format!(
            "PrismSpace — Wake word \"{}\" enabled",
            settings.voice.wake_phrase
        ),
        (false, _) => "PrismSpace".to_string(),
    };
    let label = if wake_active {
        format!("Disable Wake Word (\"{}\")", settings.voice.wake_phrase)
    } else {
        format!("Enable Wake Word (\"{}\")", settings.voice.wake_phrase)
    };

    let _ = app.run_on_main_thread(move || {
        MAIN_TRAY_ICON.with(|cell| {
            if let Some(tray) = cell.borrow().as_ref() {
                let _ = tray.set_tooltip(Some(&tooltip));
            }
        });
        MAIN_TOGGLE_WAKE_ITEM.with(|cell| {
            if let Some(item) = cell.borrow().as_ref() {
                item.set_text(label);
            }
        });
    });
}

pub fn setup_tray(app: &AppHandle, initial_settings: &AppSettings) {
    let wake_active = initial_settings.voice.enabled && initial_settings.voice.wake_word_enabled;
    let toggle_label = if wake_active {
        format!("Disable Wake Word (\"{}\")", initial_settings.voice.wake_phrase)
    } else {
        format!("Enable Wake Word (\"{}\")", initial_settings.voice.wake_phrase)
    };

    let ask_item = MenuItem::with_id("ask-prism", "Ask Prism", true, None);
    let open_item = MenuItem::with_id("open-main", "Open PrismSpace", true, None);
    let toggle_wake_item = MenuItem::with_id("toggle-wake", toggle_label, true, None);
    let settings_item = MenuItem::with_id("voice-settings", "Voice & Prism Settings…", true, None);
    let sep = PredefinedMenuItem::separator();
    let quit_item = MenuItem::with_id("quit", "Quit PrismSpace", true, None);

    let Ok(menu) = Menu::with_items(&[
        &ask_item,
        &open_item,
        &toggle_wake_item,
        &settings_item,
        &sep,
        &quit_item,
    ]) else {
        return;
    };

    let mut builder = TrayIconBuilder::new()
        .with_id(TRAY_ID)
        .with_menu(Box::new(menu))
        .with_menu_on_left_click(false)
        .with_tooltip("PrismSpace");

    if let Some(icon) = app.default_window_icon() {
        if let Ok(tray_icon) = TrayNativeIcon::from_rgba(
            icon.rgba().to_vec(),
            icon.width(),
            icon.height(),
        ) {
            builder = builder.with_icon(tray_icon);
        }
    }

    match builder.build() {
        Ok(icon) => {
            MAIN_TRAY_ICON.with(|cell| *cell.borrow_mut() = Some(icon));
            MAIN_TOGGLE_WAKE_ITEM.with(|cell| *cell.borrow_mut() = Some(toggle_wake_item));
            update_tray_indicator(app, initial_settings, None);

            let menu_app = app.clone();
            let menu_rx = MenuEvent::receiver().clone();
            thread::spawn(move || {
                while let Ok(event) = menu_rx.recv() {
                    if menu_app
                        .state::<PrismAssistantState>()
                        .quitting
                        .load(Ordering::Acquire)
                    {
                        break;
                    }
                    let id = event.id().as_ref().to_string();
                    let handle = menu_app.clone();
                    let _ = menu_app.run_on_main_thread(move || {
                        handle_tray_menu_event(&handle, &id);
                    });
                }
            });

            let tray_app = app.clone();
            let tray_rx = TrayIconEvent::receiver().clone();
            thread::spawn(move || {
                while let Ok(event) = tray_rx.recv() {
                    if tray_app
                        .state::<PrismAssistantState>()
                        .quitting
                        .load(Ordering::Acquire)
                    {
                        break;
                    }
                    match event {
                        TrayIconEvent::Click {
                            button: MouseButton::Left,
                            button_state: MouseButtonState::Up,
                            ..
                        }
                        | TrayIconEvent::DoubleClick {
                            button: MouseButton::Left,
                            ..
                        } => {
                            let handle = tray_app.clone();
                            let _ = tray_app.run_on_main_thread(move || {
                                let main_hidden_or_min = handle
                                    .get_webview_window("main")
                                    .map(|w| !w.is_visible().unwrap_or(false) || w.is_minimized().unwrap_or(false))
                                    .unwrap_or(true);
                                if main_hidden_or_min {
                                    show_and_focus_main_window(&handle);
                                } else {
                                    let store = handle.state::<SettingsStore>();
                                    if store.get().voice.enabled {
                                        toggle_prism_assistant(&handle, "tray");
                                    } else {
                                        show_and_focus_main_window(&handle);
                                    }
                                }
                            });
                        }
                        _ => {}
                    }
                }
            });
        }
        Err(err) => {
            eprintln!("PrismSpace tray icon could not be created (continuing without tray): {err}");
        }
    }
}

pub fn apply_global_shortcut_on_main_thread(
    app: &AppHandle,
    shortcut: String,
    enabled: bool,
) -> GlobalShortcutStatus {
    let platform_note = detect_shortcut_platform_note();
    let trimmed = if shortcut.trim().is_empty() {
        "CommandOrControl+Shift+Space".to_string()
    } else {
        shortcut.trim().to_string()
    };

    #[cfg(target_os = "linux")]
    {
        let session_type = std::env::var("XDG_SESSION_TYPE")
            .unwrap_or_default()
            .to_lowercase();
        let has_display = std::env::var("DISPLAY")
            .map(|v| !v.trim().is_empty())
            .unwrap_or(false);
        if session_type == "wayland" && !has_display {
            let st = GlobalShortcutStatus {
                supported: false,
                registered: false,
                shortcut: trimmed,
                enabled,
                platform_note,
                error: Some(
                    "Global keyboard shortcuts are unavailable on native Wayland without X11/XWayland."
                        .to_string(),
                ),
            };
            if let Ok(mut guard) = app.state::<PrismAssistantState>().shortcut_status.lock() {
                *guard = st.clone();
            }
            return st;
        }
    }

    let mut result = GlobalShortcutStatus {
        supported: true,
        registered: false,
        shortcut: trimmed.clone(),
        enabled,
        platform_note: platform_note.clone(),
        error: None,
    };

    MAIN_HOTKEY_MANAGER.with(|mgr_cell| {
        if mgr_cell.borrow().is_none() {
            match GlobalHotKeyManager::new() {
                Ok(mgr) => *mgr_cell.borrow_mut() = Some(mgr),
                Err(err) => {
                    result.supported = false;
                    result.error = Some(format!("Global shortcut manager unavailable: {err}"));
                }
            }
        }

        let mgr_ref = mgr_cell.borrow();
        let Some(mgr) = mgr_ref.as_ref() else {
            return;
        };

        REGISTERED_HOTKEY.with(|reg_cell| {
            if let Some((_, prev_hk)) = reg_cell.borrow_mut().take() {
                let _ = mgr.unregister(prev_hk);
            }
            if !enabled {
                return;
            }
            let normalized = normalize_shortcut_for_hotkey(&trimmed);
            match HotKey::from_str(&normalized) {
                Ok(hk) => match mgr.register(hk) {
                    Ok(()) => {
                        let id = hk.id();
                        *reg_cell.borrow_mut() = Some((id, hk));
                        result.registered = true;
                    }
                    Err(err) => {
                        result.error = Some(format!("Could not register global shortcut '{trimmed}': {err}"));
                    }
                },
                Err(err) => {
                    result.error = Some(format!("Invalid shortcut '{trimmed}': {err}"));
                }
            }
        });
    });

    if let Ok(mut guard) = app.state::<PrismAssistantState>().shortcut_status.lock() {
        *guard = result.clone();
    }
    result
}

pub fn refresh_global_shortcut(app: &AppHandle, shortcut: String, enabled: bool) {
    let handle = app.clone();
    let _ = app.run_on_main_thread(move || {
        let status = apply_global_shortcut_on_main_thread(&handle, shortcut, enabled);
        let _ = handle.emit("prism:shortcut-status", status);
    });
}

pub fn start_global_hotkey_listener(app: AppHandle) {
    let receiver = GlobalHotKeyEvent::receiver().clone();
    thread::spawn(move || {
        while let Ok(event) = receiver.recv() {
            if app.state::<PrismAssistantState>().quitting.load(Ordering::Acquire) {
                break;
            }
            if event.state == HotKeyState::Pressed {
                let handle = app.clone();
                let _ = app.run_on_main_thread(move || {
                    let is_registered = REGISTERED_HOTKEY.with(|reg| {
                        reg.borrow()
                            .as_ref()
                            .is_some_and(|(id, _)| *id == event.id)
                    });
                    if is_registered {
                        toggle_prism_assistant(&handle, "shortcut");
                    }
                });
            }
        }
    });
}

pub fn sync_wake_word_async(app: AppHandle, settings: AppSettings) {
    thread::spawn(move || {
        let backend = app.state::<BackendState>();
        if backend.endpoint.is_empty() {
            return;
        }
        if settings.voice.enabled && settings.voice.wake_word_enabled {
            let payload = serde_json::json!({
                "phrase": settings.voice.wake_phrase,
                "model_id": settings.voice.wake_word_model,
                "sensitivity": settings.voice.wake_word_sensitivity,
                "device_id": settings.voice.mic_device_id,
                "model_dir": settings.voice.model_dir,
            });
            match loopback_post_json(
                &backend.endpoint,
                &backend.token,
                "/api/voice/wake/start",
                &payload.to_string(),
                Duration::from_secs(6),
            ) {
                Ok((status, body)) if (200..300).contains(&status) => {
                    if let Ok(val) = serde_json::from_str::<serde_json::Value>(&body) {
                        let wake_state = val.get("state").and_then(|v| v.as_str());
                        update_tray_indicator(&app, &settings, wake_state);
                        let _ = app.emit("prism:wake-status", val);
                    }
                }
                Ok((_status, body)) => {
                    let msg = serde_json::from_str::<serde_json::Value>(&body)
                        .ok()
                        .and_then(|v| {
                            v.get("detail")
                                .and_then(|d| d.get("message").or(Some(d)))
                                .and_then(|m| m.as_str())
                                .map(|s| s.to_string())
                        })
                        .unwrap_or_else(|| "Unable to start wake-word listener.".to_string());
                    let err_payload = serde_json::json!({
                        "active": false,
                        "state": "error",
                        "error": msg,
                    });
                    update_tray_indicator(&app, &settings, Some("error"));
                    let _ = app.emit("prism:wake-status", err_payload);
                }
                Err(err) => {
                    let err_payload = serde_json::json!({
                        "active": false,
                        "state": "error",
                        "error": err,
                    });
                    update_tray_indicator(&app, &settings, Some("error"));
                    let _ = app.emit("prism:wake-status", err_payload);
                }
            }
        } else {
            let _ = loopback_post_json(
                &backend.endpoint,
                &backend.token,
                "/api/voice/wake/stop",
                "{}",
                Duration::from_secs(3),
            );
        }
    });
}

pub fn start_wake_event_bridge(app: AppHandle) {
    thread::spawn(move || {
        let mut synced_initial = false;
        loop {
            if app.state::<PrismAssistantState>().quitting.load(Ordering::Acquire) {
                break;
            }
            let (endpoint, token, ready) = {
                let backend = app.state::<BackendState>();
                (
                    backend.endpoint.clone(),
                    backend.token.clone(),
                    backend.readiness.ready.load(Ordering::Acquire),
                )
            };
            if !ready || endpoint.is_empty() {
                thread::sleep(Duration::from_millis(350));
                continue;
            }

            if !synced_initial {
                synced_initial = true;
                let initial = app.state::<SettingsStore>().get();
                if initial.voice.enabled && initial.voice.wake_word_enabled {
                    sync_wake_word_async(app.clone(), initial);
                }
            }

            let Ok(parsed) = url::Url::parse(&endpoint) else {
                thread::sleep(Duration::from_secs(2));
                continue;
            };
            let host = parsed.host_str().unwrap_or("127.0.0.1");
            let port = parsed.port_or_known_default().unwrap_or(7433);
            let Ok(addr) = format!("{host}:{port}").parse::<SocketAddr>() else {
                thread::sleep(Duration::from_secs(2));
                continue;
            };
            let Ok(mut stream) = TcpStream::connect_timeout(&addr, Duration::from_secs(3)) else {
                thread::sleep(Duration::from_secs(2));
                continue;
            };
            let _ = stream.set_read_timeout(Some(Duration::from_secs(25)));
            let req = format!(
                "GET /api/voice/wake/events HTTP/1.1\r\nHost: {host}:{port}\r\nAuthorization: Bearer {token}\r\nAccept: text/event-stream\r\nConnection: close\r\n\r\n"
            );
            if stream.write_all(req.as_bytes()).is_err() {
                thread::sleep(Duration::from_secs(1));
                continue;
            }

            let mut reader = BufReader::new(stream);
            let mut line = String::new();
            let mut in_body = false;
            loop {
                if app.state::<PrismAssistantState>().quitting.load(Ordering::Acquire) {
                    return;
                }
                line.clear();
                match reader.read_line(&mut line) {
                    Ok(0) => break,
                    Ok(_) => {
                        let trimmed = line.trim();
                        if !in_body {
                            if trimmed.is_empty() {
                                in_body = true;
                            }
                            continue;
                        }
                        if let Some(json_str) = trimmed.strip_prefix("data:") {
                            if let Ok(val) = serde_json::from_str::<serde_json::Value>(json_str.trim()) {
                                let ev = val.get("event").and_then(|v| v.as_str()).unwrap_or("");
                                if ev == "wake_detected" {
                                    let handle = app.clone();
                                    let _ = app.run_on_main_thread(move || {
                                        show_prism_assistant(&handle, "wake");
                                    });
                                } else if ev == "status" {
                                    let wake_state = val
                                        .get("status")
                                        .and_then(|s| s.get("state"))
                                        .and_then(|v| v.as_str())
                                        .map(|s| s.to_string());
                                    let cur_settings = app.state::<SettingsStore>().get();
                                    update_tray_indicator(&app, &cur_settings, wake_state.as_deref());
                                    let _ = app.emit("prism:wake-status", val.get("status").cloned().unwrap_or(val));
                                }
                            }
                        }
                    }
                    Err(err)
                        if err.kind() == std::io::ErrorKind::WouldBlock
                            || err.kind() == std::io::ErrorKind::TimedOut =>
                    {
                        continue;
                    }
                    Err(_) => break,
                }
            }
            thread::sleep(Duration::from_millis(800));
        }
    });
}

pub fn shutdown_prism_assistant(app: &AppHandle) {
    let state = app.state::<PrismAssistantState>();
    state.quitting.store(true, Ordering::Release);

    let backend = app.state::<BackendState>();
    if !backend.endpoint.is_empty() {
        let _ = loopback_post_json(
            &backend.endpoint,
            &backend.token,
            "/api/voice/wake/stop",
            "{}",
            Duration::from_millis(800),
        );
    }

    let _ = app.run_on_main_thread(|| {
        MAIN_TRAY_ICON.with(|cell| {
            *cell.borrow_mut() = None;
        });
        MAIN_TOGGLE_WAKE_ITEM.with(|cell| {
            *cell.borrow_mut() = None;
        });
        MAIN_HOTKEY_MANAGER.with(|mgr_cell| {
            if let Some(mgr) = mgr_cell.borrow().as_ref() {
                REGISTERED_HOTKEY.with(|reg_cell| {
                    if let Some((_, hk)) = reg_cell.borrow_mut().take() {
                        let _ = mgr.unregister(hk);
                    }
                });
            }
        });
    });
}

#[tauri::command]
pub fn show_prism_assistant_cmd(app: AppHandle, trigger: Option<String>) {
    show_prism_assistant(&app, trigger.as_deref().unwrap_or("manual"));
}

#[tauri::command]
pub fn hide_prism_assistant_cmd(app: AppHandle) {
    hide_prism_assistant(&app);
}

#[tauri::command]
pub fn resize_prism_assistant_cmd(app: AppHandle, width: f64, height: f64) {
    resize_prism_assistant(&app, width, height);
}

#[tauri::command]
pub fn open_main_to_agent_cmd(app: AppHandle, payload: serde_json::Value) {
    open_main_to_agent(&app, payload);
}

#[tauri::command]
pub fn open_main_to_settings_cmd(app: AppHandle, section: Option<String>) {
    open_main_to_settings(&app, section.as_deref().unwrap_or("voice"));
}

#[tauri::command]
pub fn get_prism_shortcut_status(state: tauri::State<'_, PrismAssistantState>) -> GlobalShortcutStatus {
    state
        .shortcut_status
        .lock()
        .map(|g| g.clone())
        .unwrap_or(GlobalShortcutStatus {
            supported: false,
            registered: false,
            shortcut: "CommandOrControl+Shift+Space".to_string(),
            enabled: false,
            platform_note: detect_shortcut_platform_note(),
            error: None,
        })
}
