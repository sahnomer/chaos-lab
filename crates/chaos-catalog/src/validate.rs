//! Catalog linter. Each check is a [`Rule`]; add a new one by implementing the trait and
//! registering it with [`Validator::with_rule`].

use std::collections::{BTreeMap, BTreeSet};
use std::fmt;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::LazyLock;

use regex::Regex;

use crate::catalog::{Catalog, ScenarioEntry, file_name, sorted_subdirs};
use crate::fixture::FixtureKind;
use crate::model::{CATEGORIES, Expected, Scenario, is_kebab_case};

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum Level {
    Warning,
    Error,
}

impl fmt::Display for Level {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            Self::Warning => "warning",
            Self::Error => "error",
        })
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Finding {
    pub rule: &'static str,
    pub level: Level,
    pub path: PathBuf,
    pub message: String,
}

impl fmt::Display for Finding {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(
            f,
            "{:<7} [{}] {}: {}",
            self.level,
            self.rule,
            self.path.display(),
            self.message
        )
    }
}

/// Collects findings for one rule run.
#[derive(Debug)]
pub struct Sink<'a> {
    rule: &'static str,
    out: &'a mut Vec<Finding>,
}

impl Sink<'_> {
    pub fn error(&mut self, path: impl Into<PathBuf>, message: impl Into<String>) {
        self.push(Level::Error, path.into(), message.into());
    }
    pub fn warn(&mut self, path: impl Into<PathBuf>, message: impl Into<String>) {
        self.push(Level::Warning, path.into(), message.into());
    }
    fn push(&mut self, level: Level, path: PathBuf, message: String) {
        self.out.push(Finding {
            rule: self.rule,
            level,
            path,
            message,
        });
    }
}

/// A single lint. Scenario-level checks get each parsed scenario; catalog-level checks
/// see everything at once (for cross-scenario invariants such as unique ids).
pub trait Rule: Send + Sync {
    fn id(&self) -> &'static str;
    fn description(&self) -> &'static str;
    fn check_scenario(&self, _entry: &ScenarioEntry, _scenario: &Scenario, _sink: &mut Sink<'_>) {}
    fn check_catalog(&self, _catalog: &Catalog, _sink: &mut Sink<'_>) {}
}

#[derive(Debug, Default)]
pub struct Report {
    pub findings: Vec<Finding>,
    pub scenarios_checked: usize,
}

impl Report {
    pub fn errors(&self) -> impl Iterator<Item = &Finding> {
        self.findings.iter().filter(|f| f.level == Level::Error)
    }
    pub fn warnings(&self) -> impl Iterator<Item = &Finding> {
        self.findings.iter().filter(|f| f.level == Level::Warning)
    }
    pub fn has_errors(&self) -> bool {
        self.errors().next().is_some()
    }
}

pub struct Validator {
    rules: Vec<Box<dyn Rule>>,
}

impl fmt::Debug for Validator {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_list()
            .entries(self.rules.iter().map(|r| r.id()))
            .finish()
    }
}

impl Default for Validator {
    /// All built-in rules.
    fn default() -> Self {
        Self::empty()
            .with_rule(IdMatchesDir)
            .with_rule(CategoryValid)
            .with_rule(VariantCount { min: 2 })
            .with_rule(UniqueVariantIds)
            .with_rule(ExpectedGroundTruth)
            .with_rule(DistinctRootCauses)
            .with_rule(FixtureFormats)
            .with_rule(NoOrphanDirs)
            .with_rule(LiveInjectExists)
            .with_rule(InjectPlanValid)
            .with_rule(NoRealAccountIds)
            .with_rule(UniqueScenarioIds)
    }
}

impl Validator {
    pub fn empty() -> Self {
        Self { rules: Vec::new() }
    }

    #[must_use]
    pub fn with_rule(mut self, rule: impl Rule + 'static) -> Self {
        self.rules.push(Box::new(rule));
        self
    }

    pub fn rules(&self) -> impl Iterator<Item = (&'static str, &'static str)> + '_ {
        self.rules.iter().map(|r| (r.id(), r.description()))
    }

    pub fn validate(&self, catalog: &Catalog) -> Report {
        let mut findings = Vec::new();
        for entry in &catalog.entries {
            if let Err(e) = &entry.parsed {
                findings.push(Finding {
                    rule: "scenario-parses",
                    level: Level::Error,
                    path: entry.dir.join("scenario.yaml"),
                    message: e.clone(),
                });
            }
        }
        for rule in &self.rules {
            let mut sink = Sink {
                rule: rule.id(),
                out: &mut findings,
            };
            for (entry, scenario) in catalog.scenarios() {
                rule.check_scenario(entry, scenario, &mut sink);
            }
            rule.check_catalog(catalog, &mut sink);
        }
        findings.sort_by(|a, b| (b.level, &a.path).cmp(&(a.level, &b.path)));
        Report {
            findings,
            scenarios_checked: catalog.entries.len(),
        }
    }
}

fn manifest(entry: &ScenarioEntry) -> PathBuf {
    entry.dir.join("scenario.yaml")
}

// ---------------------------------------------------------------------------------------------
// Built-in rules
// ---------------------------------------------------------------------------------------------

/// `id` equals the directory name and is kebab-case.
#[derive(Debug)]
pub struct IdMatchesDir;
impl Rule for IdMatchesDir {
    fn id(&self) -> &'static str {
        "id-matches-dir"
    }
    fn description(&self) -> &'static str {
        "scenario and variant ids are kebab-case; scenario id equals its directory name"
    }
    fn check_scenario(&self, entry: &ScenarioEntry, s: &Scenario, sink: &mut Sink<'_>) {
        if s.id != entry.dir_name {
            sink.error(
                manifest(entry),
                format!(
                    "id `{}` does not match directory `{}`",
                    s.id, entry.dir_name
                ),
            );
        }
        if !is_kebab_case(&s.id) {
            sink.error(manifest(entry), format!("id `{}` is not kebab-case", s.id));
        }
        for v in &s.variants {
            if !is_kebab_case(&v.id) {
                sink.error(
                    manifest(entry),
                    format!("variant id `{}` is not kebab-case", v.id),
                );
            }
        }
    }
}

/// `category` is a known category and equals the parent directory.
#[derive(Debug)]
pub struct CategoryValid;
impl Rule for CategoryValid {
    fn id(&self) -> &'static str {
        "category-valid"
    }
    fn description(&self) -> &'static str {
        "category is one of the schema categories and matches the parent directory"
    }
    fn check_scenario(&self, entry: &ScenarioEntry, s: &Scenario, sink: &mut Sink<'_>) {
        if !CATEGORIES.contains(&s.category.as_str()) {
            sink.error(
                manifest(entry),
                format!(
                    "unknown category `{}` (allowed: {})",
                    s.category,
                    CATEGORIES.join(", ")
                ),
            );
        }
        if s.category != entry.category_dir {
            sink.error(
                manifest(entry),
                format!(
                    "category `{}` but scenario lives under `{}/`",
                    s.category, entry.category_dir
                ),
            );
        }
    }
}

/// One symptom, many root causes: at least `min` variants.
#[derive(Debug)]
pub struct VariantCount {
    pub min: usize,
}
impl Rule for VariantCount {
    fn id(&self) -> &'static str {
        "min-variants"
    }
    fn description(&self) -> &'static str {
        "every scenario has at least two variants (one symptom, many root causes)"
    }
    fn check_scenario(&self, entry: &ScenarioEntry, s: &Scenario, sink: &mut Sink<'_>) {
        if s.variants.len() < self.min {
            sink.error(
                manifest(entry),
                format!(
                    "{} variant(s); at least {} are required",
                    s.variants.len(),
                    self.min
                ),
            );
        }
    }
}

#[derive(Debug)]
pub struct UniqueVariantIds;
impl Rule for UniqueVariantIds {
    fn id(&self) -> &'static str {
        "unique-variant-ids"
    }
    fn description(&self) -> &'static str {
        "variant ids are unique within a scenario"
    }
    fn check_scenario(&self, entry: &ScenarioEntry, s: &Scenario, sink: &mut Sink<'_>) {
        let mut seen = BTreeSet::new();
        for v in &s.variants {
            if !seen.insert(v.id.as_str()) {
                sink.error(manifest(entry), format!("duplicate variant id `{}`", v.id));
            }
        }
    }
}

/// Every variant has a parseable, consistent `expected.json`.
#[derive(Debug)]
pub struct ExpectedGroundTruth;
impl Rule for ExpectedGroundTruth {
    fn id(&self) -> &'static str {
        "expected-ground-truth"
    }
    fn description(&self) -> &'static str {
        "every variant has fixtures/<variant>/expected.json that parses and matches its ids"
    }
    fn check_scenario(&self, entry: &ScenarioEntry, s: &Scenario, sink: &mut Sink<'_>) {
        for v in &s.variants {
            let path = entry.fixtures_dir(&v.id).join("expected.json");
            let Some(expected) = read_expected(&path, sink) else {
                continue;
            };
            if expected.scenario != s.id {
                sink.error(
                    &path,
                    format!("`scenario` is `{}`, expected `{}`", expected.scenario, s.id),
                );
            }
            if expected.variant != v.id {
                sink.error(
                    &path,
                    format!("`variant` is `{}`, expected `{}`", expected.variant, v.id),
                );
            }
            if !is_kebab_case(&expected.root_cause_category) {
                sink.error(
                    &path,
                    format!(
                        "root_cause_category `{}` must be a kebab-case slug",
                        expected.root_cause_category
                    ),
                );
            }
            for (field, list) in [
                ("root_cause_keywords", &expected.root_cause_keywords),
                ("must_cite_evidence", &expected.must_cite_evidence),
                ("remediation_keywords", &expected.remediation_keywords),
            ] {
                if list.is_empty() {
                    sink.warn(&path, format!("`{field}` is empty; scoring will be weak"));
                }
            }
        }
    }
}

fn read_expected(path: &Path, sink: &mut Sink<'_>) -> Option<Expected> {
    let text = match fs::read_to_string(path) {
        Ok(t) => t,
        Err(e) => {
            sink.error(path, format!("missing or unreadable: {e}"));
            return None;
        }
    };
    match serde_json::from_str::<Expected>(&text) {
        Ok(x) => Some(x),
        Err(e) => {
            sink.error(path, format!("invalid expected.json: {e}"));
            None
        }
    }
}

/// Variants of one scenario must not share a `root_cause_category`, otherwise they are
/// not really different root causes.
#[derive(Debug)]
pub struct DistinctRootCauses;
impl Rule for DistinctRootCauses {
    fn id(&self) -> &'static str {
        "distinct-root-causes"
    }
    fn description(&self) -> &'static str {
        "variants of a scenario have different root_cause_category values"
    }
    fn check_scenario(&self, entry: &ScenarioEntry, s: &Scenario, sink: &mut Sink<'_>) {
        if s.allow_shared_root_causes
            .as_deref()
            .is_some_and(|reason| !reason.trim().is_empty())
        {
            return;
        }
        let mut by_category: BTreeMap<String, Vec<&str>> = BTreeMap::new();
        for v in &s.variants {
            let path = entry.fixtures_dir(&v.id).join("expected.json");
            let parsed = fs::read_to_string(&path)
                .ok()
                .and_then(|t| serde_json::from_str::<Expected>(&t).ok());
            if let Some(x) = parsed {
                by_category
                    .entry(x.root_cause_category)
                    .or_default()
                    .push(&v.id);
            }
        }
        for (cat, variants) in by_category {
            if variants.len() > 1 {
                sink.error(
                    manifest(entry),
                    format!(
                        "variants {variants:?} share root_cause_category `{cat}`; variants must differ in root cause"
                    ),
                );
            }
        }
    }
}

/// Every evidence file parses in its declared format; unknown files are flagged.
#[derive(Debug)]
pub struct FixtureFormats;
impl Rule for FixtureFormats {
    fn id(&self) -> &'static str {
        "fixture-formats"
    }
    fn description(&self) -> &'static str {
        "fixture files use the schema formats (k8s.json, logs.jsonl, metrics.json, ...)"
    }
    fn check_scenario(&self, entry: &ScenarioEntry, s: &Scenario, sink: &mut Sink<'_>) {
        for v in &s.variants {
            let dir = entry.fixtures_dir(&v.id);
            let Ok(read) = fs::read_dir(&dir) else {
                continue; // reported by expected-ground-truth
            };
            let mut evidence_files = 0;
            for file in read.flatten() {
                let path = file.path();
                if path.is_dir() {
                    continue;
                }
                let name = file_name(&path);
                let Some(kind) = FixtureKind::from_file_name(&name) else {
                    sink.warn(&path, "unknown fixture file (not in SCHEMA.md)");
                    continue;
                };
                if kind != FixtureKind::Expected {
                    evidence_files += 1;
                }
                if kind == FixtureKind::Expected {
                    continue; // checked in depth by expected-ground-truth
                }
                match fs::read_to_string(&path) {
                    Ok(text) => {
                        if let Err(e) = kind.check(&text) {
                            sink.error(&path, e);
                        }
                    }
                    Err(e) => sink.error(&path, format!("unreadable: {e}")),
                }
            }
            if evidence_files == 0 {
                sink.error(
                    &dir,
                    "no evidence files; a variant needs at least one fixture",
                );
            }
        }
    }
}

/// `fixtures/` and `inject/` sub-directories must correspond to declared variants.
#[derive(Debug)]
pub struct NoOrphanDirs;
impl Rule for NoOrphanDirs {
    fn id(&self) -> &'static str {
        "no-orphan-dirs"
    }
    fn description(&self) -> &'static str {
        "every fixtures/<x>/ and inject/<x>/ directory belongs to a declared variant"
    }
    fn check_scenario(&self, entry: &ScenarioEntry, s: &Scenario, sink: &mut Sink<'_>) {
        for (sub, level) in [("fixtures", Level::Error), ("inject", Level::Warning)] {
            let parent = entry.dir.join(sub);
            if !parent.is_dir() {
                continue;
            }
            let Ok(dirs) = sorted_subdirs(&parent) else {
                continue;
            };
            for dir in dirs {
                let name = file_name(&dir);
                if s.variant(&name).is_none() {
                    let msg = format!(
                        "`{name}` is not a declared variant (declared: {})",
                        s.variant_ids()
                    );
                    match level {
                        Level::Error => sink.error(&dir, msg),
                        Level::Warning => sink.warn(&dir, msg),
                    }
                }
            }
        }
    }
}

/// A declared `live_inject` path exists and is non-empty.
#[derive(Debug)]
pub struct LiveInjectExists;
impl Rule for LiveInjectExists {
    fn id(&self) -> &'static str {
        "live-inject-exists"
    }
    fn description(&self) -> &'static str {
        "live_inject paths (or inject/<variant>/ for `eks-only`) exist and contain at least one file"
    }
    fn check_scenario(&self, entry: &ScenarioEntry, s: &Scenario, sink: &mut Sink<'_>) {
        for v in s.variants.iter().filter(|v| v.live_inject.is_some()) {
            let declared = v.live_inject.as_deref().unwrap_or_default();
            if !v.eks_only() && !declared.starts_with("inject/") && !declared.contains('/') {
                sink.warn(
                    manifest(entry),
                    format!(
                        "variant `{}`: live_inject `{declared}` is neither a path nor `{}`",
                        v.id,
                        crate::model::LIVE_INJECT_EKS_ONLY
                    ),
                );
            }
            let dir = entry.inject_dir(&v.id);
            let has_files = fs::read_dir(&dir)
                .is_ok_and(|mut it| it.any(|e| e.is_ok_and(|e| e.path().is_file())));
            if !has_files {
                sink.error(
                    manifest(entry),
                    format!(
                        "variant `{}` declares live_inject `{}` but it is missing or empty",
                        v.id,
                        dir.display()
                    ),
                );
            }
        }
    }
}

/// `plan.yaml` parses, its steps reference real files, conditions parse, every `${VAR}` used
/// by a manifest is defined, and node preparation never uses `NoExecute`.
#[derive(Debug)]
pub struct InjectPlanValid;
impl Rule for InjectPlanValid {
    fn id(&self) -> &'static str {
        "inject-plan"
    }
    fn description(&self) -> &'static str {
        "inject plans (plan.yaml) are well-formed and manifests only use defined ${VARS}"
    }
    fn check_scenario(&self, entry: &ScenarioEntry, s: &Scenario, sink: &mut Sink<'_>) {
        for v in &s.variants {
            let dir = entry.inject_dir(&v.id);
            if !dir.is_dir() {
                continue;
            }
            for (path, is_error, message) in crate::plan::check_dir(&dir) {
                if is_error {
                    sink.error(path, message);
                } else {
                    sink.warn(path, message);
                }
            }
        }
    }
}

/// Account IDs reserved for documentation, plus AWS-owned service accounts that appear in
/// genuine API output (EKS AMIs / add-on ECR registries).
const ALLOWED_ACCOUNT_IDS: &[&str] = &[
    "123456789012",
    "111122223333",
    "444455556666",
    "210987654321",
    "602401143452",
];

static ACCOUNT_ID: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(
        r#"(?x)
        arn:aws[a-z-]*:[a-z0-9-]*:[a-z0-9-]*:(?P<arn>\d{12}):
        | (?P<ecr>\d{12})\.dkr\.ecr\.
        | "(?:accountId|recipientAccountId|OwnerId|AccountId|ownerId)"\s*:\s*"(?P<field>\d{12})"
    "#,
    )
    .expect("valid regex")
});

static ACCESS_KEY: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b").expect("valid regex"));

/// Fixtures must not leak real AWS account ids or access keys (ids containing `EXAMPLE`,
/// like AWS's own documentation keys, are fine).
#[derive(Debug)]
pub struct NoRealAccountIds;
impl Rule for NoRealAccountIds {
    fn id(&self) -> &'static str {
        "no-real-account-ids"
    }
    fn description(&self) -> &'static str {
        "fixtures only use documentation account ids (123456789012) and no access keys"
    }
    fn check_scenario(&self, entry: &ScenarioEntry, s: &Scenario, sink: &mut Sink<'_>) {
        for v in &s.variants {
            let Ok(read) = fs::read_dir(entry.fixtures_dir(&v.id)) else {
                continue;
            };
            for file in read.flatten() {
                let path = file.path();
                let Ok(text) = fs::read_to_string(&path) else {
                    continue;
                };
                let mut bad: BTreeSet<&str> = BTreeSet::new();
                for caps in ACCOUNT_ID.captures_iter(&text) {
                    let id = ["arn", "ecr", "field"]
                        .iter()
                        .find_map(|g| caps.name(g))
                        .map(|m| m.as_str());
                    if let Some(id) = id.filter(|id| !ALLOWED_ACCOUNT_IDS.contains(id)) {
                        bad.insert(id);
                    }
                }
                if !bad.is_empty() {
                    sink.warn(
                        &path,
                        format!("possible real AWS account id(s) {bad:?}; use 123456789012"),
                    );
                }
                for key in ACCESS_KEY.find_iter(&text) {
                    if !key.as_str().contains("EXAMPLE") {
                        sink.error(
                            &path,
                            format!("looks like an AWS access key id: {}", key.as_str()),
                        );
                    }
                }
            }
        }
    }
}

/// Scenario ids are unique across the whole catalog.
#[derive(Debug)]
pub struct UniqueScenarioIds;
impl Rule for UniqueScenarioIds {
    fn id(&self) -> &'static str {
        "unique-scenario-ids"
    }
    fn description(&self) -> &'static str {
        "scenario ids are unique across categories"
    }
    fn check_catalog(&self, catalog: &Catalog, sink: &mut Sink<'_>) {
        let mut seen: BTreeMap<&str, Vec<String>> = BTreeMap::new();
        for (entry, s) in catalog.scenarios() {
            seen.entry(&s.id).or_default().push(entry.qualified_name());
        }
        for (id, places) in seen.into_iter().filter(|(_, p)| p.len() > 1) {
            sink.warn(
                &catalog.root,
                format!("scenario id `{id}` is used by {places:?}; refer to them as category/id"),
            );
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    struct Tmp(tempfile::TempDir);
    impl Tmp {
        fn new() -> Self {
            Self(tempfile::tempdir().unwrap())
        }
        fn write(&self, rel: &str, body: &str) -> &Self {
            let p = self.0.path().join(rel);
            fs::create_dir_all(p.parent().unwrap()).unwrap();
            fs::write(p, body).unwrap();
            self
        }
        fn report(&self) -> Report {
            Validator::default().validate(&Catalog::load(self.0.path()).unwrap())
        }
    }

    fn scenario_yaml(id: &str, category: &str, variants: &[&str]) -> String {
        use std::fmt::Write;
        let mut s =
            format!("id: {id}\ntitle: T\ncategory: {category}\nseverity: high\nvariants:\n");
        for v in variants {
            writeln!(s, "  - {{id: {v}, summary: s, root_cause: r}}").unwrap();
        }
        s
    }

    fn expected(scenario: &str, variant: &str, cat: &str) -> String {
        format!(
            r#"{{"scenario":"{scenario}","variant":"{variant}","root_cause_category":"{cat}",
            "root_cause_keywords":["k"],"must_cite_evidence":["e"],"remediation_keywords":["r"]}}"#
        )
    }

    fn good() -> Tmp {
        let t = Tmp::new();
        t.write(
            "kubernetes/demo/scenario.yaml",
            &scenario_yaml("demo", "kubernetes", &["a", "b"]),
        )
        .write(
            "kubernetes/demo/fixtures/a/expected.json",
            &expected("demo", "a", "cause-a"),
        )
        .write("kubernetes/demo/fixtures/a/k8s.json", r#"{"items":[]}"#)
        .write(
            "kubernetes/demo/fixtures/b/expected.json",
            &expected("demo", "b", "cause-b"),
        )
        .write(
            "kubernetes/demo/fixtures/b/logs.jsonl",
            "{\"ts\":\"t\",\"source\":\"s\",\"level\":\"info\",\"message\":\"m\"}\n",
        );
        t
    }

    fn rules_hit(r: &Report) -> BTreeSet<&'static str> {
        r.findings.iter().map(|f| f.rule).collect()
    }

    #[test]
    fn good_catalog_is_clean() {
        let r = good().report();
        assert!(r.findings.is_empty(), "{:#?}", r.findings);
        assert_eq!(r.scenarios_checked, 1);
    }

    #[test]
    fn detects_id_category_and_variant_problems() {
        let t = Tmp::new();
        t.write(
            "kubernetes/demo/scenario.yaml",
            &scenario_yaml("Other_Id", "aws", &["a", "a"]),
        );
        let hits = rules_hit(&t.report());
        for rule in [
            "id-matches-dir",
            "category-valid",
            "unique-variant-ids",
            "expected-ground-truth",
        ] {
            assert!(hits.contains(rule), "missing {rule}: {hits:?}");
        }
    }

    #[test]
    fn detects_single_variant_and_parse_errors() {
        let t = Tmp::new();
        t.write(
            "kubernetes/one/scenario.yaml",
            &scenario_yaml("one", "kubernetes", &["a"]),
        )
        .write("kubernetes/broken/scenario.yaml", "id: [");
        let hits = rules_hit(&t.report());
        assert!(hits.contains("min-variants"));
        assert!(hits.contains("scenario-parses"));
    }

    #[test]
    fn detects_bad_fixtures_and_mismatched_expected() {
        let t = good();
        t.write(
            "kubernetes/demo/fixtures/a/metrics.json",
            r#"{"series":[{"name":"m","points":[[1]]}]}"#,
        )
        .write(
            "kubernetes/demo/fixtures/b/expected.json",
            &expected("demo", "zzz", "cause-a"),
        )
        .write("kubernetes/demo/fixtures/ghost/expected.json", "{}")
        .write("kubernetes/demo/inject/ghost/x.yaml", "");
        let r = t.report();
        let hits = rules_hit(&r);
        for rule in [
            "fixture-formats",
            "expected-ground-truth",
            "distinct-root-causes",
            "no-orphan-dirs",
        ] {
            assert!(hits.contains(rule), "missing {rule}: {:#?}", r.findings);
        }
        assert!(r.has_errors());
        assert!(r.warnings().any(|f| f.message.contains("ghost")));
    }

    #[test]
    fn detects_missing_live_inject_and_secrets() {
        let t = good();
        t.write(
            "kubernetes/demo/scenario.yaml",
            &scenario_yaml("demo", "kubernetes", &["a", "b"])
                .replace("root_cause: r}", "root_cause: r, live_inject: inject/a/}"),
        )
        .write(
            "kubernetes/demo/fixtures/a/aws.json",
            r#"{"iam:GetUser":{"Arn":"arn:aws:iam::987654321098:user/x","Key":"AKIAABCDEFGHIJKLMNOP"},
               "ok":"arn:aws:iam::123456789012:role/y","doc":"AKIAIOSFODNN7EXAMPLE",
               "sso":"ASIAEXAMPLE7SSOKEY01"}"#,
        );
        let r = t.report();
        let secrets: Vec<_> = r
            .findings
            .iter()
            .filter(|f| f.rule == "no-real-account-ids")
            .collect();
        assert_eq!(secrets.len(), 2, "{secrets:#?}");
        assert!(
            secrets
                .iter()
                .any(|f| f.level == Level::Warning && f.message.contains("987654321098"))
        );
        assert!(
            secrets
                .iter()
                .any(|f| f.level == Level::Error && f.message.contains("AKIAABCDEFGHIJKLMNOP"))
        );
        assert!(rules_hit(&r).contains("live-inject-exists"));
    }

    #[test]
    fn eks_only_and_inject_plans() {
        let t = good();
        t.write(
            "kubernetes/demo/scenario.yaml",
            &scenario_yaml("demo", "kubernetes", &["a", "b"])
                .replacen("root_cause: r}", "root_cause: r, live_inject: eks-only}", 1)
                .replacen("root_cause: r}", "root_cause: r, live_inject: eks_only}", 1),
        );
        let r = t.report();
        let live: Vec<_> = r
            .findings
            .iter()
            .filter(|f| f.rule == "live-inject-exists")
            .collect();
        assert!(
            live.iter()
                .any(|f| f.level == Level::Error && f.message.contains("inject/a")),
            "eks-only still needs inject/<variant>/: {live:#?}"
        );
        assert!(live.iter().any(|f| f.message.contains("neither a path")));

        t.write(
            "kubernetes/demo/inject/a/app.yaml",
            "kind: X\nname: ${NOPE}\n",
        )
        .write(
            "kubernetes/demo/inject/a/plan.yaml",
            "steps: [{apply: gone.yaml}]\n",
        );
        let r = t.report();
        let plan: Vec<_> = r
            .findings
            .iter()
            .filter(|f| f.rule == "inject-plan")
            .collect();
        assert!(
            plan.iter().any(|f| f.message.contains("${NOPE}")),
            "{plan:#?}"
        );
        assert!(
            plan.iter().any(|f| f.message.contains("gone.yaml")),
            "{plan:#?}"
        );
        assert!(
            !r.findings
                .iter()
                .any(|f| f.rule == "live-inject-exists" && f.message.contains("inject/a")),
        );
    }

    #[test]
    fn custom_rules_plug_in() {
        struct NeedsTags;
        impl Rule for NeedsTags {
            fn id(&self) -> &'static str {
                "needs-tags"
            }
            fn description(&self) -> &'static str {
                "scenarios carry tags"
            }
            fn check_scenario(&self, e: &ScenarioEntry, s: &Scenario, sink: &mut Sink<'_>) {
                if s.tags.is_empty() {
                    sink.warn(&e.dir, "no tags");
                }
            }
        }
        let t = good();
        let v = Validator::empty().with_rule(NeedsTags);
        assert_eq!(v.rules().count(), 1);
        let r = v.validate(&Catalog::load(t.0.path()).unwrap());
        assert_eq!(r.warnings().count(), 1);
        assert!(!r.has_errors());
    }
}
