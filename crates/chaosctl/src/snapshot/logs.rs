//! Turning kubelet log lines (`<RFC3339Nano> <payload>`) into `logs.jsonl` records.

use chaos_catalog::LogRecord;
use jiff::Timestamp;
use serde_json::{Map, Value};

const LEVEL_KEYS: &[&str] = &["level", "severity", "lvl", "log.level"];
const MESSAGE_KEYS: &[&str] = &["message", "msg", "log"];
const TIMESTAMP_KEYS: &[&str] = &["timestamp", "ts", "time", "@timestamp"];

/// Normalises an RFC 3339 timestamp to millisecond precision UTC (`...T10:02:12.123Z`) so that
/// records from different containers sort correctly as strings.
pub fn normalize_ts(raw: &str) -> Option<String> {
    let ts: Timestamp = raw.parse().ok()?;
    Some(ts.strftime("%Y-%m-%dT%H:%M:%S%.3fZ").to_string())
}

/// Parses one line of `kubectl logs --timestamps` output.
pub fn parse_line(line: &str, source: &str, previous: bool) -> Option<LogRecord> {
    let line = line.trim_end();
    if line.is_empty() {
        return None;
    }
    let (ts, payload) = match line.split_once(' ') {
        Some((head, rest)) => match normalize_ts(head) {
            Some(ts) => (ts, rest),
            None => (String::new(), line),
        },
        None => (normalize_ts(line)?, ""),
    };

    let mut extra = Map::new();
    let (level, message) = match serde_json::from_str::<Value>(payload) {
        Ok(Value::Object(mut obj)) => {
            let level = take_first_str(&mut obj, LEVEL_KEYS).map(|l| l.to_lowercase());
            let message = take_first_str(&mut obj, MESSAGE_KEYS)
                .or_else(|| {
                    // tracing-subscriber JSON without flatten_event: {"fields":{"message":..}}
                    obj.get_mut("fields")
                        .and_then(Value::as_object_mut)
                        .and_then(|f| take_first_str(f, MESSAGE_KEYS))
                })
                .unwrap_or_default();
            for key in TIMESTAMP_KEYS {
                obj.remove(*key);
            }
            extra = obj;
            (
                level.unwrap_or_else(|| infer_level(&message).to_owned()),
                message,
            )
        }
        _ => (infer_level(payload).to_owned(), payload.to_owned()),
    };
    if previous {
        extra.insert("previous".into(), Value::Bool(true));
    }
    Some(LogRecord {
        ts,
        source: source.to_owned(),
        level: normalize_level(&level).to_owned(),
        message,
        extra,
    })
}

fn take_first_str(obj: &mut Map<String, Value>, keys: &[&str]) -> Option<String> {
    keys.iter().find_map(|k| match obj.remove(*k) {
        Some(Value::String(s)) => Some(s),
        Some(other) => {
            obj.insert((*k).to_owned(), other);
            None
        }
        None => None,
    })
}

fn normalize_level(level: &str) -> &str {
    match level {
        "warning" | "warn" => "warn",
        "err" | "error" | "fatal" | "critical" | "panic" => "error",
        "dbg" | "debug" | "trace" => "debug",
        "information" | "info" | "notice" => "info",
        other => other,
    }
}

/// Best-effort level for unstructured text.
fn infer_level(text: &str) -> &'static str {
    let upper = text.to_ascii_uppercase();
    if [
        "ERROR",
        "FATAL",
        "PANIC",
        "EXCEPTION",
        "TRACEBACK",
        "EXEC FORMAT ERROR",
    ]
    .iter()
    .any(|k| upper.contains(k))
    {
        "error"
    } else if upper.contains("WARN") {
        "warn"
    } else if upper.contains("DEBUG") {
        "debug"
    } else {
        "info"
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const SRC: &str = "shop/checkout-api-7c9f8d6b5-x2k4p/app";

    #[test]
    fn parses_faulty_app_json() {
        let line = r#"2026-12-01T10:02:12.123456789Z {"timestamp":"2026-12-01T10:02:12.123Z","level":"INFO","message":"server listening","target":"faulty_app","addr":"0.0.0.0:8080"}"#;
        let r = parse_line(line, SRC, false).unwrap();
        assert_eq!(r.ts, "2026-12-01T10:02:12.123Z");
        assert_eq!(r.level, "info");
        assert_eq!(r.message, "server listening");
        assert_eq!(r.extra["addr"], "0.0.0.0:8080");
        assert!(!r.extra.contains_key("timestamp"));
    }

    #[test]
    fn parses_nested_fields_and_plain_text() {
        let r = parse_line(
            r#"2026-12-01T10:02:12Z {"level":"WARN","fields":{"message":"slow"}}"#,
            SRC,
            true,
        )
        .unwrap();
        assert_eq!((r.level.as_str(), r.message.as_str()), ("warn", "slow"));
        assert_eq!(r.extra["previous"], true);
        assert_eq!(r.ts, "2026-12-01T10:02:12.000Z");

        let r = parse_line(
            "2026-12-01T10:02:13.5Z exec /usr/local/bin/app: exec format error",
            SRC,
            false,
        )
        .unwrap();
        assert_eq!(r.level, "error");
        assert_eq!(r.message, "exec /usr/local/bin/app: exec format error");
        assert_eq!(r.ts, "2026-12-01T10:02:13.500Z");
    }

    #[test]
    fn tolerates_missing_timestamp_and_blank_lines() {
        assert!(parse_line("   ", SRC, false).is_none());
        let r = parse_line("WARNING: no timestamp here", SRC, false).unwrap();
        assert_eq!(r.ts, "");
        assert_eq!(r.level, "warn");
    }
}
