//! Boot sequence: prerequisite checks, slow dependency connect, slow startup, ballast.
//! The listening socket is bound only after this completes, which is exactly what makes
//! aggressive liveness probes kill slow starters.

use std::path::{Path, PathBuf};
use std::time::Duration;

use crate::config::StartupConfig;
use crate::memory::allocate_touched;

#[derive(Debug, PartialEq, Eq, thiserror::Error)]
pub enum StartupError {
    #[error("missing required environment variable {0}")]
    MissingEnv(String),
    #[error("required file {} not found", .0.display())]
    MissingFile(PathBuf),
}

impl StartupError {
    /// Process exit code: 1, like most apps that fail config validation.
    pub fn exit_code(&self) -> i32 {
        1
    }
}

/// Validates required env vars and files. `lookup` abstracts `std::env::var` for tests.
pub fn check_prerequisites(
    cfg: &StartupConfig,
    lookup: impl Fn(&str) -> Option<String>,
    exists: impl Fn(&Path) -> bool,
) -> Result<(), StartupError> {
    for name in cfg.required_env.iter().filter(|n| !n.is_empty()) {
        if lookup(name).is_none_or(|v| v.trim().is_empty()) {
            return Err(StartupError::MissingEnv(name.clone()));
        }
    }
    for file in &cfg.required_files {
        if !exists(file) {
            return Err(StartupError::MissingFile(file.clone()));
        }
    }
    Ok(())
}

/// Interval between "still connecting" log lines.
const RETRY_EVERY: Duration = Duration::from_secs(5);

/// Simulates a slow connection to a startup dependency (database, config server, ...).
pub async fn connect_dependency(cfg: &StartupConfig) {
    let Some(target) = &cfg.startup_dependency else {
        return;
    };
    let total = Duration::from_secs(cfg.startup_dependency_connect_secs);
    let mut waited = Duration::ZERO;
    let mut attempt = 1u32;
    tracing::info!(dependency = %target, "connecting to startup dependency");
    while waited < total {
        let step = RETRY_EVERY.min(total.saturating_sub(waited));
        tokio::time::sleep(step).await;
        waited += step;
        if waited < total {
            tracing::warn!(
                dependency = %target,
                attempt,
                elapsed_secs = waited.as_secs(),
                "dependency not reachable yet, retrying"
            );
            attempt += 1;
        }
    }
    tracing::info!(dependency = %target, elapsed_secs = waited.as_secs(), "connected to startup dependency");
}

/// Runs the slow-startup delay, if configured.
pub async fn startup_delay(cfg: &StartupConfig) {
    if cfg.startup_delay_secs > 0 {
        tracing::info!(
            delay_secs = cfg.startup_delay_secs,
            "warming up before accepting traffic"
        );
        tokio::time::sleep(Duration::from_secs(cfg.startup_delay_secs)).await;
    }
}

/// Allocates the fixed working set. Kept alive for the life of the process.
pub fn allocate_ballast(cfg: &StartupConfig) -> Vec<u8> {
    let bytes =
        usize::try_from(cfg.baseline_memory_mb.saturating_mul(1024 * 1024)).unwrap_or(usize::MAX);
    if bytes > 0 {
        tracing::info!(
            baseline_memory_mb = cfg.baseline_memory_mb,
            "allocating baseline working set"
        );
    }
    allocate_touched(bytes)
}

#[cfg(test)]
mod tests {
    use clap::Parser;

    use super::*;

    #[derive(Parser)]
    struct Cli {
        #[command(flatten)]
        startup: StartupConfig,
    }

    fn cfg(args: &[&str]) -> StartupConfig {
        let full_args = std::iter::once("faulty-app").chain(args.iter().copied());
        Cli::try_parse_from(full_args).unwrap().startup
    }

    #[test]
    fn missing_and_empty_env_fail() {
        let c = cfg(&["--required-env", "DATABASE_URL,API_KEY"]);
        let ok = |_: &Path| true;
        assert_eq!(
            check_prerequisites(&c, |_| None, ok),
            Err(StartupError::MissingEnv("DATABASE_URL".into()))
        );
        assert_eq!(
            check_prerequisites(&c, |k| (k == "DATABASE_URL").then(|| "x".into()), ok),
            Err(StartupError::MissingEnv("API_KEY".into()))
        );
        assert_eq!(
            check_prerequisites(&c, |_| Some("  ".into()), ok),
            Err(StartupError::MissingEnv("DATABASE_URL".into()))
        );
        assert!(check_prerequisites(&c, |_| Some("v".into()), ok).is_ok());
    }

    #[test]
    fn missing_file_fails() {
        let c = cfg(&["--required-files", "/etc/secrets/db-password"]);
        let err = check_prerequisites(&c, |_| None, |_| false).unwrap_err();
        assert_eq!(
            err.to_string(),
            "required file /etc/secrets/db-password not found"
        );
        assert_eq!(err.exit_code(), 1);
    }

    #[tokio::test]
    async fn zero_delays_complete_immediately() {
        let c = cfg(&[
            "--startup-dependency",
            "postgres://db:5432/x",
            "--baseline-memory-mb",
            "1",
        ]);
        connect_dependency(&c).await;
        startup_delay(&c).await;
        assert_eq!(allocate_ballast(&c).len(), 1024 * 1024);
    }
}
