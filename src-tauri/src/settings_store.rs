use std::{
    fs,
    io::Write,
    path::{Path, PathBuf},
    sync::Mutex,
    time::{SystemTime, UNIX_EPOCH},
};

use serde::{Deserialize, Serialize};
use uuid::Uuid;

pub const SETTINGS_SCHEMA_VERSION: u32 = 2;

const EXISTING_DB_MARKERS: &[&str] = &[
    "prismspace.db",
    ".swarm_runs.db",
    ".swarm_checkpoints.db",
    "user_tokens.db",
    "secure_settings.db",
    "hive_runs.db",
];

pub fn utc_timestamp_iso() -> String {
    let secs = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    // Howard Hinnant civil-from-days algorithm for zero-dependency UTC ISO-8601
    let days = (secs / 86_400) as i64;
    let rem = secs % 86_400;
    let hour = rem / 3_600;
    let minute = (rem % 3_600) / 60;
    let second = rem % 60;

    let z = days + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let doe = (z - era * 146_097) as u64;
    let yoe = (doe - doe / 1_460 + doe / 36_524 - doe / 146_096) / 365;
    let y = yoe as i64 + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    let year = y + if m <= 2 { 1 } else { 0 };
    format!("{year:04}-{m:02}-{d:02}T{hour:02}:{minute:02}:{second:02}Z")
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(default)]
pub struct OnboardingSettings {
    pub completed: bool,
    pub completed_at: Option<String>,
    pub skipped: bool,
    pub current_step: u8,
    pub version: u32,
}

impl Default for OnboardingSettings {
    fn default() -> Self {
        Self {
            completed: false,
            completed_at: None,
            skipped: false,
            current_step: 0,
            version: 1,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(default)]
pub struct AppearanceSettings {
    /// "dark" | "light" | "system"
    pub theme: String,
    pub accent_color: String,
}

impl Default for AppearanceSettings {
    fn default() -> Self {
        Self {
            theme: "dark".to_string(),
            accent_color: "#00df81".to_string(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(default)]
pub struct UpdatesSettings {
    pub auto_check: bool,
    pub last_check: Option<String>,
    pub dismissed_version: Option<String>,
}

impl Default for UpdatesSettings {
    fn default() -> Self {
        Self {
            auto_check: true,
            last_check: None,
            dismissed_version: None,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, Default)]
#[serde(default)]
pub struct StartupSettings {
    pub enabled: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, Default)]
#[serde(default)]
pub struct BackgroundSettings {
    pub run_in_background: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, Default)]
#[serde(default)]
pub struct ProvidersSettings {
    pub configured: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(default)]
pub struct OllamaSettings {
    pub enabled: bool,
    pub base_url: String,
    pub default_model: Option<String>,
}

impl Default for OllamaSettings {
    fn default() -> Self {
        Self {
            enabled: false,
            base_url: "http://localhost:11434".to_string(),
            default_model: None,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(default)]
pub struct VoiceSettings {
    pub enabled: bool,
    pub language: String,
    /// "push_to_talk" | "toggle_to_talk"
    pub input_mode: String,
    pub asr_model: String,
    pub tts_model: String,
    pub voice: String,
    pub model_dir: Option<String>,
    /// Always false unless explicitly opted in by the user
    pub save_recordings: bool,
    /// Opt-in local wake-word ("Prism") listener (disabled by default)
    pub wake_word_enabled: bool,
    pub wake_phrase: String,
    pub wake_word_model: String,
    pub wake_word_sensitivity: f64,
    pub mic_device_id: Option<String>,
    pub global_shortcut: String,
    pub global_shortcut_enabled: bool,
    pub speak_responses: bool,
    pub auto_speak: bool,
    pub keep_conversation_active: bool,
    pub session_timeout_seconds: u32,
    pub auto_idle_return: bool,
    pub answer_simple_in_floating: bool,
    pub open_complex_in_swarm: bool,
    pub show_launch_indicator: bool,
    /// "turn_based" | "personaplex"
    pub duplex_mode: String,
    pub personaplex_url: String,
}

impl Default for VoiceSettings {
    fn default() -> Self {
        Self {
            enabled: false,
            language: "en".to_string(),
            input_mode: "push_to_talk".to_string(),
            asr_model: "sherpa-onnx-streaming-zipformer-en-20M-2023-02-17".to_string(),
            tts_model: "vits-piper-en_US-kristin-medium".to_string(),
            voice: "kristin".to_string(),
            model_dir: None,
            save_recordings: false,
            wake_word_enabled: false,
            wake_phrase: "Prism".to_string(),
            wake_word_model: "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01".to_string(),
            wake_word_sensitivity: 0.6,
            mic_device_id: None,
            global_shortcut: "CommandOrControl+Shift+Space".to_string(),
            global_shortcut_enabled: true,
            speak_responses: true,
            auto_speak: true,
            keep_conversation_active: true,
            session_timeout_seconds: 30,
            auto_idle_return: true,
            answer_simple_in_floating: true,
            open_complex_in_swarm: true,
            show_launch_indicator: true,
            duplex_mode: "turn_based".to_string(),
            personaplex_url: "http://localhost:8998".to_string(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(default)]
pub struct DecisionEngineSettings {
    pub enabled: bool,
    pub laya_enabled: bool,
    pub laya_checkpoint_path: Option<String>,
    pub max_input_chars: u32,
    pub cpu_threads: u16,
    pub timeout_ms: u32,
    pub min_confidence: f64,
    pub cache_enabled: bool,
}

impl Default for DecisionEngineSettings {
    fn default() -> Self {
        Self {
            enabled: true,
            laya_enabled: false,
            laya_checkpoint_path: None,
            max_input_chars: 2000,
            cpu_threads: 2,
            timeout_ms: 800,
            min_confidence: 0.58,
            cache_enabled: true,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(default)]
pub struct SearchSettings {
    pub default_engine: String,
    pub alternative_engines: Vec<String>,
    pub auto_fallback: bool,
    pub multi_engine_enabled: bool,
    pub max_concurrent_searches: u8,
    pub language: String,
    pub region: String,
    pub safe_search: String,
    pub result_limit: u8,
}

impl Default for SearchSettings {
    fn default() -> Self {
        Self {
            default_engine: "duckduckgo".to_string(),
            alternative_engines: vec![
                "brave".to_string(),
                "bing".to_string(),
                "yahoo".to_string(),
            ],
            auto_fallback: true,
            multi_engine_enabled: true,
            max_concurrent_searches: 3,
            language: "en".to_string(),
            region: "us".to_string(),
            safe_search: "moderate".to_string(),
            result_limit: 10,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(default)]
pub struct AppSettings {
    pub schema_version: u32,
    pub onboarding: OnboardingSettings,
    pub appearance: AppearanceSettings,
    pub updates: UpdatesSettings,
    pub startup: StartupSettings,
    pub background: BackgroundSettings,
    pub providers: ProvidersSettings,
    pub ollama: OllamaSettings,
    pub voice: VoiceSettings,
    pub decision_engine: DecisionEngineSettings,
    pub search: SearchSettings,
}

impl Default for AppSettings {
    fn default() -> Self {
        Self {
            schema_version: SETTINGS_SCHEMA_VERSION,
            onboarding: OnboardingSettings::default(),
            appearance: AppearanceSettings::default(),
            updates: UpdatesSettings::default(),
            startup: StartupSettings::default(),
            background: BackgroundSettings::default(),
            providers: ProvidersSettings::default(),
            ollama: OllamaSettings::default(),
            voice: VoiceSettings::default(),
            decision_engine: DecisionEngineSettings::default(),
            search: SearchSettings::default(),
        }
    }
}

impl AppSettings {
    fn normalize(mut self) -> Self {
        if self.schema_version == 0 || self.schema_version < SETTINGS_SCHEMA_VERSION {
            self.schema_version = SETTINGS_SCHEMA_VERSION;
        }
        if self.onboarding.version == 0 {
            self.onboarding.version = 1;
        }
        if !matches!(self.appearance.theme.as_str(), "dark" | "light" | "system") {
            self.appearance.theme = "dark".to_string();
        }
        if !self.appearance.accent_color.starts_with('#')
            || (self.appearance.accent_color.len() != 7 && self.appearance.accent_color.len() != 4)
        {
            self.appearance.accent_color = "#00df81".to_string();
        }
        self.providers.configured.sort();
        self.providers.configured.dedup();

        let trimmed_ollama = self.ollama.base_url.trim().trim_end_matches('/').to_string();
        self.ollama.base_url = if trimmed_ollama.is_empty() {
            "http://localhost:11434".to_string()
        } else {
            trimmed_ollama
        };
        if let Some(ref model) = self.ollama.default_model {
            let trimmed_model = model.trim().to_string();
            self.ollama.default_model = if trimmed_model.is_empty() {
                None
            } else {
                Some(trimmed_model)
            };
        }

        if !matches!(self.voice.language.as_str(), "en" | "es" | "fr" | "de") {
            self.voice.language = "en".to_string();
        }
        if !matches!(self.voice.input_mode.as_str(), "push_to_talk" | "toggle_to_talk") {
            self.voice.input_mode = "push_to_talk".to_string();
        }
        if self.voice.asr_model.trim().is_empty() {
            self.voice.asr_model = "sherpa-onnx-streaming-zipformer-en-20M-2023-02-17".to_string();
        } else {
            self.voice.asr_model = self.voice.asr_model.trim().to_string();
        }
        if self.voice.tts_model.trim().is_empty() {
            self.voice.tts_model = "vits-piper-en_US-kristin-medium".to_string();
        } else {
            self.voice.tts_model = self.voice.tts_model.trim().to_string();
        }
        if !matches!(self.voice.duplex_mode.as_str(), "turn_based" | "personaplex") {
            self.voice.duplex_mode = "turn_based".to_string();
        }
        let trimmed_pplex = self
            .voice
            .personaplex_url
            .trim()
            .trim_end_matches('/')
            .to_string();
        self.voice.personaplex_url = if trimmed_pplex.is_empty() {
            "http://localhost:8998".to_string()
        } else {
            trimmed_pplex
        };
        if self.voice.voice.trim().is_empty() {
            self.voice.voice = "kristin".to_string();
        } else {
            self.voice.voice = self.voice.voice.trim().to_string();
        }
        if let Some(ref dir) = self.voice.model_dir {
            let trimmed_dir = dir.trim().to_string();
            self.voice.model_dir = if trimmed_dir.is_empty() {
                None
            } else {
                Some(trimmed_dir)
            };
        }
        if self.voice.wake_phrase.trim().is_empty() {
            self.voice.wake_phrase = "Prism".to_string();
        } else {
            self.voice.wake_phrase = self.voice.wake_phrase.trim().to_string();
        }
        if self.voice.wake_word_model.trim().is_empty() {
            self.voice.wake_word_model =
                "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01".to_string();
        } else {
            self.voice.wake_word_model = self.voice.wake_word_model.trim().to_string();
        }
        if !self.voice.wake_word_sensitivity.is_finite() {
            self.voice.wake_word_sensitivity = 0.6;
        } else {
            self.voice.wake_word_sensitivity = self.voice.wake_word_sensitivity.clamp(0.1, 1.0);
        }
        if let Some(ref mic_id) = self.voice.mic_device_id {
            let trimmed_mic = mic_id.trim().to_string();
            self.voice.mic_device_id = if trimmed_mic.is_empty() {
                None
            } else {
                Some(trimmed_mic)
            };
        }
        if self.voice.global_shortcut.trim().is_empty() {
            self.voice.global_shortcut = "CommandOrControl+Shift+Space".to_string();
        } else {
            self.voice.global_shortcut = self.voice.global_shortcut.trim().to_string();
        }
        self.voice.session_timeout_seconds = self.voice.session_timeout_seconds.clamp(5, 300);
        if let Some(ref ckpt) = self.decision_engine.laya_checkpoint_path {
            let trimmed_ckpt = ckpt.trim().to_string();
            self.decision_engine.laya_checkpoint_path = if trimmed_ckpt.is_empty() {
                None
            } else {
                Some(trimmed_ckpt)
            };
        }
        self.decision_engine.max_input_chars = self.decision_engine.max_input_chars.clamp(200, 16_000);
        self.decision_engine.cpu_threads = self.decision_engine.cpu_threads.clamp(1, 32);
        self.decision_engine.timeout_ms = self.decision_engine.timeout_ms.clamp(50, 10_000);
        if !self.decision_engine.min_confidence.is_finite() {
            self.decision_engine.min_confidence = 0.58;
        } else {
            self.decision_engine.min_confidence = self.decision_engine.min_confidence.clamp(0.0, 1.0);
        }
        let valid_engines = [
            "duckduckgo", "brave", "bing", "yahoo", "yandex", "baidu", "startpage",
            "bing_news", "youtube",
        ];
        let def_eng = self.search.default_engine.trim().to_ascii_lowercase();
        self.search.default_engine = if valid_engines.contains(&def_eng.as_str()) {
            def_eng
        } else if def_eng == "google_news" {
            "bing_news".to_string()
        } else if def_eng == "google_videos" {
            "youtube".to_string()
        } else {
            "duckduckgo".to_string()
        };
        self.search.alternative_engines = self
            .search
            .alternative_engines
            .iter()
            .map(|e| e.trim().to_ascii_lowercase())
            .filter(|e| valid_engines.contains(&e.as_str()) && e != &self.search.default_engine)
            .collect();
        self.search.max_concurrent_searches = self.search.max_concurrent_searches.clamp(1, 6);
        self.search.result_limit = self.search.result_limit.clamp(3, 30);
        if self.search.language.trim().is_empty() {
            self.search.language = "en".to_string();
        } else {
            self.search.language = self.search.language.trim().to_ascii_lowercase();
        }
        self.search.region = self.search.region.trim().to_ascii_lowercase();
        if !matches!(self.search.safe_search.as_str(), "off" | "moderate" | "strict") {
            self.search.safe_search = "moderate".to_string();
        }
        self
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(default)]
pub struct AppSettingsPatch {
    pub onboarding: Option<OnboardingSettings>,
    pub appearance: Option<AppearanceSettings>,
    pub updates: Option<UpdatesSettings>,
    pub startup: Option<StartupSettings>,
    pub background: Option<BackgroundSettings>,
    pub providers: Option<ProvidersSettings>,
    pub ollama: Option<OllamaSettings>,
    pub voice: Option<VoiceSettings>,
    pub decision_engine: Option<DecisionEngineSettings>,
    pub search: Option<SearchSettings>,
}

pub struct SettingsStore {
    path: PathBuf,
    lock: Mutex<AppSettings>,
}

impl SettingsStore {
    pub fn load_or_init(data_dir: &Path) -> Self {
        let _ = fs::create_dir_all(data_dir);
        let path = data_dir.join("settings.json");

        let has_existing_data = EXISTING_DB_MARKERS
            .iter()
            .any(|marker| data_dir.join(marker).exists());

        let initial = if path.is_file() {
            match fs::read_to_string(&path) {
                Ok(raw) => match serde_json::from_str::<AppSettings>(&raw) {
                    Ok(parsed) => parsed.normalize(),
                    Err(_) => {
                        let backup = data_dir
                            .join(format!("settings.json.corrupt.{}", Uuid::new_v4()));
                        let _ = fs::rename(&path, backup);
                        let mut recovered = AppSettings::default();
                        if has_existing_data {
                            recovered.onboarding.completed = true;
                            recovered.onboarding.completed_at = Some(utc_timestamp_iso());
                        }
                        recovered
                    }
                },
                Err(_) => AppSettings::default(),
            }
        } else {
            let mut created = AppSettings::default();
            if has_existing_data {
                // Existing installations upgrading to onboarding-enabled builds must not be forced
                // through first-run setup again.
                created.onboarding.completed = true;
                created.onboarding.completed_at = Some(utc_timestamp_iso());
            }
            created
        };

        let normalized = initial.normalize();
        let _ = write_atomic(&path, &normalized);

        Self {
            path,
            lock: Mutex::new(normalized),
        }
    }

    pub fn get(&self) -> AppSettings {
        self.lock
            .lock()
            .map(|guard| guard.clone())
            .unwrap_or_default()
    }

    pub fn update<F>(&self, mutator: F) -> Result<AppSettings, String>
    where
        F: FnOnce(&mut AppSettings),
    {
        let mut guard = self
            .lock
            .lock()
            .map_err(|_| "Settings store lock poisoned".to_string())?;
        let mut next = guard.clone();
        mutator(&mut next);
        let normalized = next.normalize();
        write_atomic(&self.path, &normalized)?;
        *guard = normalized.clone();
        Ok(normalized)
    }

    pub fn apply_patch(&self, patch: AppSettingsPatch) -> Result<AppSettings, String> {
        self.update(|settings| {
            if let Some(onboarding) = patch.onboarding {
                settings.onboarding = onboarding;
            }
            if let Some(appearance) = patch.appearance {
                settings.appearance = appearance;
            }
            if let Some(updates) = patch.updates {
                settings.updates = updates;
            }
            if let Some(startup) = patch.startup {
                settings.startup = startup;
            }
            if let Some(background) = patch.background {
                settings.background = background;
            }
            if let Some(providers) = patch.providers {
                settings.providers = providers;
            }
            if let Some(ollama) = patch.ollama {
                settings.ollama = ollama;
            }
            if let Some(voice) = patch.voice {
                settings.voice = voice;
            }
            if let Some(decision_engine) = patch.decision_engine {
                settings.decision_engine = decision_engine;
            }
            if let Some(search) = patch.search {
                settings.search = search;
            }
        })
    }

    pub fn settings_path(&self) -> &Path {
        &self.path
    }
}

fn write_atomic(path: &Path, settings: &AppSettings) -> Result<(), String> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).map_err(|e| format!("Failed creating settings directory: {e}"))?;
    }
    let tmp_path = path.with_file_name(format!("settings.json.tmp.{}", Uuid::new_v4()));
    let json = serde_json::to_string_pretty(settings)
        .map_err(|e| format!("Failed serializing settings: {e}"))?;
    {
        let mut file = fs::File::create(&tmp_path)
            .map_err(|e| format!("Failed creating temp settings file: {e}"))?;
        file.write_all(json.as_bytes())
            .map_err(|e| format!("Failed writing settings: {e}"))?;
        let _ = file.sync_all();
    }
    fs::rename(&tmp_path, path).map_err(|e| {
        let _ = fs::remove_file(&tmp_path);
        format!("Failed committing settings file: {e}")
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_dir(label: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("prismspace-test-{label}-{}", Uuid::new_v4()));
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn fresh_install_starts_with_onboarding_incomplete() {
        let dir = temp_dir("fresh");
        let store = SettingsStore::load_or_init(&dir);
        let s = store.get();
        assert!(!s.onboarding.completed);
        assert!(s.updates.auto_check);
        assert!(!s.startup.enabled);
        assert!(dir.join("settings.json").is_file());
        let _ = fs::remove_dir_all(dir);
    }

    #[test]
    fn existing_installation_skips_onboarding_automatically() {
        let dir = temp_dir("upgrade");
        fs::write(dir.join("prismspace.db"), b"sqlite-placeholder").unwrap();
        let store = SettingsStore::load_or_init(&dir);
        let s = store.get();
        assert!(s.onboarding.completed);
        assert!(s.onboarding.completed_at.is_some());
        let _ = fs::remove_dir_all(dir);
    }

    #[test]
    fn updates_persist_atomically_across_reloads() {
        let dir = temp_dir("persist");
        let store = SettingsStore::load_or_init(&dir);
        store
            .update(|s| {
                s.onboarding.current_step = 3;
                s.appearance.theme = "light".to_string();
                s.updates.auto_check = false;
            })
            .unwrap();
        let reloaded = SettingsStore::load_or_init(&dir);
        let s = reloaded.get();
        assert_eq!(s.onboarding.current_step, 3);
        assert_eq!(s.appearance.theme, "light");
        assert!(!s.updates.auto_check);
        let _ = fs::remove_dir_all(dir);
    }

    #[test]
    fn corrupt_settings_recovers_without_losing_existing_data_flag() {
        let dir = temp_dir("corrupt");
        fs::write(dir.join(".swarm_runs.db"), b"runs").unwrap();
        fs::write(dir.join("settings.json"), b"{not valid json").unwrap();
        let store = SettingsStore::load_or_init(&dir);
        assert!(store.get().onboarding.completed);
        let _ = fs::remove_dir_all(dir);
    }

    #[test]
    fn v1_settings_without_ollama_or_voice_migrate_with_safe_defaults() {
        let dir = temp_dir("v1-compat");
        let legacy_v1 = r##"{
          "schema_version": 1,
          "onboarding": {
            "completed": true,
            "completed_at": "2026-10-01T10:00:00Z",
            "skipped": false,
            "current_step": 4,
            "version": 1
          },
          "appearance": {
            "theme": "light",
            "accent_color": "#38bdf8"
          },
          "updates": {
            "auto_check": false,
            "last_check": "2026-10-01T12:00:00Z",
            "dismissed_version": null
          },
          "startup": { "enabled": true },
          "providers": { "configured": ["openai", "groq"] }
        }"##;
        fs::write(dir.join("settings.json"), legacy_v1).unwrap();

        let store = SettingsStore::load_or_init(&dir);
        let s = store.get();
        assert_eq!(s.schema_version, SETTINGS_SCHEMA_VERSION);
        assert!(s.onboarding.completed);
        assert_eq!(s.appearance.theme, "light");
        assert_eq!(s.appearance.accent_color, "#38bdf8");
        assert!(!s.updates.auto_check);
        assert!(s.startup.enabled);
        assert_eq!(s.providers.configured, vec!["groq", "openai"]);

        // New settings receive safe defaults without resetting existing user preferences
        assert!(!s.ollama.enabled);
        assert_eq!(s.ollama.base_url, "http://localhost:11434");
        assert_eq!(s.ollama.default_model, None);
        assert!(!s.voice.enabled);
        assert_eq!(s.voice.language, "en");
        assert_eq!(s.voice.input_mode, "push_to_talk");
        assert_eq!(s.voice.voice, "kristin");
        assert!(!s.voice.save_recordings);
        let _ = fs::remove_dir_all(dir);
    }

    #[test]
    fn ollama_and_voice_settings_persist_across_reloads_and_preserve_byok() {
        let dir = temp_dir("ollama-voice-persist");
        let store = SettingsStore::load_or_init(&dir);
        store
            .update(|s| {
                s.providers.configured = vec!["openai".to_string()];
                s.ollama = OllamaSettings {
                    enabled: true,
                    base_url: "http://127.0.0.1:11434/".to_string(),
                    default_model: Some("llama3.2:latest".to_string()),
                };
                s.voice = VoiceSettings {
                    enabled: true,
                    language: "es".to_string(),
                    input_mode: "toggle_to_talk".to_string(),
                    asr_model: "sherpa-onnx-whisper-tiny".to_string(),
                    tts_model: "vits-piper-es_ES-davefx-medium".to_string(),
                    voice: "davefx".to_string(),
                    model_dir: Some("/tmp/voice-models".to_string()),
                    save_recordings: false,
                    ..VoiceSettings::default()
                };
            })
            .unwrap();

        let reloaded = SettingsStore::load_or_init(&dir);
        let s = reloaded.get();
        assert!(s.ollama.enabled);
        assert_eq!(s.ollama.base_url, "http://127.0.0.1:11434");
        assert_eq!(s.ollama.default_model.as_deref(), Some("llama3.2:latest"));
        assert!(s.voice.enabled);
        assert_eq!(s.voice.language, "es");
        assert_eq!(s.voice.input_mode, "toggle_to_talk");
        assert_eq!(s.voice.voice, "davefx");
        assert_eq!(s.voice.tts_model, "vits-piper-es_ES-davefx-medium");
        assert!(!s.voice.save_recordings);
        assert_eq!(s.providers.configured, vec!["openai"]);
        let _ = fs::remove_dir_all(dir);
    }

    #[test]
    fn prism_voice_and_background_defaults_are_safe_opt_in() {
        let dir = temp_dir("prism-defaults");
        let store = SettingsStore::load_or_init(&dir);
        let s = store.get();
        assert!(!s.background.run_in_background);
        assert!(!s.voice.wake_word_enabled);
        assert_eq!(s.voice.wake_phrase, "Prism");
        assert!(s.voice.answer_simple_in_floating);
        assert!(s.voice.open_complex_in_swarm);
        assert!(!s.voice.save_recordings);
        let _ = fs::remove_dir_all(dir);
    }

    #[test]
    fn google_search_setting_sanitizes_to_duckduckgo_default() {
        let dir = temp_dir("search-sanitize");
        let store = SettingsStore::load_or_init(&dir);
        let updated = store
            .update(|s| {
                s.search.default_engine = "google".to_string();
                s.search.alternative_engines = vec!["google_scholar".to_string(), "brave".to_string()];
            })
            .unwrap();
        assert_eq!(updated.search.default_engine, "duckduckgo");
        assert_eq!(updated.search.alternative_engines, vec!["brave".to_string()]);
        let _ = fs::remove_dir_all(dir);
    }
}
