use std::{
    fs,
    io::Write,
    path::{Path, PathBuf},
    sync::Mutex,
    time::{SystemTime, UNIX_EPOCH},
};

use serde::{Deserialize, Serialize};
use uuid::Uuid;

pub const SETTINGS_SCHEMA_VERSION: u32 = 1;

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
pub struct ProvidersSettings {
    pub configured: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(default)]
pub struct AppSettings {
    pub schema_version: u32,
    pub onboarding: OnboardingSettings,
    pub appearance: AppearanceSettings,
    pub updates: UpdatesSettings,
    pub startup: StartupSettings,
    pub providers: ProvidersSettings,
}

impl Default for AppSettings {
    fn default() -> Self {
        Self {
            schema_version: SETTINGS_SCHEMA_VERSION,
            onboarding: OnboardingSettings::default(),
            appearance: AppearanceSettings::default(),
            updates: UpdatesSettings::default(),
            startup: StartupSettings::default(),
            providers: ProvidersSettings::default(),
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
    pub providers: Option<ProvidersSettings>,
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
            if let Some(providers) = patch.providers {
                settings.providers = providers;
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
}
