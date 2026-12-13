//! A tiny open-loop load generator, so traffic-driven scenarios need no extra image.

use std::sync::Arc;
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{Duration, Instant};

use axum::body::Bytes;
use clap::Args;
use tokio::sync::Semaphore;

#[derive(Debug, Clone, Args)]
pub struct LoadgenArgs {
    /// URL to POST to, e.g. `http://checkout-api:8080/work`.
    #[arg(long, env = "FAULTY_LOADGEN_TARGET")]
    pub target: String,

    /// Requests per second (open loop: sent on schedule regardless of responses).
    #[arg(long, env = "FAULTY_LOADGEN_RPS", default_value_t = 10)]
    pub rps: u32,

    /// Payload size per request in bytes.
    #[arg(long, env = "FAULTY_LOADGEN_PAYLOAD_BYTES", default_value_t = 1024)]
    pub payload_bytes: usize,

    /// Maximum in-flight requests; excess ticks are counted as dropped.
    #[arg(long, env = "FAULTY_LOADGEN_CONCURRENCY", default_value_t = 64)]
    pub concurrency: usize,

    /// Stop after this many seconds (0 = run forever).
    #[arg(long, env = "FAULTY_LOADGEN_DURATION_SECS", default_value_t = 0)]
    pub duration_secs: u64,

    /// Per-request timeout in milliseconds.
    #[arg(long, env = "FAULTY_LOADGEN_TIMEOUT_MS", default_value_t = 5000)]
    pub timeout_ms: u64,
}

/// Totals for one run.
#[derive(Debug, Default)]
pub struct LoadStats {
    pub sent: AtomicU64,
    pub ok: AtomicU64,
    pub failed: AtomicU64,
    pub dropped: AtomicU64,
}

impl LoadStats {
    fn snapshot(&self) -> (u64, u64, u64, u64) {
        (
            self.sent.load(Ordering::Relaxed),
            self.ok.load(Ordering::Relaxed),
            self.failed.load(Ordering::Relaxed),
            self.dropped.load(Ordering::Relaxed),
        )
    }
}

pub async fn run(args: LoadgenArgs) -> anyhow::Result<Arc<LoadStats>> {
    anyhow::ensure!(args.rps > 0, "rps must be > 0");
    let client = reqwest::Client::builder()
        .timeout(Duration::from_millis(args.timeout_ms))
        .build()?;
    let payload = bytes_payload(args.payload_bytes);
    let stats = Arc::new(LoadStats::default());
    let permits = Arc::new(Semaphore::new(args.concurrency.max(1)));
    let deadline =
        (args.duration_secs > 0).then(|| Instant::now() + Duration::from_secs(args.duration_secs));

    let mut tick = tokio::time::interval(Duration::from_secs_f64(1.0 / f64::from(args.rps)));
    tick.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Burst);
    let mut last_report = Instant::now();
    tracing::info!(target = %args.target, rps = args.rps, payload_bytes = args.payload_bytes, "load generation started");

    loop {
        tick.tick().await;
        if deadline.is_some_and(|d| Instant::now() >= d) {
            break;
        }
        if let Ok(permit) = Arc::clone(&permits).try_acquire_owned() {
            stats.sent.fetch_add(1, Ordering::Relaxed);
            let (client, stats, url, body) = (
                client.clone(),
                Arc::clone(&stats),
                args.target.clone(),
                payload.clone(),
            );
            tokio::spawn(async move {
                let ok = client
                    .post(url)
                    .header("content-type", "application/json")
                    .body(body)
                    .send()
                    .await
                    .is_ok_and(|r| r.status().is_success());
                let counter = if ok { &stats.ok } else { &stats.failed };
                counter.fetch_add(1, Ordering::Relaxed);
                drop(permit);
            });
        } else {
            stats.dropped.fetch_add(1, Ordering::Relaxed);
        }
        if last_report.elapsed() >= Duration::from_secs(10) {
            last_report = Instant::now();
            let (sent, ok, failed, dropped) = stats.snapshot();
            tracing::info!(sent, ok, failed, dropped, "load generation progress");
        }
    }

    // Let in-flight requests finish.
    let _all = permits
        .acquire_many(u32::try_from(args.concurrency.max(1)).unwrap_or(u32::MAX))
        .await?;
    let (sent, ok, failed, dropped) = stats.snapshot();
    tracing::info!(sent, ok, failed, dropped, "load generation finished");
    Ok(stats)
}

/// A JSON body of roughly `n` bytes.
fn bytes_payload(n: usize) -> Bytes {
    let filler = n.saturating_sub(r#"{"items":""}"#.len());
    Bytes::from(format!("{{\"items\":\"{}\"}}", "x".repeat(filler)))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::FaultConfig;
    use crate::logging::LogControl;
    use crate::server::{AppState, router};

    #[test]
    fn payload_size_is_close() {
        assert_eq!(bytes_payload(1024).len(), 1024);
    }

    #[tokio::test]
    async fn drives_traffic_against_a_live_server() {
        let state = AppState::new("target", FaultConfig::default(), LogControl::default());
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        tokio::spawn(axum::serve(listener, router(state.clone())).into_future());

        let totals = run(LoadgenArgs {
            target: format!("http://{addr}/work"),
            rps: 50,
            payload_bytes: 256,
            concurrency: 8,
            duration_secs: 1,
            timeout_ms: 1000,
        })
        .await
        .unwrap();
        let (sent, ok, failed, _) = totals.snapshot();
        assert!(sent >= 20, "sent {sent}");
        assert_eq!(ok, sent);
        assert_eq!(failed, 0);
    }
}
