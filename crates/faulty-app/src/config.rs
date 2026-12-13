//! Configuration. Every knob is a CLI flag *and* a `FAULTY_*` environment variable, so a
//! Kubernetes manifest selects a failure mode purely through `env:`.
//!
//! * [`StartupConfig`]: decided once at boot (startup delay, required env, ballast, ...).
//! * [`FaultConfig`]: runtime faults; initial values come from env, and they can be changed
//!   live with `PATCH /admin/config` (see [`FaultPatch`]).

use std::net::SocketAddr;
use std::path::PathBuf;

use clap::{Args, ValueEnum};
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Args)]
pub struct ServeArgs {
    #[command(flatten)]
    pub startup: StartupConfig,
    #[command(flatten)]
    pub faults: FaultConfig,
}

#[derive(Debug, Clone, Args)]
pub struct StartupConfig {
    /// Address to listen on.
    #[arg(long, env = "FAULTY_LISTEN_ADDR", default_value = "0.0.0.0:8080")]
    pub listen_addr: SocketAddr,

    /// Logical service name stamped on every log line.
    #[arg(long, env = "FAULTY_SERVICE_NAME", default_value = "faulty-app")]
    pub service_name: String,

    /// Seconds to sleep before binding the port (slow startup; the port is closed meanwhile).
    #[arg(long, env = "FAULTY_STARTUP_DELAY_SECS", default_value_t = 0)]
    pub startup_delay_secs: u64,

    /// Environment variables that must be present and non-empty, else exit 1.
    #[arg(long, env = "FAULTY_REQUIRED_ENV", value_delimiter = ',')]
    pub required_env: Vec<String>,

    /// Files (e.g. mounted secrets) that must exist, else exit 1.
    #[arg(long, env = "FAULTY_REQUIRED_FILES", value_delimiter = ',')]
    pub required_files: Vec<PathBuf>,

    /// A dependency the app "connects" to before serving, e.g. `postgres://orders-db:5432/orders`.
    #[arg(long, env = "FAULTY_STARTUP_DEPENDENCY")]
    pub startup_dependency: Option<String>,

    /// How long connecting to the startup dependency takes (port stays closed meanwhile).
    #[arg(
        long,
        env = "FAULTY_STARTUP_DEPENDENCY_CONNECT_SECS",
        default_value_t = 0
    )]
    pub startup_dependency_connect_secs: u64,

    /// Fixed working set allocated (and touched) at startup, in MiB.
    #[arg(long, env = "FAULTY_BASELINE_MEMORY_MB", default_value_t = 0)]
    pub baseline_memory_mb: u64,
}

/// How the app logs.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, ValueEnum, Serialize, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum LogMode {
    /// One info line per request.
    #[default]
    Normal,
    /// Debug level left on in production: a flood of low-value debug lines.
    DebugSpam,
    /// A multi-frame stack trace logged on every request.
    Stacktrace,
}

/// Runtime faults. Mutable at runtime via `PATCH /admin/config`.
#[derive(Debug, Clone, PartialEq, Args, Serialize, Deserialize)]
pub struct FaultConfig {
    /// Bytes added to the unbounded cache every second (memory leak over time).
    #[arg(long, env = "FAULTY_LEAK_BYTES_PER_SEC", default_value_t = 0)]
    pub leak_bytes_per_sec: u64,

    /// Bytes added to the unbounded cache on every request (leak proportional to traffic).
    #[arg(long, env = "FAULTY_LEAK_BYTES_PER_REQUEST", default_value_t = 0)]
    pub leak_bytes_per_request: u64,

    /// Name of the leaking structure, used in logs and metrics (e.g. `output-buffer`).
    #[arg(long, env = "FAULTY_CACHE_NAME", default_value = "price-cache")]
    pub cache_name: String,

    /// Per-request allocation = payload bytes x factor (e.g. JSON decode amplification).
    #[arg(long, env = "FAULTY_REQUEST_MEMORY_FACTOR", default_value_t = 0.0)]
    pub request_memory_factor: f64,

    /// How long the per-request allocation is held.
    #[arg(long, env = "FAULTY_REQUEST_HOLD_MS", default_value_t = 200)]
    pub request_hold_ms: u64,

    /// Fraction (0..=1) of `/work` requests answered with HTTP 500.
    #[arg(long, env = "FAULTY_ERROR_RATE", default_value_t = 0.0)]
    pub error_rate: f64,

    /// Fixed latency added to every `/work` request.
    #[arg(long, env = "FAULTY_LATENCY_MS", default_value_t = 0)]
    pub latency_ms: u64,

    /// Uniform random extra latency in `[0, jitter]`.
    #[arg(long, env = "FAULTY_LATENCY_JITTER_MS", default_value_t = 0)]
    pub latency_jitter_ms: u64,

    /// Real downstream called on every `/work` request (HTTP GET).
    #[arg(long, env = "FAULTY_DEPENDENCY_URL")]
    pub dependency_url: Option<String>,

    /// Simulated downstream latency (used when no URL is set).
    #[arg(long, env = "FAULTY_DEPENDENCY_LATENCY_MS", default_value_t = 0)]
    pub dependency_latency_ms: u64,

    /// Simulated downstream failure fraction (0..=1).
    #[arg(long, env = "FAULTY_DEPENDENCY_FAILURE_RATE", default_value_t = 0.0)]
    pub dependency_failure_rate: f64,

    /// Downstream timeout; slower calls fail with 504.
    #[arg(long, env = "FAULTY_DEPENDENCY_TIMEOUT_MS", default_value_t = 2000)]
    pub dependency_timeout_ms: u64,

    #[arg(long, env = "FAULTY_LOG_MODE", value_enum, default_value_t = LogMode::Normal)]
    pub log_mode: LogMode,

    /// Lines per second emitted in `debug-spam` mode.
    #[arg(long, env = "FAULTY_LOG_SPAM_LINES_PER_SEC", default_value_t = 100)]
    pub log_spam_lines_per_sec: u32,

    /// Exit with status 1 this many seconds after startup.
    #[arg(long, env = "FAULTY_CRASH_AFTER_SECS")]
    pub crash_after_secs: Option<u64>,
}

impl Default for FaultConfig {
    fn default() -> Self {
        Self {
            leak_bytes_per_sec: 0,
            leak_bytes_per_request: 0,
            cache_name: "price-cache".into(),
            request_memory_factor: 0.0,
            request_hold_ms: 200,
            error_rate: 0.0,
            latency_ms: 0,
            latency_jitter_ms: 0,
            dependency_url: None,
            dependency_latency_ms: 0,
            dependency_failure_rate: 0.0,
            dependency_timeout_ms: 2000,
            log_mode: LogMode::Normal,
            log_spam_lines_per_sec: 100,
            crash_after_secs: None,
        }
    }
}

#[derive(Debug, Clone, PartialEq, thiserror::Error)]
pub enum ConfigError {
    #[error("{field} must be within 0.0..=1.0, got {value}")]
    Rate { field: &'static str, value: f64 },
    #[error("{field} must be a finite, non-negative number, got {value}")]
    Factor { field: &'static str, value: f64 },
}

impl FaultConfig {
    pub fn validate(&self) -> Result<(), ConfigError> {
        for (field, value) in [
            ("error_rate", self.error_rate),
            ("dependency_failure_rate", self.dependency_failure_rate),
        ] {
            if !(0.0..=1.0).contains(&value) {
                return Err(ConfigError::Rate { field, value });
            }
        }
        if !self.request_memory_factor.is_finite() || self.request_memory_factor < 0.0 {
            return Err(ConfigError::Factor {
                field: "request_memory_factor",
                value: self.request_memory_factor,
            });
        }
        Ok(())
    }

    /// Whether `/work` should call a (real or simulated) downstream.
    pub fn has_dependency(&self) -> bool {
        self.dependency_url.is_some()
            || self.dependency_latency_ms > 0
            || self.dependency_failure_rate > 0.0
    }

    /// Applies a partial update and validates the result. On error `self` is unchanged.
    pub fn apply(&mut self, patch: FaultPatch) -> Result<(), ConfigError> {
        let mut next = self.clone();
        macro_rules! set {
            ($($f:ident),* $(,)?) => { $( if let Some(v) = patch.$f { next.$f = v; } )* };
        }
        set!(
            leak_bytes_per_sec,
            leak_bytes_per_request,
            cache_name,
            request_memory_factor,
            request_hold_ms,
            error_rate,
            latency_ms,
            latency_jitter_ms,
            dependency_latency_ms,
            dependency_failure_rate,
            dependency_timeout_ms,
            log_mode,
            log_spam_lines_per_sec,
        );
        // `Some(None)` clears an optional field, `None` leaves it untouched.
        if let Some(url) = patch.dependency_url {
            next.dependency_url = url;
        }
        if let Some(crash) = patch.crash_after_secs {
            next.crash_after_secs = crash;
        }
        next.validate()?;
        *self = next;
        Ok(())
    }
}

/// Partial update body for `PATCH /admin/config`. Absent fields are left unchanged;
/// for optional fields, an explicit `null` clears the value.
#[derive(Debug, Clone, Default, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FaultPatch {
    pub leak_bytes_per_sec: Option<u64>,
    pub leak_bytes_per_request: Option<u64>,
    pub cache_name: Option<String>,
    pub request_memory_factor: Option<f64>,
    pub request_hold_ms: Option<u64>,
    pub error_rate: Option<f64>,
    pub latency_ms: Option<u64>,
    pub latency_jitter_ms: Option<u64>,
    #[serde(default, deserialize_with = "double_option")]
    pub dependency_url: Option<Option<String>>,
    pub dependency_latency_ms: Option<u64>,
    pub dependency_failure_rate: Option<f64>,
    pub dependency_timeout_ms: Option<u64>,
    pub log_mode: Option<LogMode>,
    pub log_spam_lines_per_sec: Option<u32>,
    #[serde(default, deserialize_with = "double_option")]
    pub crash_after_secs: Option<Option<u64>>,
}

#[expect(
    clippy::option_option,
    reason = "serde double-option: absent = keep, null = clear, value = set"
)]
fn double_option<'de, T, D>(de: D) -> Result<Option<Option<T>>, D::Error>
where
    T: Deserialize<'de>,
    D: serde::Deserializer<'de>,
{
    Option::<T>::deserialize(de).map(Some)
}

#[cfg(test)]
mod tests {
    use clap::Parser;

    use super::*;

    #[derive(Parser)]
    struct Cli {
        #[command(flatten)]
        serve: ServeArgs,
    }

    #[test]
    fn clap_defaults_match_default_impl() {
        let cli = Cli::try_parse_from(["faulty-app"]).unwrap();
        assert_eq!(cli.serve.faults, FaultConfig::default());
        assert_eq!(cli.serve.startup.listen_addr.port(), 8080);
        assert_eq!(cli.serve.startup.required_env, Vec::<String>::new());
    }

    #[test]
    fn parses_flags_and_lists() {
        let cli = Cli::try_parse_from([
            "faulty-app",
            "--required-env",
            "DATABASE_URL,API_KEY",
            "--log-mode",
            "debug-spam",
            "--error-rate",
            "0.25",
        ])
        .unwrap();
        assert_eq!(cli.serve.startup.required_env, ["DATABASE_URL", "API_KEY"]);
        assert_eq!(cli.serve.faults.log_mode, LogMode::DebugSpam);
        assert!((cli.serve.faults.error_rate - 0.25).abs() < f64::EPSILON);
    }

    #[test]
    fn patch_applies_validates_and_clears() {
        let mut cfg = FaultConfig {
            dependency_url: Some("http://x".into()),
            ..FaultConfig::default()
        };
        let patch: FaultPatch = serde_json::from_str(
            r#"{"error_rate":0.5,"dependency_url":null,"log_mode":"stacktrace"}"#,
        )
        .unwrap();
        cfg.apply(patch).unwrap();
        assert!((cfg.error_rate - 0.5).abs() < f64::EPSILON);
        assert_eq!(cfg.dependency_url, None);
        assert_eq!(cfg.log_mode, LogMode::Stacktrace);

        let before = cfg.clone();
        let bad: FaultPatch = serde_json::from_str(r#"{"error_rate":1.5,"latency_ms":9}"#).unwrap();
        assert_eq!(
            cfg.apply(bad),
            Err(ConfigError::Rate {
                field: "error_rate",
                value: 1.5
            })
        );
        assert_eq!(cfg, before, "failed patch must not partially apply");

        assert!(serde_json::from_str::<FaultPatch>(r#"{"nope":1}"#).is_err());
    }
}
