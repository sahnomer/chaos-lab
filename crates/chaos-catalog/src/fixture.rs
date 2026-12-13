//! Offline evidence formats stored in `fixtures/<variant>/`.
//!
//! These types are the contract between tools that *produce* evidence (`chaosctl snapshot`)
//! and tools that *consume* it (diagnosis engines, eval harnesses).

use std::collections::BTreeMap;
use std::fmt;

use serde::de::{self, SeqAccess, Visitor};
use serde::ser::SerializeTuple;
use serde::{Deserialize, Deserializer, Serialize, Serializer};
use serde_json::{Map, Value};

/// `k8s.json`: a flat list of Kubernetes objects (Events included), real API shapes.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct K8sSnapshot {
    pub items: Vec<Value>,
}

/// One line of `logs.jsonl`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct LogRecord {
    /// RFC 3339 timestamp.
    pub ts: String,
    /// Where the line came from, e.g. `shop/checkout-api-7c9f8d6b5-x2k4p/app`.
    pub source: String,
    pub level: String,
    pub message: String,
    /// Any extra structured fields are preserved.
    #[serde(flatten)]
    pub extra: Map<String, Value>,
}

/// `metrics.json`: Prometheus-style time series.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct MetricsFile {
    pub series: Vec<Series>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Series {
    pub name: String,
    #[serde(default)]
    pub labels: BTreeMap<String, String>,
    pub points: Vec<Point>,
}

/// A `[unix_ts, value]` pair. Integral values serialise without a trailing `.0`
/// so captured fixtures stay byte-identical to hand-written ones.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Point {
    pub ts: f64,
    pub value: f64,
}

impl Point {
    pub fn new(ts: f64, value: f64) -> Self {
        Self { ts, value }
    }
}

fn serialize_number<S: SerializeTuple>(seq: &mut S, v: f64) -> Result<(), S::Error> {
    // 2^53: the largest range in which every integer is exactly representable as f64.
    const MAX_EXACT: f64 = 9_007_199_254_740_992.0;
    if v.fract() == 0.0 && v.abs() < MAX_EXACT {
        seq.serialize_element(&(v as i64))
    } else {
        seq.serialize_element(&v)
    }
}

impl Serialize for Point {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        let mut seq = serializer.serialize_tuple(2)?;
        serialize_number(&mut seq, self.ts)?;
        serialize_number(&mut seq, self.value)?;
        seq.end()
    }
}

impl<'de> Deserialize<'de> for Point {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        struct PointVisitor;
        impl<'de> Visitor<'de> for PointVisitor {
            type Value = Point;
            fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str("a [unix_ts, value] pair of numbers")
            }
            fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Point, A::Error> {
                let ts: f64 = seq
                    .next_element()?
                    .ok_or_else(|| de::Error::invalid_length(0, &self))?;
                let value: f64 = seq
                    .next_element()?
                    .ok_or_else(|| de::Error::invalid_length(1, &self))?;
                if seq.next_element::<de::IgnoredAny>()?.is_some() {
                    return Err(de::Error::invalid_length(3, &self));
                }
                Ok(Point { ts, value })
            }
        }
        deserializer.deserialize_tuple(2, PointVisitor)
    }
}

/// Every evidence file the schema knows about.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum FixtureKind {
    K8s,
    Logs,
    Metrics,
    CloudTrail,
    Aws,
    TerraformPlan,
    Alert,
    Requirements,
    Expected,
}

impl FixtureKind {
    pub const ALL: [Self; 9] = [
        Self::K8s,
        Self::Logs,
        Self::Metrics,
        Self::CloudTrail,
        Self::Aws,
        Self::TerraformPlan,
        Self::Alert,
        Self::Requirements,
        Self::Expected,
    ];

    pub fn file_name(self) -> &'static str {
        match self {
            Self::K8s => "k8s.json",
            Self::Logs => "logs.jsonl",
            Self::Metrics => "metrics.json",
            Self::CloudTrail => "cloudtrail.jsonl",
            Self::Aws => "aws.json",
            Self::TerraformPlan => "terraform-plan.json",
            Self::Alert => "alert.json",
            Self::Requirements => "requirements.yaml",
            Self::Expected => "expected.json",
        }
    }

    pub fn from_file_name(name: &str) -> Option<Self> {
        Self::ALL.into_iter().find(|k| k.file_name() == name)
    }

    /// Checks that `text` matches this file's format. Returns a human-readable reason on failure.
    pub fn check(self, text: &str) -> Result<(), String> {
        match self {
            Self::K8s => check_k8s(text),
            Self::Logs => check_jsonl(text, |line| {
                serde_json::from_str::<LogRecord>(line)
                    .map(drop)
                    .map_err(|e| format!("not a {{ts, source, level, message}} record: {e}"))
            }),
            Self::CloudTrail => check_jsonl(text, |line| {
                let v: Value = serde_json::from_str(line).map_err(|e| e.to_string())?;
                for field in ["eventTime", "eventSource", "eventName"] {
                    if v.get(field).is_none() {
                        return Err(format!("CloudTrail record missing `{field}`"));
                    }
                }
                Ok(())
            }),
            Self::Metrics => serde_json::from_str::<MetricsFile>(text)
                .map(drop)
                .map_err(|e| e.to_string()),
            Self::Aws => match serde_json::from_str::<Value>(text).map_err(|e| e.to_string())? {
                Value::Object(_) => Ok(()),
                _ => Err("expected an object keyed by \"service:Operation\"".into()),
            },
            Self::TerraformPlan | Self::Alert => serde_json::from_str::<Value>(text)
                .map(drop)
                .map_err(|e| e.to_string()),
            Self::Requirements => serde_yaml_ng::from_str::<serde_yaml_ng::Value>(text)
                .map(drop)
                .map_err(|e| e.to_string()),
            Self::Expected => serde_json::from_str::<crate::Expected>(text)
                .map(drop)
                .map_err(|e| e.to_string()),
        }
    }
}

fn check_k8s(text: &str) -> Result<(), String> {
    let snap: K8sSnapshot = serde_json::from_str(text).map_err(|e| e.to_string())?;
    for (i, item) in snap.items.iter().enumerate() {
        let kind = item.get("kind").and_then(Value::as_str);
        let name = item.pointer("/metadata/name").and_then(Value::as_str);
        match (kind, name) {
            (Some(_), Some(_)) => {}
            (None, _) => return Err(format!("items[{i}] has no `kind`")),
            (_, None) => return Err(format!("items[{i}] has no `metadata.name`")),
        }
    }
    Ok(())
}

fn check_jsonl(text: &str, check_line: impl Fn(&str) -> Result<(), String>) -> Result<(), String> {
    for (n, line) in text.lines().enumerate() {
        if line.trim().is_empty() {
            continue;
        }
        check_line(line).map_err(|e| format!("line {}: {e}", n + 1))?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn point_round_trips_and_keeps_integers_integral() {
        let p = Point::new(1_764_583_331.0, 201_326_592.0);
        assert_eq!(serde_json::to_string(&p).unwrap(), "[1764583331,201326592]");
        let frac = Point::new(1_764_583_331.5, 0.25);
        let s = serde_json::to_string(&frac).unwrap();
        assert_eq!(s, "[1764583331.5,0.25]");
        assert_eq!(serde_json::from_str::<Point>(&s).unwrap(), frac);
        assert!(serde_json::from_str::<Point>("[1,2,3]").is_err());
        assert!(serde_json::from_str::<Point>("[1]").is_err());
    }

    #[test]
    fn log_record_keeps_extra_fields() {
        let line = r#"{"ts":"2026-12-01T10:02:12Z","source":"a/b/c","level":"info","message":"hi","previous":true}"#;
        let rec: LogRecord = serde_json::from_str(line).unwrap();
        assert_eq!(rec.extra.get("previous"), Some(&Value::Bool(true)));
        assert_eq!(
            serde_json::to_value(&rec).unwrap(),
            serde_json::from_str::<Value>(line).unwrap()
        );
    }

    #[test]
    fn format_checks() {
        assert!(FixtureKind::K8s.check(r#"{"items":[]}"#).is_ok());
        assert!(
            FixtureKind::K8s
                .check(r#"{"items":[{"metadata":{"name":"x"}}]}"#)
                .unwrap_err()
                .contains("kind")
        );
        assert!(FixtureKind::Logs.check("\n").is_ok());
        assert!(
            FixtureKind::Logs
                .check(r#"{"ts":"t","source":"s","level":"info"}"#)
                .unwrap_err()
                .starts_with("line 1")
        );
        assert!(
            FixtureKind::Metrics
                .check(r#"{"series":[{"name":"m","labels":{},"points":[[1,2]]}]}"#)
                .is_ok()
        );
        assert!(FixtureKind::Aws.check("[]").is_err());
        assert!(
            FixtureKind::CloudTrail
                .check(r#"{"eventTime":"t","eventSource":"s"}"#)
                .is_err()
        );
        assert_eq!(
            FixtureKind::from_file_name("logs.jsonl"),
            Some(FixtureKind::Logs)
        );
    }
}
