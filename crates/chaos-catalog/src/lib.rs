//! # chaos-catalog
//!
//! Typed access to the devops-ultimate **scenario catalog** (`scenarios/`): one symptom,
//! many root causes. Provides
//!
//! * [`model`]: `scenario.yaml` and `expected.json` types,
//! * [`fixture`]: offline evidence formats (`k8s.json`, `logs.jsonl`, `metrics.json`, ...),
//! * [`catalog`]: discovery and loading.
//!
//! Other tools (diagnosis engines, eval harnesses) can depend on this crate to read the
//! same fixtures `chaosctl snapshot` writes.

pub mod catalog;
pub mod fixture;
pub mod model;

pub use catalog::{Catalog, CatalogError, ScenarioEntry};
pub use fixture::{FixtureKind, K8sSnapshot, LogRecord, MetricsFile, Point, Series};
pub use model::{Expected, LIVE_INJECT_EKS_ONLY, Scenario, Severity, Variant};
