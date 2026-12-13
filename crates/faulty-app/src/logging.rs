//! Structured JSON logging with a runtime-reloadable level, so `log_mode = debug-spam` behaves
//! like someone flipping `LOG_LEVEL=debug` on a production pod.

use tracing_subscriber::layer::SubscriberExt;
use tracing_subscriber::util::SubscriberInitExt;
use tracing_subscriber::{EnvFilter, Registry, fmt, reload};

use crate::config::LogMode;

const BASE_FILTER: &str = "info";
const DEBUG_FILTER: &str = "info,faulty_app=debug";

/// Changes the effective log level at runtime. A no-op when logging was not initialised
/// through [`init`] (e.g. in tests).
#[derive(Debug, Clone, Default)]
pub struct LogControl {
    handle: Option<reload::Handle<EnvFilter, Registry>>,
}

impl LogControl {
    pub fn apply(&self, mode: LogMode) {
        let Some(handle) = &self.handle else { return };
        let directive = match mode {
            LogMode::DebugSpam => DEBUG_FILTER.to_owned(),
            _ => std::env::var("RUST_LOG").unwrap_or_else(|_| BASE_FILTER.to_owned()),
        };
        if let Err(e) = handle.reload(EnvFilter::new(directive)) {
            tracing::warn!(error = %e, "failed to reload log filter");
        }
    }
}

/// Installs the global JSON subscriber (one object per line, fields flattened).
pub fn init(mode: LogMode) -> LogControl {
    let initial = EnvFilter::try_from_default_env().unwrap_or_else(|_| EnvFilter::new(BASE_FILTER));
    let (filter, handle) = reload::Layer::new(initial);
    tracing_subscriber::registry()
        .with(filter)
        .with(
            fmt::layer()
                .json()
                .flatten_event(true)
                .with_current_span(false)
                .with_span_list(false)
                .with_target(true),
        )
        .init();
    let control = LogControl {
        handle: Some(handle),
    };
    control.apply(mode);
    control
}
