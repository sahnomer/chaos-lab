//! Prometheus metrics, served in `OpenMetrics` text format on `GET /metrics`.

use prometheus_client::encoding::EncodeLabelSet;
use prometheus_client::metrics::counter::Counter;
use prometheus_client::metrics::family::Family;
use prometheus_client::metrics::gauge::Gauge;
use prometheus_client::metrics::histogram::{Histogram, exponential_buckets};
use prometheus_client::registry::Registry;

#[derive(Debug, Clone, Hash, PartialEq, Eq, EncodeLabelSet)]
pub struct HttpLabels {
    pub method: String,
    pub route: String,
    pub status: u16,
}

#[derive(Debug, Clone, Hash, PartialEq, Eq, EncodeLabelSet)]
pub struct RouteLabels {
    pub route: String,
}

#[derive(Debug, Clone, Hash, PartialEq, Eq, EncodeLabelSet)]
pub struct OutcomeLabels {
    pub outcome: &'static str,
}

#[derive(Debug, Clone, Hash, PartialEq, Eq, EncodeLabelSet)]
pub struct CacheLabels {
    pub cache: String,
}

fn latency_histogram() -> Histogram {
    // 1ms .. ~16s
    Histogram::new(exponential_buckets(0.001, 2.0, 15))
}

#[derive(Debug)]
pub struct Metrics {
    registry: Registry,
    pub http_requests: Family<HttpLabels, Counter>,
    pub http_duration: Family<RouteLabels, Histogram, fn() -> Histogram>,
    pub cache_bytes: Family<CacheLabels, Gauge>,
    pub cache_entries: Family<CacheLabels, Gauge>,
    pub ballast_bytes: Gauge,
    pub inflight_request_bytes: Gauge,
    pub dependency_requests: Family<OutcomeLabels, Counter>,
    pub log_spam_lines: Counter,
    pub resident_memory: Gauge,
    pub ready: Gauge,
}

impl Default for Metrics {
    fn default() -> Self {
        Self::new()
    }
}

impl Metrics {
    pub fn new() -> Self {
        let mut registry = Registry::default();
        let http_requests = Family::<HttpLabels, Counter>::default();
        let http_duration: Family<RouteLabels, Histogram, fn() -> Histogram> =
            Family::new_with_constructor(latency_histogram);
        let cache_bytes = Family::<CacheLabels, Gauge>::default();
        let cache_entries = Family::<CacheLabels, Gauge>::default();
        let ballast_bytes = Gauge::default();
        let inflight_request_bytes = Gauge::default();
        let dependency_requests = Family::<OutcomeLabels, Counter>::default();
        let log_spam_lines = Counter::default();
        let resident_memory = Gauge::default();
        let ready = Gauge::default();

        registry.register(
            "http_requests",
            "HTTP requests served",
            http_requests.clone(),
        );
        registry.register(
            "http_request_duration_seconds",
            "HTTP request latency",
            http_duration.clone(),
        );
        registry.register(
            "faulty_cache_bytes",
            "Bytes held by the unbounded (leaking) cache",
            cache_bytes.clone(),
        );
        registry.register(
            "faulty_cache_entries",
            "Entries held by the unbounded (leaking) cache",
            cache_entries.clone(),
        );
        registry.register(
            "faulty_ballast_bytes",
            "Fixed working set allocated at startup",
            ballast_bytes.clone(),
        );
        registry.register(
            "faulty_inflight_request_bytes",
            "Bytes currently held by in-flight request buffers",
            inflight_request_bytes.clone(),
        );
        registry.register(
            "faulty_dependency_requests",
            "Downstream dependency calls by outcome",
            dependency_requests.clone(),
        );
        registry.register(
            "faulty_log_spam_lines",
            "Debug lines emitted by debug-spam mode",
            log_spam_lines.clone(),
        );
        registry.register(
            "process_resident_memory_bytes",
            "Resident memory size in bytes (Linux only)",
            resident_memory.clone(),
        );
        registry.register(
            "faulty_ready",
            "1 once startup completed and the app is ready",
            ready.clone(),
        );

        Self {
            registry,
            http_requests,
            http_duration,
            cache_bytes,
            cache_entries,
            ballast_bytes,
            inflight_request_bytes,
            dependency_requests,
            log_spam_lines,
            resident_memory,
            ready,
        }
    }

    pub fn encode(&self) -> String {
        let mut out = String::new();
        prometheus_client::encoding::text::encode(&mut out, &self.registry)
            .expect("writing to a String cannot fail");
        out
    }
}

pub fn to_gauge(v: u64) -> i64 {
    i64::try_from(v).unwrap_or(i64::MAX)
}
