//! Prometheus range queries -> `metrics.json`.
//!
//! Two transports implement [`MetricsSource`]: plain HTTP (`--prometheus-url`, e.g. the lab's
//! `localhost:9090` `NodePort`) and the Kubernetes API-server service proxy
//! (`--prometheus-service ns/name:port`, no port-forward needed, works on EKS too).

use std::collections::BTreeMap;
use std::future::Future;
use std::time::Duration;

use anyhow::{Context, Result, bail};
use chaos_catalog::{Point, Series};
use jiff::Timestamp;
use serde::Deserialize;

/// A query window.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Window {
    pub start: Timestamp,
    pub end: Timestamp,
    pub step: Duration,
}

impl Window {
    /// `since` before `end`, with a step that yields at most ~240 points (min 15s).
    pub fn ending_at(end: Timestamp, since: Duration, step: Option<Duration>) -> Result<Self> {
        let span = jiff::SignedDuration::try_from(since).context("--since too large")?;
        let start = end.checked_sub(span).context("--since too large")?;
        let step = step.unwrap_or_else(|| (since / 240).max(Duration::from_secs(15)));
        Ok(Self { start, end, step })
    }

    fn query_string(&self, promql: &str) -> String {
        form_urlencoded::Serializer::new(String::new())
            .append_pair("query", promql)
            .append_pair("start", &self.start.as_second().to_string())
            .append_pair("end", &self.end.as_second().to_string())
            .append_pair("step", &format!("{}s", self.step.as_secs().max(1)))
            .finish()
    }
}

/// A named `PromQL` query; `{namespace}` in the expression is substituted.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct NamedQuery {
    pub name: String,
    pub expr: String,
}

impl NamedQuery {
    pub fn new(name: impl Into<String>, expr: impl Into<String>) -> Self {
        Self {
            name: name.into(),
            expr: expr.into(),
        }
    }

    pub fn render(&self, namespace: &str) -> String {
        self.expr.replace("{namespace}", namespace)
    }
}

impl std::str::FromStr for NamedQuery {
    type Err = String;
    /// `name=promql`
    fn from_str(s: &str) -> Result<Self, Self::Err> {
        let (name, expr) = s
            .split_once('=')
            .ok_or_else(|| format!("expected NAME=PROMQL, got `{s}`"))?;
        if name.trim().is_empty() || expr.trim().is_empty() {
            return Err(format!("expected NAME=PROMQL, got `{s}`"));
        }
        Ok(Self::new(name.trim(), expr.trim()))
    }
}

/// The default evidence set: what an SRE pulls up first for pod-level incidents.
/// Series names match those used by hand-written fixtures.
pub fn default_queries() -> Vec<NamedQuery> {
    [
        (
            "container_memory_working_set_bytes",
            r#"container_memory_working_set_bytes{namespace="{namespace}",container!="",container!="POD"}"#,
        ),
        (
            "container_cpu_usage_cores",
            r#"sum by (namespace, pod, container) (rate(container_cpu_usage_seconds_total{namespace="{namespace}",container!="",container!="POD"}[2m]))"#,
        ),
        (
            "kube_pod_container_resource_limits_memory_bytes",
            r#"kube_pod_container_resource_limits{namespace="{namespace}",resource="memory"}"#,
        ),
        (
            "kube_pod_container_status_restarts_total",
            r#"kube_pod_container_status_restarts_total{namespace="{namespace}"}"#,
        ),
        (
            "http_requests_per_second",
            r#"sum by (namespace, pod) (rate(http_requests_total{namespace="{namespace}"}[1m]))"#,
        ),
        (
            "http_error_ratio",
            r#"sum by (namespace, pod) (rate(http_requests_total{namespace="{namespace}",status=~"5.."}[1m])) / sum by (namespace, pod) (rate(http_requests_total{namespace="{namespace}"}[1m]))"#,
        ),
        ("faulty_cache_bytes", r#"faulty_cache_bytes{namespace="{namespace}"}"#),
    ]
    .into_iter()
    .map(|(n, e)| NamedQuery::new(n, e))
    .collect()
}

/// Anything that can answer a Prometheus `query_range`.
pub trait MetricsSource {
    /// Returns the raw JSON body of `/api/v1/query_range`.
    fn query_range_raw(
        &self,
        promql: &str,
        window: &Window,
    ) -> impl Future<Output = Result<String>> + Send;
}

/// Runs a named query and converts the matrix into fixture series.
pub async fn query<M: MetricsSource + Sync>(
    source: &M,
    q: &NamedQuery,
    namespace: &str,
    window: &Window,
) -> Result<Vec<Series>> {
    let body = source
        .query_range_raw(&q.render(namespace), window)
        .await
        .with_context(|| format!("querying `{}`", q.name))?;
    parse_matrix(&q.name, &body)
}

#[derive(Debug, Deserialize)]
struct PromResponse {
    status: String,
    #[serde(default)]
    data: Option<PromData>,
    #[serde(default)]
    error: Option<String>,
    #[serde(default, rename = "errorType")]
    error_type: Option<String>,
}

#[derive(Debug, Deserialize)]
struct PromData {
    #[serde(rename = "resultType")]
    result_type: String,
    result: Vec<PromSample>,
}

#[derive(Debug, Deserialize)]
struct PromSample {
    metric: BTreeMap<String, String>,
    #[serde(default)]
    values: Vec<(f64, String)>,
}

/// Parses a Prometheus HTTP API `matrix` response. Non-finite samples (NaN, ±Inf) are dropped
/// because JSON cannot represent them.
pub fn parse_matrix(name: &str, body: &str) -> Result<Vec<Series>> {
    let resp: PromResponse = serde_json::from_str(body).context("decoding Prometheus response")?;
    if resp.status != "success" {
        bail!(
            "Prometheus error ({}): {}",
            resp.error_type.unwrap_or_default(),
            resp.error.unwrap_or_default()
        );
    }
    let data = resp.data.context("Prometheus response has no data")?;
    if data.result_type != "matrix" {
        bail!("expected a matrix result, got `{}`", data.result_type);
    }
    Ok(data
        .result
        .into_iter()
        .map(|sample| {
            let mut labels = sample.metric;
            labels.remove("__name__");
            let points = sample
                .values
                .into_iter()
                .filter_map(|(ts, v)| {
                    v.parse::<f64>()
                        .ok()
                        .filter(|v| v.is_finite())
                        .map(|v| Point::new(ts, v))
                })
                .collect();
            Series {
                name: name.to_owned(),
                labels,
                points,
            }
        })
        .filter(|s| !s.points.is_empty())
        .collect())
}

/// Direct HTTP access, e.g. `http://localhost:9090`.
#[derive(Debug, Clone)]
pub struct HttpPrometheus {
    base: String,
    http: reqwest::Client,
}

impl HttpPrometheus {
    pub fn new(base: &str) -> Result<Self> {
        let http = reqwest::Client::builder()
            .timeout(Duration::from_secs(30))
            .build()
            .context("building HTTP client")?;
        Ok(Self {
            base: base.trim_end_matches('/').to_owned(),
            http,
        })
    }
}

impl MetricsSource for HttpPrometheus {
    async fn query_range_raw(&self, promql: &str, window: &Window) -> Result<String> {
        let url = format!(
            "{}/api/v1/query_range?{}",
            self.base,
            window.query_string(promql)
        );
        let resp = self.http.get(url).send().await?;
        // Prometheus returns a JSON error body for 4xx, so read it either way.
        Ok(resp.text().await?)
    }
}

/// Access through the API server: `/api/v1/namespaces/{ns}/services/{svc}:{port}/proxy/...`.
#[derive(Clone)]
pub struct ServiceProxyPrometheus {
    client: kube::Client,
    path_prefix: String,
}

impl std::fmt::Debug for ServiceProxyPrometheus {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("ServiceProxyPrometheus")
            .field("path_prefix", &self.path_prefix)
            .finish_non_exhaustive()
    }
}

impl ServiceProxyPrometheus {
    /// `spec` is `namespace/service:port`.
    pub fn new(client: kube::Client, spec: &str) -> Result<Self> {
        Ok(Self {
            client,
            path_prefix: proxy_prefix(spec)?,
        })
    }
}

fn proxy_prefix(spec: &str) -> Result<String> {
    let parsed = spec
        .split_once('/')
        .and_then(|(ns, rest)| rest.split_once(':').map(|(svc, port)| (ns, svc, port)))
        .filter(|(ns, svc, port)| !ns.is_empty() && !svc.is_empty() && port.parse::<u16>().is_ok());
    let Some((ns, svc, port)) = parsed else {
        bail!("expected NAMESPACE/SERVICE:PORT, got `{spec}`");
    };
    Ok(format!(
        "/api/v1/namespaces/{ns}/services/{svc}:{port}/proxy"
    ))
}

impl MetricsSource for ServiceProxyPrometheus {
    async fn query_range_raw(&self, promql: &str, window: &Window) -> Result<String> {
        let uri = format!(
            "{}/api/v1/query_range?{}",
            self.path_prefix,
            window.query_string(promql)
        );
        let req = http::Request::get(uri)
            .body(Vec::new())
            .context("building proxy request")?;
        Ok(self.client.request_text(req).await?)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const MATRIX: &str = r#"{"status":"success","data":{"resultType":"matrix","result":[
        {"metric":{"__name__":"container_memory_working_set_bytes","namespace":"shop","pod":"p","container":"app"},
         "values":[[1764583331,"201326592"],[1764583346.5,"NaN"],[1764583361,"251658240"]]},
        {"metric":{"pod":"empty"},"values":[[1764583331,"+Inf"]]}]}}"#;

    #[test]
    fn parses_matrix_and_drops_non_finite() {
        let series = parse_matrix("mem", MATRIX).unwrap();
        assert_eq!(
            series.len(),
            1,
            "series with only non-finite points are dropped"
        );
        let s = &series[0];
        assert_eq!(s.name, "mem");
        assert!(!s.labels.contains_key("__name__"));
        assert_eq!(s.labels["pod"], "p");
        assert_eq!(
            s.points,
            vec![
                Point::new(1_764_583_331.0, 201_326_592.0),
                Point::new(1_764_583_361.0, 251_658_240.0)
            ]
        );
    }

    #[test]
    fn surfaces_prometheus_errors() {
        let err = parse_matrix(
            "x",
            r#"{"status":"error","errorType":"bad_data","error":"parse error at char 3"}"#,
        )
        .unwrap_err();
        assert!(err.to_string().contains("bad_data"));
        assert!(
            parse_matrix(
                "x",
                r#"{"status":"success","data":{"resultType":"vector","result":[]}}"#
            )
            .is_err()
        );
    }

    #[test]
    fn window_and_query_string() {
        let end: Timestamp = "2026-12-01T11:00:00Z".parse().unwrap();
        let w = Window::ending_at(end, Duration::from_secs(3600), None).unwrap();
        assert_eq!(w.step, Duration::from_secs(15));
        assert_eq!(w.start.to_string(), "2026-12-01T10:00:00Z");
        let w = Window::ending_at(end, Duration::from_hours(6), None).unwrap();
        assert_eq!(w.step, Duration::from_secs(90));
        let qs = w.query_string(r#"up{namespace="shop"}"#);
        assert!(
            qs.starts_with("query=up%7Bnamespace%3D%22shop%22%7D&start="),
            "{qs}"
        );
        assert!(qs.ends_with("&step=90s"));
    }

    #[test]
    fn named_queries() {
        let q: NamedQuery = "rss=process_resident_memory_bytes{namespace=\"{namespace}\"}"
            .parse()
            .unwrap();
        assert_eq!(
            q.render("shop"),
            "process_resident_memory_bytes{namespace=\"shop\"}"
        );
        assert!("nope".parse::<NamedQuery>().is_err());
        assert!(
            default_queries()
                .iter()
                .all(|q| q.expr.contains("{namespace}"))
        );
    }

    #[test]
    fn http_client_builds_with_the_single_tls_provider() {
        // Panics if rustls cannot pick a crypto provider (kube and reqwest must agree on one).
        HttpPrometheus::new("https://prometheus.example.com/").unwrap();
    }

    #[test]
    fn service_proxy_spec() {
        assert_eq!(
            proxy_prefix("monitoring/kps-prometheus:9090").unwrap(),
            "/api/v1/namespaces/monitoring/services/kps-prometheus:9090/proxy"
        );
        assert!(proxy_prefix("monitoring/prom").is_err());
        assert!(proxy_prefix("prom:9090").is_err());
        assert!(proxy_prefix("monitoring/prom:http").is_err());
    }
}
