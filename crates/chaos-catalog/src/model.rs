//! Typed model of `scenario.yaml` and `expected.json` (see `scenarios/SCHEMA.md`).

use std::fmt;

use serde::{Deserialize, Serialize};

/// Scenario categories allowed by the schema.
pub const CATEGORIES: &[&str] = &[
    "kubernetes",
    "aws",
    "network",
    "cost",
    "security",
    "observability",
    "llm",
    "architecture",
];

/// How bad the problem is for the business when it happens.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Severity {
    Low,
    Medium,
    High,
    Critical,
}

impl fmt::Display for Severity {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let s = match self {
            Self::Low => "low",
            Self::Medium => "medium",
            Self::High => "high",
            Self::Critical => "critical",
        };
        f.write_str(s)
    }
}

/// A problem with one shared symptom and several possible root causes.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Scenario {
    pub id: String,
    pub title: String,
    pub category: String,
    pub severity: Severity,
    #[serde(default)]
    pub symptoms: Vec<String>,
    #[serde(default)]
    pub tags: Vec<String>,
    #[serde(default)]
    pub consumers: Vec<String>,
    /// Opt-out of the distinct-root-causes rule, with the reason. For scenarios whose variants
    /// intentionally share a root cause and differ in another dimension (context-dependent
    /// severity, the same flaw across providers).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub allow_shared_root_causes: Option<String>,
    pub variants: Vec<Variant>,
}

impl Scenario {
    /// Looks a variant up by id.
    pub fn variant(&self, id: &str) -> Option<&Variant> {
        self.variants.iter().find(|v| v.id == id)
    }

    /// Comma-separated variant ids, handy for error messages.
    pub fn variant_ids(&self) -> String {
        self.variants
            .iter()
            .map(|v| v.id.as_str())
            .collect::<Vec<_>>()
            .join(", ")
    }
}

/// One root cause behind the scenario's shared symptoms.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Variant {
    pub id: String,
    pub summary: String,
    pub root_cause: String,
    #[serde(default)]
    pub distinguishing_evidence: Vec<String>,
    #[serde(default)]
    pub remediation: Vec<String>,
    /// Relative path (from the scenario dir) to live-injection assets, or the keyword
    /// [`LIVE_INJECT_EKS_ONLY`] for variants that cannot be reproduced on the local k3d lab
    /// (their manifests then live in the default `inject/<variant>/`).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub live_inject: Option<String>,
}

/// `live_inject: eks-only`: the variant only reproduces on EKS (e.g. it needs the AWS VPC CNI).
pub const LIVE_INJECT_EKS_ONLY: &str = "eks-only";

impl Variant {
    /// True when `live_inject` is the `eks-only` keyword.
    pub fn eks_only(&self) -> bool {
        self.live_inject.as_deref() == Some(LIVE_INJECT_EKS_ONLY)
    }

    /// The declared inject path, unless it is a keyword.
    pub fn live_inject_path(&self) -> Option<&str> {
        self.live_inject
            .as_deref()
            .filter(|p| *p != LIVE_INJECT_EKS_ONLY)
    }
}

/// Ground truth used to score diagnosis tools (`fixtures/<variant>/expected.json`).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Expected {
    pub scenario: String,
    pub variant: String,
    pub root_cause_category: String,
    #[serde(default)]
    pub root_cause_keywords: Vec<String>,
    #[serde(default)]
    pub affected_resources: Vec<String>,
    #[serde(default)]
    pub must_cite_evidence: Vec<String>,
    #[serde(default)]
    pub red_herrings: Vec<String>,
    #[serde(default)]
    pub remediation_keywords: Vec<String>,
}

impl Expected {
    /// An `expected.json` skeleton for a freshly captured snapshot; a human fills in the rest.
    pub fn skeleton(scenario: &str, variant: &str) -> Self {
        Self {
            scenario: scenario.to_owned(),
            variant: variant.to_owned(),
            root_cause_category: "TODO-root-cause-slug".to_owned(),
            root_cause_keywords: vec![],
            affected_resources: vec![],
            must_cite_evidence: vec![],
            red_herrings: vec![],
            remediation_keywords: vec![],
        }
    }
}

/// True for `lower-kebab-case` identifiers (`[a-z0-9]+(-[a-z0-9]+)*`).
pub fn is_kebab_case(s: &str) -> bool {
    !s.is_empty()
        && !s.starts_with('-')
        && !s.ends_with('-')
        && !s.contains("--")
        && s.chars()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '-')
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn kebab_case() {
        assert!(is_kebab_case("pod-oomkilled"));
        assert!(is_kebab_case("vpc-cni-ip-exhaustion"));
        assert!(is_kebab_case("a1"));
        assert!(!is_kebab_case(""));
        assert!(!is_kebab_case("Pod-OOM"));
        assert!(!is_kebab_case("pod_oom"));
        assert!(!is_kebab_case("-pod"));
        assert!(!is_kebab_case("pod--oom"));
    }

    #[test]
    fn parses_schema_example() {
        let yaml = r"
id: pod-oomkilled
title: Pod repeatedly OOMKilled
category: kubernetes
severity: high
symptoms: [Pod restart count increasing]
variants:
  - id: memory-leak
    summary: leaks
    root_cause: Unbounded cache
    live_inject: inject/memory-leak/
";
        let s: Scenario = serde_yaml_ng::from_str(yaml).unwrap();
        assert_eq!(s.severity, Severity::High);
        assert_eq!(
            s.variant("memory-leak").unwrap().live_inject.as_deref(),
            Some("inject/memory-leak/")
        );
        assert_eq!(s.tags, Vec::<String>::new());
        assert!(!s.variants[0].eks_only());
        let mut v = s.variants[0].clone();
        v.live_inject = Some("eks-only".into());
        assert!(v.eks_only());
        assert_eq!(v.live_inject_path(), None);
    }
}
