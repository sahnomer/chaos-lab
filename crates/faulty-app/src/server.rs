//! HTTP surface.
//!
//! | Route | Purpose |
//! |---|---|
//! | `GET /` | service info |
//! | `GET\|POST /work` | the "business" endpoint; all request-path faults apply here |
//! | `GET /healthz` | liveness (process is up) |
//! | `GET /readyz` | readiness (startup finished) |
//! | `GET /metrics` | Prometheus / OpenMetrics |
//! | `GET\|PATCH /admin/config` | inspect / change runtime faults |
//! | `POST /admin/cache/clear` | drop the leaking cache |

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, RwLock};
use std::time::{Duration, Instant};

use axum::body::Bytes;
use axum::extract::{MatchedPath, Request, State};
use axum::http::{StatusCode, header};
use axum::middleware::{self, Next};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use axum::{Json, Router};
use serde_json::json;

use crate::config::{FaultConfig, FaultPatch, LogMode};
use crate::logging::LogControl;
use crate::memory::{LeakyCache, allocate_touched, resident_memory_bytes};
use crate::metrics::{CacheLabels, HttpLabels, Metrics, OutcomeLabels, RouteLabels, to_gauge};

/// Shared state. Cheap to clone.
#[derive(Debug, Clone)]
pub struct AppState {
    inner: Arc<Inner>,
}

#[derive(Debug)]
struct Inner {
    service: String,
    faults: RwLock<FaultConfig>,
    cache: LeakyCache,
    metrics: Metrics,
    ready: AtomicBool,
    http: reqwest::Client,
    log_control: LogControl,
    started: Instant,
}

impl AppState {
    pub fn new(service: impl Into<String>, faults: FaultConfig, log_control: LogControl) -> Self {
        let state = Self {
            inner: Arc::new(Inner {
                service: service.into(),
                faults: RwLock::new(faults),
                cache: LeakyCache::new(),
                metrics: Metrics::new(),
                ready: AtomicBool::new(false),
                http: reqwest::Client::new(),
                log_control,
                started: Instant::now(),
            }),
        };
        state.sync_cache_metrics();
        state
    }

    /// Snapshot of the current fault configuration.
    pub fn faults(&self) -> FaultConfig {
        self.inner
            .faults
            .read()
            .unwrap_or_else(std::sync::PoisonError::into_inner)
            .clone()
    }

    pub fn update_faults(
        &self,
        patch: FaultPatch,
    ) -> Result<FaultConfig, crate::config::ConfigError> {
        let mut guard = self
            .inner
            .faults
            .write()
            .unwrap_or_else(std::sync::PoisonError::into_inner);
        let old_cache = guard.cache_name.clone();
        guard.apply(patch)?;
        let updated = guard.clone();
        drop(guard);
        if old_cache != updated.cache_name {
            self.inner.metrics.cache_bytes.remove(&CacheLabels {
                cache: old_cache.clone(),
            });
            self.inner
                .metrics
                .cache_entries
                .remove(&CacheLabels { cache: old_cache });
        }
        self.inner.log_control.apply(updated.log_mode);
        self.sync_cache_metrics();
        Ok(updated)
    }

    pub fn set_ready(&self, ready: bool) {
        self.inner.ready.store(ready, Ordering::Release);
        self.inner.metrics.ready.set(i64::from(ready));
    }

    pub fn is_ready(&self) -> bool {
        self.inner.ready.load(Ordering::Acquire)
    }

    pub fn cache(&self) -> &LeakyCache {
        &self.inner.cache
    }

    pub fn metrics(&self) -> &Metrics {
        &self.inner.metrics
    }

    /// Adds `bytes` to the unbounded cache and updates metrics.
    pub fn leak(&self, bytes: u64) {
        self.inner.cache.leak(bytes);
        self.sync_cache_metrics();
    }

    fn sync_cache_metrics(&self) {
        let labels = CacheLabels {
            cache: self.faults().cache_name,
        };
        let m = &self.inner.metrics;
        m.cache_bytes
            .get_or_create(&labels)
            .set(to_gauge(self.inner.cache.bytes()));
        m.cache_entries
            .get_or_create(&labels)
            .set(to_gauge(self.inner.cache.len()));
    }
}

pub fn router(state: AppState) -> Router {
    Router::new()
        .route("/", get(index))
        .route("/work", get(work).post(work))
        .route("/healthz", get(healthz))
        .route("/readyz", get(readyz))
        .route("/metrics", get(metrics))
        .route("/admin/config", get(get_config).patch(patch_config))
        .route("/admin/cache/clear", post(clear_cache))
        .layer(middleware::from_fn_with_state(state.clone(), track_http))
        .with_state(state)
}

/// Records request count and latency per matched route.
async fn track_http(State(state): State<AppState>, req: Request, next: Next) -> Response {
    let route = req
        .extensions()
        .get::<MatchedPath>()
        .map_or_else(|| "unmatched".to_owned(), |p| p.as_str().to_owned());
    let method = req.method().to_string();
    let start = Instant::now();
    let resp = next.run(req).await;
    let m = state.metrics();
    m.http_requests
        .get_or_create(&HttpLabels {
            method,
            route: route.clone(),
            status: resp.status().as_u16(),
        })
        .inc();
    m.http_duration
        .get_or_create(&RouteLabels { route })
        .observe(start.elapsed().as_secs_f64());
    resp
}

async fn index(State(state): State<AppState>) -> Json<serde_json::Value> {
    Json(json!({
        "service": state.inner.service,
        "version": env!("CARGO_PKG_VERSION"),
        "uptime_secs": state.inner.started.elapsed().as_secs(),
        "ready": state.is_ready(),
    }))
}

async fn healthz() -> &'static str {
    "ok"
}

async fn readyz(State(state): State<AppState>) -> (StatusCode, &'static str) {
    if state.is_ready() {
        (StatusCode::OK, "ready")
    } else {
        (StatusCode::SERVICE_UNAVAILABLE, "starting")
    }
}

async fn metrics(State(state): State<AppState>) -> impl IntoResponse {
    if let Some(rss) = resident_memory_bytes() {
        state.metrics().resident_memory.set(to_gauge(rss));
    }
    (
        [(
            header::CONTENT_TYPE,
            "application/openmetrics-text; version=1.0.0; charset=utf-8",
        )],
        state.metrics().encode(),
    )
}

async fn get_config(State(state): State<AppState>) -> Json<FaultConfig> {
    Json(state.faults())
}

async fn patch_config(State(state): State<AppState>, Json(patch): Json<FaultPatch>) -> Response {
    match state.update_faults(patch) {
        Ok(cfg) => {
            tracing::warn!(config = %json!(cfg), "fault configuration changed at runtime");
            Json(cfg).into_response()
        }
        Err(e) => (
            StatusCode::BAD_REQUEST,
            Json(json!({ "error": e.to_string() })),
        )
            .into_response(),
    }
}

async fn clear_cache(State(state): State<AppState>) -> StatusCode {
    state.cache().clear();
    state.sync_cache_metrics();
    tracing::info!("cache cleared via admin endpoint");
    StatusCode::NO_CONTENT
}

/// Why a dependency call failed.
#[derive(Debug, PartialEq, Eq)]
enum DependencyFailure {
    Timeout,
    Error(String),
}

async fn call_dependency(state: &AppState, f: &FaultConfig) -> Result<Duration, DependencyFailure> {
    let timeout = Duration::from_millis(f.dependency_timeout_ms);
    let start = Instant::now();
    let result = if let Some(url) = &f.dependency_url {
        match tokio::time::timeout(timeout, state.inner.http.get(url).send()).await {
            Err(_) => Err(DependencyFailure::Timeout),
            Ok(Err(e)) => Err(DependencyFailure::Error(e.to_string())),
            Ok(Ok(resp)) if resp.status().is_success() => Ok(()),
            Ok(Ok(resp)) => Err(DependencyFailure::Error(format!(
                "upstream returned {}",
                resp.status()
            ))),
        }
    } else {
        let latency = Duration::from_millis(f.dependency_latency_ms);
        if latency > timeout {
            tokio::time::sleep(timeout).await;
            Err(DependencyFailure::Timeout)
        } else {
            tokio::time::sleep(latency).await;
            if fastrand::f64() < f.dependency_failure_rate {
                Err(DependencyFailure::Error("connection reset by peer".into()))
            } else {
                Ok(())
            }
        }
    };
    let outcome = match &result {
        Ok(()) => "success",
        Err(DependencyFailure::Timeout) => "timeout",
        Err(DependencyFailure::Error(_)) => "error",
    };
    state
        .metrics()
        .dependency_requests
        .get_or_create(&OutcomeLabels { outcome })
        .inc();
    result.map(|()| start.elapsed())
}

async fn work(State(state): State<AppState>, body: Bytes) -> Response {
    let f = state.faults();
    let request_id = fastrand::u64(..);

    // Latency injection.
    let jitter = if f.latency_jitter_ms > 0 {
        fastrand::u64(0..=f.latency_jitter_ms)
    } else {
        0
    };
    if f.latency_ms + jitter > 0 {
        tokio::time::sleep(Duration::from_millis(f.latency_ms + jitter)).await;
    }

    // Leak proportional to traffic.
    state.leak(f.leak_bytes_per_request);

    // Per-request memory proportional to payload, held for a while.
    let buffer_bytes = (body.len() as f64 * f.request_memory_factor) as usize;
    let buffer = (buffer_bytes > 0).then(|| {
        state
            .metrics()
            .inflight_request_bytes
            .inc_by(to_gauge(buffer_bytes as u64));
        allocate_touched(buffer_bytes)
    });
    if buffer.is_some() && f.request_hold_ms > 0 {
        tokio::time::sleep(Duration::from_millis(f.request_hold_ms)).await;
    }
    if let Some(buf) = buffer {
        state
            .metrics()
            .inflight_request_bytes
            .dec_by(to_gauge(buf.len() as u64));
        drop(buf);
    }

    // Downstream dependency.
    let mut dependency_ms = None;
    if f.has_dependency() {
        match call_dependency(&state, &f).await {
            Ok(took) => dependency_ms = Some(took.as_millis()),
            Err(failure) => {
                let (status, reason) = match &failure {
                    DependencyFailure::Timeout => {
                        (StatusCode::GATEWAY_TIMEOUT, "timeout".to_owned())
                    }
                    DependencyFailure::Error(e) => (StatusCode::BAD_GATEWAY, e.clone()),
                };
                tracing::error!(
                    request_id,
                    dependency = f.dependency_url.as_deref().unwrap_or("simulated-upstream"),
                    timeout_ms = f.dependency_timeout_ms,
                    error = %reason,
                    "dependency call failed"
                );
                return (
                    status,
                    Json(json!({ "error": "dependency failure", "detail": reason })),
                )
                    .into_response();
            }
        }
    }

    // Error injection.
    if f.error_rate > 0.0 && fastrand::f64() < f.error_rate {
        log_failure(&f, request_id);
        return (
            StatusCode::INTERNAL_SERVER_ERROR,
            Json(json!({ "error": "internal error", "request_id": request_id })),
        )
            .into_response();
    }

    match f.log_mode {
        LogMode::Stacktrace => log_failure(&f, request_id),
        LogMode::DebugSpam | LogMode::Normal => {
            tracing::info!(request_id, payload_bytes = body.len(), "request handled");
        }
    }

    Json(json!({
        "status": "ok",
        "request_id": request_id,
        "payload_bytes": body.len(),
        "dependency_ms": dependency_ms,
    }))
    .into_response()
}

/// Error log line; in `stacktrace` mode it carries a long, realistic stack trace.
fn log_failure(f: &FaultConfig, request_id: u64) {
    if f.log_mode == LogMode::Stacktrace {
        tracing::error!(request_id, stacktrace = %fake_stacktrace(), "unhandled exception while processing request");
    } else {
        tracing::error!(request_id, "request failed: injected error");
    }
}

fn fake_stacktrace() -> String {
    const FRAMES: &[&str] = &[
        "com.example.checkout.pricing.PriceResolver.resolve(PriceResolver.java:212)",
        "com.example.checkout.pricing.PriceResolver.lambda$batch$3(PriceResolver.java:148)",
        "java.base/java.util.stream.ReferencePipeline$3$1.accept(ReferencePipeline.java:197)",
        "java.base/java.util.ArrayList$ArrayListSpliterator.forEachRemaining(ArrayList.java:1625)",
        "java.base/java.util.stream.AbstractPipeline.copyInto(AbstractPipeline.java:509)",
        "com.example.checkout.cart.CartService.total(CartService.java:87)",
        "com.example.checkout.api.CheckoutController.checkout(CheckoutController.java:54)",
        "org.springframework.web.servlet.FrameworkServlet.service(FrameworkServlet.java:885)",
        "jakarta.servlet.http.HttpServlet.service(HttpServlet.java:658)",
        "org.apache.catalina.core.ApplicationFilterChain.doFilter(ApplicationFilterChain.java:166)",
        "org.apache.tomcat.util.net.NioEndpoint$SocketProcessor.doRun(NioEndpoint.java:1744)",
        "java.base/java.lang.Thread.run(Thread.java:1583)",
    ];
    let mut s = String::from(
        "java.lang.NullPointerException: Cannot invoke \"java.math.BigDecimal.multiply(java.math.BigDecimal)\" because \"discount\" is null",
    );
    for frame in FRAMES.iter().cycle().take(36) {
        s.push_str("\n\tat ");
        s.push_str(frame);
    }
    s
}

/// Spawns the time-driven faults: leak ticker, debug log flood, scheduled crash.
pub fn spawn_background(state: &AppState) {
    let leak_state = state.clone();
    tokio::spawn(async move {
        let mut tick = tokio::time::interval(Duration::from_secs(1));
        let mut last_report = Instant::now();
        loop {
            tick.tick().await;
            let f = leak_state.faults();
            leak_state.leak(f.leak_bytes_per_sec);
            if f.leak_bytes_per_sec > 0 && last_report.elapsed() >= Duration::from_secs(30) {
                last_report = Instant::now();
                tracing::info!(
                    cache = %f.cache_name,
                    entries = leak_state.cache().len(),
                    bytes = leak_state.cache().bytes(),
                    "{} size={} entries",
                    f.cache_name,
                    leak_state.cache().len()
                );
            }
        }
    });

    let spam_state = state.clone();
    tokio::spawn(async move {
        let mut seq: u64 = 0;
        loop {
            let f = spam_state.faults();
            if f.log_mode != LogMode::DebugSpam || f.log_spam_lines_per_sec == 0 {
                tokio::time::sleep(Duration::from_millis(500)).await;
                continue;
            }
            let lines = f.log_spam_lines_per_sec;
            for _ in 0..lines {
                seq += 1;
                tracing::debug!(
                    seq,
                    pool = "orders-db",
                    active = seq % 17,
                    idle = 20 - (seq % 17),
                    "connection pool stats"
                );
            }
            spam_state.metrics().log_spam_lines.inc_by(u64::from(lines));
            tokio::time::sleep(Duration::from_secs(1)).await;
        }
    });

    if let Some(secs) = state.faults().crash_after_secs {
        tokio::spawn(async move {
            tokio::time::sleep(Duration::from_secs(secs)).await;
            tracing::error!(
                after_secs = secs,
                "fatal: simulated crash, exiting with status 1"
            );
            std::process::exit(1);
        });
    }
}

#[cfg(test)]
mod tests {
    use axum::body::Body;
    use axum::http::Request;
    use http_body_util::BodyExt;
    use tower::ServiceExt;

    use super::*;

    fn app(faults: FaultConfig) -> (AppState, Router) {
        let state = AppState::new("test", faults, LogControl::default());
        (state.clone(), router(state))
    }

    async fn call(
        router: &Router,
        method: &str,
        uri: &str,
        body: impl Into<Body>,
    ) -> (StatusCode, String) {
        let req = Request::builder()
            .method(method)
            .uri(uri)
            .header(header::CONTENT_TYPE, "application/json")
            .body(body.into())
            .unwrap();
        let resp = router.clone().oneshot(req).await.unwrap();
        let status = resp.status();
        let bytes = resp.into_body().collect().await.unwrap().to_bytes();
        (status, String::from_utf8_lossy(&bytes).into_owned())
    }

    #[tokio::test]
    async fn health_and_readiness() {
        let (state, r) = app(FaultConfig::default());
        assert_eq!(
            call(&r, "GET", "/healthz", Body::empty()).await.0,
            StatusCode::OK
        );
        assert_eq!(
            call(&r, "GET", "/readyz", Body::empty()).await.0,
            StatusCode::SERVICE_UNAVAILABLE
        );
        state.set_ready(true);
        assert_eq!(
            call(&r, "GET", "/readyz", Body::empty()).await.0,
            StatusCode::OK
        );
    }

    #[tokio::test]
    async fn error_rate_one_always_fails_and_is_counted() {
        let (_, r) = app(FaultConfig {
            error_rate: 1.0,
            ..FaultConfig::default()
        });
        for _ in 0..3 {
            assert_eq!(
                call(&r, "GET", "/work", Body::empty()).await.0,
                StatusCode::INTERNAL_SERVER_ERROR
            );
        }
        let (_, metrics) = call(&r, "GET", "/metrics", Body::empty()).await;
        assert!(
            metrics.contains(r#"http_requests_total{method="GET",route="/work",status="500"} 3"#),
            "{metrics}"
        );
    }

    #[tokio::test]
    async fn leak_per_request_grows_cache() {
        let (state, r) = app(FaultConfig {
            leak_bytes_per_request: 4096,
            ..FaultConfig::default()
        });
        for _ in 0..5 {
            assert_eq!(call(&r, "POST", "/work", "{}").await.0, StatusCode::OK);
        }
        assert_eq!(state.cache().bytes(), 5 * 4096);
        let (_, metrics) = call(&r, "GET", "/metrics", Body::empty()).await;
        assert!(
            metrics.contains(r#"faulty_cache_bytes{cache="price-cache"} 20480"#),
            "{metrics}"
        );
        assert_eq!(
            call(&r, "POST", "/admin/cache/clear", Body::empty())
                .await
                .0,
            StatusCode::NO_CONTENT
        );
        assert!(state.cache().is_empty());
    }

    #[tokio::test]
    async fn per_request_memory_is_released() {
        let (state, r) = app(FaultConfig {
            request_memory_factor: 10.0,
            request_hold_ms: 1,
            ..FaultConfig::default()
        });
        let (status, body) = call(&r, "POST", "/work", vec![b'x'; 1000]).await;
        assert_eq!(status, StatusCode::OK);
        assert!(body.contains(r#""payload_bytes":1000"#));
        assert_eq!(state.metrics().inflight_request_bytes.get(), 0);
    }

    #[tokio::test]
    async fn simulated_dependency_timeout_and_failure() {
        let (_, r) = app(FaultConfig {
            dependency_latency_ms: 50,
            dependency_timeout_ms: 10,
            ..FaultConfig::default()
        });
        assert_eq!(
            call(&r, "GET", "/work", Body::empty()).await.0,
            StatusCode::GATEWAY_TIMEOUT
        );

        let (_, r) = app(FaultConfig {
            dependency_failure_rate: 1.0,
            ..FaultConfig::default()
        });
        assert_eq!(
            call(&r, "GET", "/work", Body::empty()).await.0,
            StatusCode::BAD_GATEWAY
        );
        let (_, metrics) = call(&r, "GET", "/metrics", Body::empty()).await;
        assert!(
            metrics.contains(r#"faulty_dependency_requests_total{outcome="error"} 1"#),
            "{metrics}"
        );
    }

    #[tokio::test]
    async fn admin_config_round_trip_and_validation() {
        let (state, r) = app(FaultConfig::default());
        let (status, body) = call(
            &r,
            "PATCH",
            "/admin/config",
            r#"{"latency_ms":5,"cache_name":"output-buffer"}"#,
        )
        .await;
        assert_eq!(status, StatusCode::OK, "{body}");
        assert_eq!(state.faults().latency_ms, 5);
        let (_, metrics) = call(&r, "GET", "/metrics", Body::empty()).await;
        assert!(metrics.contains(r#"faulty_cache_bytes{cache="output-buffer"} 0"#));
        assert!(!metrics.contains(r#"cache="price-cache""#));

        let (status, body) = call(&r, "PATCH", "/admin/config", r#"{"error_rate":7}"#).await;
        assert_eq!(status, StatusCode::BAD_REQUEST);
        assert!(body.contains("error_rate"));

        let (status, body) = call(&r, "GET", "/admin/config", Body::empty()).await;
        assert_eq!(status, StatusCode::OK);
        let cfg: FaultConfig = serde_json::from_str(&body).unwrap();
        assert_eq!(cfg.latency_ms, 5);
    }

    #[tokio::test]
    async fn real_dependency_is_called() {
        // A second faulty-app instance acts as the downstream.
        let (_, upstream) = app(FaultConfig {
            error_rate: 1.0,
            ..FaultConfig::default()
        });
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        tokio::spawn(async move { axum::serve(listener, upstream).await.unwrap() });

        let (_, r) = app(FaultConfig {
            dependency_url: Some(format!("http://{addr}/work")),
            ..FaultConfig::default()
        });
        let (status, body) = call(&r, "GET", "/work", Body::empty()).await;
        assert_eq!(status, StatusCode::BAD_GATEWAY);
        assert!(body.contains("500"), "{body}");
    }

    #[test]
    fn stacktrace_is_long() {
        assert!(fake_stacktrace().lines().count() > 30);
    }
}
