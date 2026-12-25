use std::{
    collections::HashMap,
    io::{Read, Write},
    net::{SocketAddr, TcpStream},
    sync::Mutex,
    time::Duration,
};

use serde::Serialize;

const KEYRING_SERVICE: &str = "app.prismspace.desktop";

pub struct ProviderDescriptor {
    pub id: &'static str,
    pub env_key: &'static str,
}

pub const AI_PROVIDERS: &[ProviderDescriptor] = &[
    ProviderDescriptor { id: "groq", env_key: "GROQ_API_KEY" },
    ProviderDescriptor { id: "nvidia", env_key: "NVIDIA_API_KEY" },
    ProviderDescriptor { id: "openai", env_key: "OPENAI_API_KEY" },
    ProviderDescriptor { id: "anthropic", env_key: "ANTHROPIC_API_KEY" },
    ProviderDescriptor { id: "google", env_key: "GEMINI_API_KEY" },
    ProviderDescriptor { id: "openrouter", env_key: "OPENROUTER_API_KEY" },
    ProviderDescriptor { id: "deepseek", env_key: "DEEPSEEK_API_KEY" },
];

pub fn provider_descriptor(provider: &str) -> Option<&'static ProviderDescriptor> {
    let norm = provider.trim().to_ascii_lowercase();
    AI_PROVIDERS.iter().find(|p| p.id == norm)
}

pub fn mask_api_key(key: &str) -> String {
    let trimmed = key.trim();
    if trimmed.is_empty() {
        return String::new();
    }
    if trimmed.chars().count() <= 8 {
        return "••••••••".to_string();
    }
    let chars: Vec<char> = trimmed.chars().collect();
    let prefix_len = std::cmp::min(6, chars.len() / 3);
    let prefix: String = chars[..prefix_len].iter().collect();
    let suffix: String = chars[chars.len().saturating_sub(4)..].iter().collect();
    format!("{prefix}...{suffix}")
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct AiProviderCredentialStatus {
    pub provider: String,
    pub env_key: String,
    pub configured: bool,
    pub masked: String,
    /// "os_keyring" | "session_memory" | "none"
    pub source: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct AiProviderStatusSnapshot {
    pub keyring_available: bool,
    pub keyring_error: Option<String>,
    pub providers: Vec<AiProviderCredentialStatus>,
}

pub struct SecretsManager {
    session_fallback: Mutex<HashMap<String, String>>,
    keyring_state: Mutex<(bool, Option<String>)>,
}

impl SecretsManager {
    pub fn new() -> Self {
        Self {
            session_fallback: Mutex::new(HashMap::new()),
            keyring_state: Mutex::new((true, None)),
        }
    }

    fn keyring_entry(provider_id: &str) -> Result<keyring::Entry, String> {
        keyring::Entry::new(KEYRING_SERVICE, &format!("ai-provider-{provider_id}"))
            .map_err(|err| format!("OS credential storage unavailable: {err}"))
    }

    fn record_keyring_ok(&self) {
        if let Ok(mut guard) = self.keyring_state.lock() {
            *guard = (true, None);
        }
    }

    fn record_keyring_err(&self, err: String) {
        if let Ok(mut guard) = self.keyring_state.lock() {
            *guard = (false, Some(err));
        }
    }

    fn read_from_store(&self, provider_id: &str) -> Option<(String, &'static str)> {
        match Self::keyring_entry(provider_id) {
            Ok(entry) => match entry.get_password() {
                Ok(secret) if !secret.trim().is_empty() => {
                    self.record_keyring_ok();
                    return Some((secret, "os_keyring"));
                }
                Ok(_) | Err(keyring::Error::NoEntry) => {
                    self.record_keyring_ok();
                }
                Err(err) => {
                    self.record_keyring_err(format!("OS credential storage read failed: {err}"));
                }
            },
            Err(err) => {
                self.record_keyring_err(err);
            }
        }

        if let Ok(fallback) = self.session_fallback.lock() {
            if let Some(secret) = fallback.get(provider_id) {
                if !secret.trim().is_empty() {
                    return Some((secret.clone(), "session_memory"));
                }
            }
        }
        None
    }

    pub fn set_key(&self, provider: &str, api_key: &str) -> Result<AiProviderCredentialStatus, String> {
        let desc = provider_descriptor(provider)
            .ok_or_else(|| format!("Unsupported AI provider: {provider}"))?;
        let trimmed = api_key.trim();
        if trimmed.is_empty() {
            return Err("API key cannot be empty.".to_string());
        }

        let mut source = "os_keyring";
        match Self::keyring_entry(desc.id) {
            Ok(entry) => match entry.set_password(trimmed) {
                Ok(()) => {
                    self.record_keyring_ok();
                    if let Ok(mut fb) = self.session_fallback.lock() {
                        fb.remove(desc.id);
                    }
                }
                Err(err) => {
                    self.record_keyring_err(format!(
                        "OS credential storage is unavailable ({err}); key kept in memory for this session only."
                    ));
                    source = "session_memory";
                    if let Ok(mut fb) = self.session_fallback.lock() {
                        fb.insert(desc.id.to_string(), trimmed.to_string());
                    }
                }
            },
            Err(err) => {
                self.record_keyring_err(format!(
                    "{err}; key kept in memory for this session only."
                ));
                source = "session_memory";
                if let Ok(mut fb) = self.session_fallback.lock() {
                    fb.insert(desc.id.to_string(), trimmed.to_string());
                }
            }
        }

        Ok(AiProviderCredentialStatus {
            provider: desc.id.to_string(),
            env_key: desc.env_key.to_string(),
            configured: true,
            masked: mask_api_key(trimmed),
            source: source.to_string(),
        })
    }

    pub fn remove_key(&self, provider: &str) -> Result<AiProviderCredentialStatus, String> {
        let desc = provider_descriptor(provider)
            .ok_or_else(|| format!("Unsupported AI provider: {provider}"))?;

        if let Ok(mut fb) = self.session_fallback.lock() {
            fb.remove(desc.id);
        }
        if let Ok(entry) = Self::keyring_entry(desc.id) {
            match entry.delete_credential() {
                Ok(()) | Err(keyring::Error::NoEntry) => {
                    self.record_keyring_ok();
                }
                Err(err) => {
                    self.record_keyring_err(format!("OS credential removal failed: {err}"));
                }
            }
        }

        Ok(AiProviderCredentialStatus {
            provider: desc.id.to_string(),
            env_key: desc.env_key.to_string(),
            configured: false,
            masked: String::new(),
            source: "none".to_string(),
        })
    }

    pub fn status_snapshot(&self) -> AiProviderStatusSnapshot {
        let providers = AI_PROVIDERS
            .iter()
            .map(|desc| match self.read_from_store(desc.id) {
                Some((secret, source)) => AiProviderCredentialStatus {
                    provider: desc.id.to_string(),
                    env_key: desc.env_key.to_string(),
                    configured: true,
                    masked: mask_api_key(&secret),
                    source: source.to_string(),
                },
                None => AiProviderCredentialStatus {
                    provider: desc.id.to_string(),
                    env_key: desc.env_key.to_string(),
                    configured: false,
                    masked: String::new(),
                    source: "none".to_string(),
                },
            })
            .collect();

        let (keyring_available, keyring_error) = self
            .keyring_state
            .lock()
            .map(|g| g.clone())
            .unwrap_or((true, None));

        AiProviderStatusSnapshot {
            keyring_available,
            keyring_error,
            providers,
        }
    }

    pub fn configured_provider_ids(&self) -> Vec<String> {
        AI_PROVIDERS
            .iter()
            .filter_map(|desc| self.read_from_store(desc.id).map(|_| desc.id.to_string()))
            .collect()
    }

    pub fn collect_runtime_env(&self) -> Vec<(String, String)> {
        let mut envs = Vec::new();
        for desc in AI_PROVIDERS {
            if let Some((secret, _)) = self.read_from_store(desc.id) {
                envs.push((desc.env_key.to_string(), secret));
            }
        }
        envs
    }

    /// Reads the stored secret strictly inside Rust memory so saved keys can be validated
    /// over loopback without ever returning private keys to the WebView frontend.
    pub fn read_secret_internal(&self, provider: &str) -> Option<String> {
        let desc = provider_descriptor(provider)?;
        self.read_from_store(desc.id).map(|(secret, _)| secret)
    }
}

/// Sync updated credentials to the already-running Python sidecar over loopback HTTP.
pub fn loopback_post_json(
    endpoint: &str,
    bearer_token: &str,
    path: &str,
    body_json: &str,
    timeout: Duration,
) -> Result<(u16, String), String> {
    if endpoint.is_empty() {
        return Err("Local PrismSpace backend is not running.".to_string());
    }
    let parsed = url::Url::parse(endpoint).map_err(|e| format!("Invalid endpoint: {e}"))?;
    let host = parsed.host_str().unwrap_or("127.0.0.1");
    let port = parsed.port_or_known_default().unwrap_or(7433);
    let addr: SocketAddr = format!("{host}:{port}")
        .parse()
        .map_err(|e| format!("Invalid loopback address: {e}"))?;

    let mut stream = TcpStream::connect_timeout(&addr, Duration::from_secs(3))
        .map_err(|e| format!("Could not reach local backend: {e}"))?;
    let _ = stream.set_read_timeout(Some(timeout));
    let _ = stream.set_write_timeout(Some(Duration::from_secs(3)));

    let req = format!(
        "POST {path} HTTP/1.1\r\nHost: {host}:{port}\r\nAuthorization: Bearer {bearer_token}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body_json}",
        body_json.len()
    );
    stream
        .write_all(req.as_bytes())
        .map_err(|e| format!("Failed sending backend request: {e}"))?;

    let mut raw = String::new();
    stream
        .read_to_string(&mut raw)
        .map_err(|e| format!("Failed reading backend response: {e}"))?;

    let (head, body) = raw.split_once("\r\n\r\n").unwrap_or((raw.as_str(), ""));
    let status = head
        .lines()
        .next()
        .and_then(|line| line.split_whitespace().nth(1))
        .and_then(|code| code.parse::<u16>().ok())
        .unwrap_or(500);

    Ok((status, body.trim().to_string()))
}

pub fn loopback_get_json(
    endpoint: &str,
    bearer_token: &str,
    path: &str,
    timeout: Duration,
) -> Result<(u16, String), String> {
    if endpoint.is_empty() {
        return Err("Local PrismSpace backend is not running.".to_string());
    }
    let parsed = url::Url::parse(endpoint).map_err(|e| format!("Invalid endpoint: {e}"))?;
    let host = parsed.host_str().unwrap_or("127.0.0.1");
    let port = parsed.port_or_known_default().unwrap_or(7433);
    let addr: SocketAddr = format!("{host}:{port}")
        .parse()
        .map_err(|e| format!("Invalid loopback address: {e}"))?;

    let mut stream = TcpStream::connect_timeout(&addr, Duration::from_secs(3))
        .map_err(|e| format!("Could not reach local backend: {e}"))?;
    let _ = stream.set_read_timeout(Some(timeout));
    let _ = stream.set_write_timeout(Some(Duration::from_secs(3)));

    let req = format!(
        "GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nAuthorization: Bearer {bearer_token}\r\nConnection: close\r\n\r\n"
    );
    stream
        .write_all(req.as_bytes())
        .map_err(|e| format!("Failed sending backend request: {e}"))?;

    let mut raw = String::new();
    stream
        .read_to_string(&mut raw)
        .map_err(|e| format!("Failed reading backend response: {e}"))?;

    let (head, body) = raw.split_once("\r\n\r\n").unwrap_or((raw.as_str(), ""));
    let status = head
        .lines()
        .next()
        .and_then(|line| line.split_whitespace().nth(1))
        .and_then(|code| code.parse::<u16>().ok())
        .unwrap_or(500);

    Ok((status, body.trim().to_string()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn masking_never_exposes_full_key() {
        let masked = mask_api_key("sk-ant-api03-verysecretvalue-9876");
        assert!(masked.ends_with("9876"));
        assert!(!masked.contains("verysecretvalue"));
        assert_eq!(mask_api_key("short"), "••••••••");
    }

    #[test]
    fn provider_mapping_covers_all_seven_providers() {
        assert_eq!(provider_descriptor("GROQ").unwrap().env_key, "GROQ_API_KEY");
        assert_eq!(provider_descriptor("nvidia").unwrap().env_key, "NVIDIA_API_KEY");
        assert_eq!(provider_descriptor("openai").unwrap().env_key, "OPENAI_API_KEY");
        assert_eq!(provider_descriptor("anthropic").unwrap().env_key, "ANTHROPIC_API_KEY");
        assert_eq!(provider_descriptor("google").unwrap().env_key, "GEMINI_API_KEY");
        assert_eq!(provider_descriptor("openrouter").unwrap().env_key, "OPENROUTER_API_KEY");
        assert_eq!(provider_descriptor("deepseek").unwrap().env_key, "DEEPSEEK_API_KEY");
        assert!(provider_descriptor("unknown").is_none());
    }
}
