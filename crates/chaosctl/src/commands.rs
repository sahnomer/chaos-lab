//! Command implementations.

use std::collections::{BTreeMap, BTreeSet};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::time::Duration;

use anyhow::{Context, Result, anyhow, bail};
use chaos_catalog::plan::Step;
use chaos_catalog::{
    Catalog, Condition, FixtureKind, InjectPlan, Lab, Scenario, ScenarioEntry, Validator, Variant,
};
use kube::Client;
use kube::api::DynamicObject;
use serde_json::json;

use crate::cli::{
    InjectArgs, InjectOptions, LabArg, OutputFormat, ResetArgs, RunArgs, SnapshotArgs, Speed,
};
use crate::kube_ops::{self, Deleted};
use crate::manifests::{self, Target};
use crate::nodeprep;
use crate::snapshot::cluster::KubeCluster;
use crate::snapshot::prometheus::{self, HttpPrometheus, ServiceProxyPrometheus};
use crate::snapshot::{self, MetricsSource, Window};
use crate::wait;

pub fn list(
    out: &mut impl Write,
    catalog: &Catalog,
    category: Option<&str>,
    tag: Option<&str>,
    format: OutputFormat,
) -> Result<()> {
    let rows: Vec<_> = catalog
        .scenarios()
        .filter(|(e, _)| category.is_none_or(|c| e.category_dir == c))
        .filter(|(_, s)| tag.is_none_or(|t| s.tags.iter().any(|x| x == t)))
        .collect();
    match format {
        OutputFormat::Json => {
            let items: Vec<_> = rows
                .iter()
                .map(|(e, s)| {
                    json!({
                        "id": e.qualified_name(),
                        "title": s.title,
                        "severity": s.severity,
                        "variants": s.variants.iter().map(|v| &v.id).collect::<Vec<_>>(),
                        "tags": s.tags,
                    })
                })
                .collect();
            writeln!(out, "{}", serde_json::to_string_pretty(&items)?)?;
        }
        OutputFormat::Table => {
            let width = rows
                .iter()
                .map(|(e, _)| e.qualified_name().len())
                .max()
                .unwrap_or(8)
                .max(8);
            writeln!(
                out,
                "{:<width$}  {:<8}  {:>8}  TITLE",
                "SCENARIO", "SEVERITY", "VARIANTS"
            )?;
            for (e, s) in &rows {
                writeln!(
                    out,
                    "{:<width$}  {:<8}  {:>8}  {}",
                    e.qualified_name(),
                    s.severity.to_string(),
                    s.variants.len(),
                    s.title
                )?;
            }
            let broken = catalog.entries.iter().filter(|e| e.parsed.is_err()).count();
            if broken > 0 {
                writeln!(
                    out,
                    "\n{broken} scenario(s) failed to parse; run `chaosctl validate`"
                )?;
            }
        }
    }
    Ok(())
}

fn fixture_files(entry: &ScenarioEntry, variant: &str) -> Vec<&'static str> {
    FixtureKind::ALL
        .iter()
        .filter(|k| entry.fixtures_dir(variant).join(k.file_name()).is_file())
        .map(|k| k.file_name())
        .collect()
}

fn has_inject(entry: &ScenarioEntry, variant: &str) -> bool {
    std::fs::read_dir(entry.inject_dir(variant)).is_ok_and(|mut d| {
        d.any(|f| {
            f.is_ok_and(|f| {
                f.path()
                    .extension()
                    .is_some_and(|x| x == "yaml" || x == "yml")
            })
        })
    })
}

/// `local+eks`, `eks-only` or `no`.
fn live_lab(entry: &ScenarioEntry, v: &Variant) -> &'static str {
    match (has_inject(entry, &v.id), v.eks_only()) {
        (false, _) => "no",
        (true, true) => "eks-only",
        (true, false) => "local+eks",
    }
}

pub fn show(
    out: &mut impl Write,
    catalog: &Catalog,
    query: &str,
    format: OutputFormat,
) -> Result<()> {
    let entry = catalog.find(query)?;
    let s = entry.scenario()?;
    if format == OutputFormat::Json {
        let variants: Vec<_> = s
            .variants
            .iter()
            .map(|v| {
                json!({
                    "variant": v,
                    "fixtures": fixture_files(entry, &v.id),
                    "live_inject": has_inject(entry, &v.id),
                    "live_inject_lab": live_lab(entry, v),
                })
            })
            .collect();
        let doc = json!({ "id": entry.qualified_name(), "scenario": s, "variants": variants });
        writeln!(out, "{}", serde_json::to_string_pretty(&doc)?)?;
        return Ok(());
    }
    writeln!(
        out,
        "{} ({}, severity {})",
        s.title,
        entry.qualified_name(),
        s.severity
    )?;
    if !s.tags.is_empty() {
        writeln!(out, "tags: {}", s.tags.join(", "))?;
    }
    writeln!(out, "\nSymptoms (shared by every variant):")?;
    for sym in &s.symptoms {
        writeln!(out, "  - {sym}")?;
    }
    writeln!(out, "\nVariants:")?;
    for v in &s.variants {
        let inject = live_lab(entry, v);
        writeln!(out, "\n  {}  [live inject: {inject}]", v.id)?;
        writeln!(out, "    {}", v.summary)?;
        writeln!(out, "    root cause: {}", v.root_cause)?;
        for ev in &v.distinguishing_evidence {
            writeln!(out, "    evidence:   {ev}")?;
        }
        for fix in &v.remediation {
            writeln!(out, "    fix:        {fix}")?;
        }
        writeln!(
            out,
            "    fixtures:   {}",
            fixture_files(entry, &v.id).join(", ")
        )?;
    }
    Ok(())
}

pub fn validate(
    out: &mut impl Write,
    catalog: &Catalog,
    strict: bool,
    list_rules: bool,
) -> Result<ExitCode> {
    let validator = Validator::default();
    if list_rules {
        for (id, desc) in validator.rules() {
            writeln!(out, "{id:<24} {desc}")?;
        }
        return Ok(ExitCode::SUCCESS);
    }
    let report = validator.validate(catalog);
    for f in &report.findings {
        let path = f.path.strip_prefix(&catalog.root).unwrap_or(&f.path);
        writeln!(
            out,
            "{:<7} [{}] {}: {}",
            f.level,
            f.rule,
            path.display(),
            f.message
        )?;
    }
    let (errors, warnings) = (report.errors().count(), report.warnings().count());
    let variants: usize = catalog.scenarios().map(|(_, s)| s.variants.len()).sum();
    writeln!(
        out,
        "{} scenario(s), {variants} variant(s) checked: {errors} error(s), {warnings} warning(s)",
        report.scenarios_checked
    )?;
    let failed = errors > 0 || (strict && warnings > 0);
    Ok(if failed {
        ExitCode::FAILURE
    } else {
        ExitCode::SUCCESS
    })
}

/// Contexts whose name marks a local (non-AWS) lab.
const LOCAL_CONTEXT_PREFIXES: &[&str] = &[
    "k3d-",
    "kind-",
    "minikube",
    "docker-desktop",
    "orbstack",
    "colima",
    "rancher-desktop",
];

/// Resolves `--lab auto` from the context name (explicit, else kubeconfig's current one).
pub fn resolve_lab(arg: LabArg, context: Option<&str>) -> Lab {
    match arg {
        LabArg::Local => Lab::Local,
        LabArg::Eks => Lab::Eks,
        LabArg::Auto => {
            let ctx = context.map(str::to_owned).or_else(|| {
                kube::config::Kubeconfig::read()
                    .ok()
                    .and_then(|k| k.current_context)
            });
            match ctx {
                Some(c) if !LOCAL_CONTEXT_PREFIXES.iter().any(|p| c.starts_with(p)) => Lab::Eks,
                _ => Lab::Local,
            }
        }
    }
}

/// Scales a realistic duration by `--speed`, never below `floor` (or the duration itself if
/// that is shorter).
pub fn scaled(d: Duration, speed: Speed, floor: Duration) -> Duration {
    d.div_f64(speed.0).max(floor.min(d))
}

const STEP_TIMEOUT_DEFAULT: Duration = Duration::from_secs(300);
const STEP_TIMEOUT_FLOOR: Duration = Duration::from_secs(120);
const PAUSE_FLOOR: Duration = Duration::from_secs(30);
const RUN_TIMEOUT_DEFAULT: Duration = Duration::from_secs(600);
const RUN_TIMEOUT_FLOOR: Duration = Duration::from_secs(180);

/// One variant, resolved for a namespace and lab.
struct VariantCtx<'a> {
    entry: &'a ScenarioEntry,
    scenario: &'a Scenario,
    variant: &'a Variant,
    dir: PathBuf,
    plan: InjectPlan,
    lab: Lab,
    vars: BTreeMap<String, String>,
}

impl<'a> VariantCtx<'a> {
    fn new(
        catalog: &'a Catalog,
        query: &str,
        variant: &str,
        namespace: &str,
        lab: Lab,
    ) -> Result<Self> {
        let entry = catalog.find(query)?;
        let scenario = entry.scenario()?;
        let Some(v) = scenario.variant(variant) else {
            bail!(
                "scenario `{}` has no variant `{variant}` (variants: {})",
                scenario.id,
                scenario.variant_ids()
            );
        };
        let dir = entry.inject_dir(variant);
        if !has_inject(entry, variant) {
            bail!(
                "variant `{variant}` has no live-inject manifests (looked in {})",
                dir.display()
            );
        }
        let plan = InjectPlan::load_or_implicit(&dir)?;
        let vars = plan.vars_for(lab, namespace);
        Ok(Self {
            entry,
            scenario,
            variant: v,
            dir,
            plan,
            lab,
            vars,
        })
    }

    fn owner(&self) -> String {
        format!("{}/{}", self.scenario.id, self.variant.id)
    }

    /// Refuses `eks-only` variants on a local lab unless forced.
    fn check_lab(&self, force: bool) -> Result<()> {
        if self.variant.eks_only() && self.lab == Lab::Local && !force {
            bail!(
                "variant `{}` is `live_inject: eks-only` and this looks like a local lab; see {} (use --lab eks or --force to override)",
                self.variant.id,
                self.dir.join("README.md").display()
            );
        }
        Ok(())
    }

    /// Prepared objects of one step.
    fn step_objects(
        &self,
        step: &Step,
        namespace: &str,
        options: &InjectOptions,
    ) -> Result<Vec<DynamicObject>> {
        let objects = manifests::load_files(&self.dir, &step.apply, &self.vars)?;
        let mut objects = manifests::prepare(
            objects,
            &Target {
                namespace,
                scenario: &self.scenario.id,
                variant: &self.variant.id,
                image: options.image.as_deref(),
            },
        );
        manifests::scale_for_speed(&mut objects, options.speed.0);
        Ok(objects)
    }

    fn step_conditions(step: &Step) -> Result<Vec<Condition>> {
        step.wait_for
            .iter()
            .map(|c| c.parse().map_err(|e: String| anyhow!(e)))
            .collect()
    }
}

/// Prints the plan with every step's manifests (no cluster access).
fn render_dry_run(
    out: &mut impl Write,
    ctx: &VariantCtx<'_>,
    namespace: &str,
    options: &InjectOptions,
) -> Result<()> {
    writeln!(
        out,
        "# {}/{} -> namespace {namespace} (lab {}, speed {})",
        ctx.entry.dir_name, ctx.variant.id, ctx.lab, options.speed
    )?;
    if ctx.variant.eks_only() && ctx.lab == Lab::Local {
        writeln!(
            out,
            "# WARNING: eks-only variant; a live inject on a local lab is refused without --force"
        )?;
    }
    for prep in ctx.plan.node_prep.iter().filter(|p| p.applies_to(ctx.lab)) {
        writeln!(
            out,
            "# node prep (reverted by reset): {}",
            nodeprep::describe(prep)
        )?;
    }
    let steps = ctx.plan.steps.len();
    for (i, step) in ctx.plan.steps.iter().enumerate() {
        writeln!(
            out,
            "# step {}/{steps}: apply {}",
            i + 1,
            step.apply.join(", ")
        )?;
        if let Some(note) = &step.note {
            writeln!(out, "#   {note}")?;
        }
        write!(
            out,
            "{}",
            manifests::to_yaml(&ctx.step_objects(step, namespace, options)?)?
        )?;
        if !step.wait_for.is_empty() {
            writeln!(out, "# then wait for: {}", step.wait_for.join(", "))?;
        }
        if let Some(p) = step.pause {
            writeln!(
                out,
                "# then pause {}",
                humantime::format_duration(scaled(p.0, options.speed, PAUSE_FLOOR))
            )?;
        }
    }
    Ok(())
}

/// Node prep, then every step (apply, wait, pause). Live cluster only.
async fn apply_plan(
    out: &mut impl Write,
    client: &Client,
    ctx: &VariantCtx<'_>,
    namespace: &str,
    options: &InjectOptions,
) -> Result<()> {
    for line in nodeprep::apply(
        client,
        &ctx.plan.node_prep,
        ctx.lab,
        &ctx.owner(),
        namespace,
    )
    .await?
    {
        writeln!(out, "{line}")?;
    }
    let steps = ctx.plan.steps.len();
    for (i, step) in ctx.plan.steps.iter().enumerate() {
        if steps > 1 {
            writeln!(
                out,
                "step {}/{steps}: {}",
                i + 1,
                step.note.as_deref().unwrap_or(&step.apply.join(", "))
            )?;
        }
        let objects = ctx.step_objects(step, namespace, options)?;
        for name in kube_ops::apply(client, &objects, namespace).await? {
            writeln!(out, "{name} serverside-applied")?;
        }
        let conditions = VariantCtx::step_conditions(step)?;
        if !conditions.is_empty() {
            let timeout = scaled(
                step.timeout.map_or(STEP_TIMEOUT_DEFAULT, |t| t.0),
                options.speed,
                STEP_TIMEOUT_FLOOR,
            );
            let outcome = wait::wait_all(
                out,
                client,
                namespace,
                &conditions,
                timeout,
                Duration::from_secs(3),
            )
            .await?;
            if let wait::Outcome::TimedOut { unmet, .. } = outcome {
                bail!(
                    "step {} did not settle within {}: {}",
                    i + 1,
                    humantime::format_duration(timeout),
                    unmet.join("; ")
                );
            }
        }
        if let Some(p) = step.pause {
            let pause = scaled(p.0, options.speed, PAUSE_FLOOR);
            writeln!(
                out,
                "  pausing {} (realistic {}, speed {})",
                humantime::format_duration(pause),
                humantime::format_duration(p.0),
                options.speed
            )?;
            out.flush()?;
            tokio::time::sleep(pause).await;
        }
    }
    Ok(())
}

pub async fn inject(out: &mut impl Write, catalog: &Catalog, args: &InjectArgs) -> Result<()> {
    let ns = &args.cluster.namespace;
    let lab = resolve_lab(args.cluster.lab, args.cluster.context.as_deref());
    let ctx = VariantCtx::new(catalog, &args.scenario, &args.variant, ns, lab)?;
    if args.cluster.dry_run {
        return render_dry_run(out, &ctx, ns, &args.options);
    }
    ctx.check_lab(args.options.force)?;
    let client = kube_ops::client(args.cluster.context.as_deref()).await?;
    apply_plan(out, &client, &ctx, ns, &args.options).await?;
    let readme = ctx.dir.join("README.md");
    writeln!(
        out,
        "\nInjected {}/{} into namespace {ns} (lab {lab}, speed {}).",
        ctx.entry.dir_name, args.variant, args.options.speed
    )?;
    if readme.is_file() {
        writeln!(out, "Caveats for this variant: {}", readme.display())?;
    }
    writeln!(out, "Watch:    kubectl -n {ns} get pods,events -w")?;
    writeln!(
        out,
        "Capture:  chaosctl snapshot -n {ns} --out snapshots/{}-{}",
        ctx.entry.dir_name, args.variant
    )?;
    writeln!(
        out,
        "Undo:     chaosctl reset {} -n {ns}",
        ctx.entry.dir_name
    )?;
    Ok(())
}

/// Every object any variant of the scenario creates in `namespace`, in apply order.
fn all_variant_objects(
    entry: &ScenarioEntry,
    namespace: &str,
    lab: Lab,
) -> Result<Vec<DynamicObject>> {
    let s = entry.scenario()?;
    let mut seen = BTreeSet::new();
    let mut objects = Vec::new();
    for v in s.variants.iter().filter(|v| has_inject(entry, &v.id)) {
        let dir = entry.inject_dir(&v.id);
        let plan = InjectPlan::load(&dir)?.unwrap_or_default();
        let loaded = manifests::load_dir(&dir, &plan.vars_for(lab, namespace))?;
        let prepared = manifests::prepare(
            loaded,
            &Target {
                namespace,
                scenario: &s.id,
                variant: &v.id,
                image: None,
            },
        );
        for obj in prepared {
            if seen.insert((
                manifests::kind_of(&obj).to_owned(),
                manifests::name_of(&obj).to_owned(),
            )) {
                objects.push(obj);
            }
        }
    }
    objects.sort_by_key(|o| manifests::apply_rank(manifests::kind_of(o)));
    Ok(objects)
}

async fn reset_scenario(
    out: &mut impl Write,
    client: &Client,
    entry: &ScenarioEntry,
    namespace: &str,
    lab: Lab,
    delete_namespace: bool,
) -> Result<()> {
    let s = entry.scenario()?;
    let objects = all_variant_objects(entry, namespace, lab)?;
    for result in kube_ops::delete(client, &objects, namespace).await? {
        match result {
            Deleted::Removed(n) => writeln!(out, "{n} deleted")?,
            Deleted::NotFound(n) => writeln!(out, "{n} not found (skipped)")?,
        }
    }
    for line in nodeprep::revert(client, &s.id, namespace).await? {
        writeln!(out, "{line}")?;
    }
    if delete_namespace && kube_ops::delete_namespace(client, namespace).await? {
        writeln!(out, "namespace/{namespace} deleted")?;
    }
    Ok(())
}

pub async fn reset(out: &mut impl Write, catalog: &Catalog, args: &ResetArgs) -> Result<()> {
    let entry = catalog.find(&args.scenario)?;
    let s = entry.scenario()?;
    let ns = &args.cluster.namespace;
    let lab = resolve_lab(args.cluster.lab, args.cluster.context.as_deref());
    let objects = all_variant_objects(entry, ns, lab)?;
    if objects.is_empty() {
        writeln!(
            out,
            "scenario `{}` has no live-inject manifests; nothing to reset",
            s.id
        )?;
        return Ok(());
    }
    if args.cluster.dry_run {
        for obj in objects.iter().rev() {
            writeln!(out, "{} would be deleted", manifests::display_name(obj))?;
        }
        writeln!(
            out,
            "nodes prepared by {}/* for namespace {ns} would be restored",
            s.id
        )?;
        if args.delete_namespace {
            writeln!(out, "namespace/{ns} would be deleted")?;
        }
        return Ok(());
    }
    let client = kube_ops::client(args.cluster.context.as_deref()).await?;
    reset_scenario(out, &client, entry, ns, lab, args.delete_namespace).await
}

/// Applies the plan, waits for the conditions, and snapshots (if asked).
#[allow(clippy::too_many_arguments)]
async fn wait_and_capture(
    out: &mut impl Write,
    client: &Client,
    ctx: &VariantCtx<'_>,
    args: &RunArgs,
    conditions: &[Condition],
    timeout: Duration,
    cond_text: &str,
    started: jiff::Timestamp,
) -> Result<wait::Outcome> {
    let ns = &args.cluster.namespace;
    apply_plan(out, client, ctx, ns, &args.options).await?;
    writeln!(
        out,
        "==> waiting up to {} for: {cond_text}",
        humantime::format_duration(timeout)
    )?;
    let outcome = wait::wait_all(out, client, ns, conditions, timeout, args.poll).await?;
    match &outcome {
        wait::Outcome::Met { after, details } => {
            writeln!(out, "==> symptom visible after {}s", after.as_secs())?;
            for d in details {
                writeln!(out, "    {d}")?;
            }
        }
        wait::Outcome::TimedOut { after, unmet } => {
            writeln!(out, "==> TIMED OUT after {}s; unmet:", after.as_secs())?;
            for u in unmet {
                writeln!(out, "    {u}")?;
            }
        }
    }
    if let Some(dir) = &args.snapshot_out {
        let since = Duration::try_from(jiff::Timestamp::now().duration_since(started))
            .unwrap_or_default()
            + Duration::from_secs(120);
        let expected = ctx
            .entry
            .fixtures_dir(&ctx.variant.id)
            .join("expected.json");
        std::fs::create_dir_all(dir).with_context(|| format!("creating {}", dir.display()))?;
        if expected.is_file() {
            std::fs::copy(&expected, dir.join("expected.json"))
                .with_context(|| format!("copying {}", expected.display()))?;
        }
        let params = SnapshotParams {
            namespace: ns,
            out_dir: dir,
            since,
            step: None,
            log_tail: args.log_tail,
            prometheus_url: args.prometheus_url.as_deref(),
            prometheus_service: args.prometheus_service.as_deref(),
            no_metrics: args.no_metrics,
            queries: prometheus::default_queries(),
            label: Some((ctx.scenario.id.as_str(), ctx.variant.id.as_str())),
        };
        capture(out, client, &params).await?;
    }
    Ok(outcome)
}

fn write_summary(
    path: &Path,
    ctx: &VariantCtx<'_>,
    args: &RunArgs,
    lab: Lab,
    cond_text: &str,
    result: &Result<wait::Outcome>,
) -> Result<()> {
    let ns = &args.cluster.namespace;
    let summary = match result {
        Ok(o) => json!({
            "scenario": ctx.entry.qualified_name(),
            "variant": ctx.variant.id,
            "namespace": ns,
            "lab": lab.to_string(),
            "speed": args.options.speed.0,
            "conditions": cond_text,
            "outcome": if o.is_met() { "met" } else { "timed-out" },
            "seconds": o.after().as_secs(),
            "details": match o {
                wait::Outcome::Met { details, .. } => details.clone(),
                wait::Outcome::TimedOut { unmet, .. } => unmet.clone(),
            },
            "snapshot": args.snapshot_out,
        }),
        Err(e) => json!({
            "scenario": ctx.entry.qualified_name(),
            "variant": ctx.variant.id,
            "namespace": ns,
            "outcome": "error",
            "error": format!("{e:#}"),
        }),
    };
    std::fs::write(path, serde_json::to_string_pretty(&summary)? + "\n")
        .with_context(|| format!("writing {}", path.display()))?;
    Ok(())
}

/// Exit code of `chaosctl run` when the conditions did not hold in time.
pub const EXIT_TIMED_OUT: u8 = 2;

pub async fn run(out: &mut impl Write, catalog: &Catalog, args: &RunArgs) -> Result<ExitCode> {
    let ns = &args.cluster.namespace;
    let lab = resolve_lab(args.cluster.lab, args.cluster.context.as_deref());
    let ctx = VariantCtx::new(catalog, &args.scenario, &args.variant, ns, lab)?;
    let conditions = if args.wait_for.is_empty() {
        ctx.plan.run_conditions().map_err(|e| anyhow!(e))?
    } else {
        args.wait_for.clone()
    };
    if conditions.is_empty() {
        bail!(
            "nothing to wait for: pass --wait-for or add run.waitFor to {}",
            ctx.dir.join(chaos_catalog::plan::PLAN_FILE).display()
        );
    }
    let timeout = args.timeout.unwrap_or_else(|| {
        scaled(
            ctx.plan.run.timeout.map_or(RUN_TIMEOUT_DEFAULT, |t| t.0),
            args.options.speed,
            RUN_TIMEOUT_FLOOR,
        )
    });
    let cond_text = conditions
        .iter()
        .map(ToString::to_string)
        .collect::<Vec<_>>()
        .join(", ");
    if args.cluster.dry_run {
        render_dry_run(out, &ctx, ns, &args.options)?;
        writeln!(
            out,
            "# run: wait up to {} for: {cond_text}",
            humantime::format_duration(timeout)
        )?;
        if let Some(dir) = &args.snapshot_out {
            writeln!(out, "# run: snapshot to {}", dir.display())?;
        }
        if args.reset {
            writeln!(out, "# run: reset scenario afterwards")?;
        }
        return Ok(ExitCode::SUCCESS);
    }
    ctx.check_lab(args.options.force)?;
    let client = kube_ops::client(args.cluster.context.as_deref()).await?;
    let started = jiff::Timestamp::now();
    writeln!(
        out,
        "==> run {}/{} in namespace {ns} (lab {lab}, speed {})",
        ctx.entry.dir_name, ctx.variant.id, args.options.speed
    )?;

    let result = wait_and_capture(
        out,
        &client,
        &ctx,
        args,
        &conditions,
        timeout,
        &cond_text,
        started,
    )
    .await;

    if args.reset {
        writeln!(out, "==> reset")?;
        if let Err(e) =
            reset_scenario(out, &client, ctx.entry, ns, lab, args.delete_namespace).await
        {
            writeln!(out, "reset failed: {e:#}")?;
            if result.is_ok() {
                return Err(e);
            }
        }
    }
    if let Some(path) = &args.summary_json {
        write_summary(path, &ctx, args, lab, &cond_text, &result)?;
    }
    Ok(if result?.is_met() {
        ExitCode::SUCCESS
    } else {
        ExitCode::from(EXIT_TIMED_OUT)
    })
}

/// The concrete metrics transport chosen on the command line.
enum Metrics {
    Http(HttpPrometheus),
    Proxy(ServiceProxyPrometheus),
}

impl MetricsSource for Metrics {
    async fn query_range_raw(&self, promql: &str, window: &Window) -> Result<String> {
        match self {
            Self::Http(m) => m.query_range_raw(promql, window).await,
            Self::Proxy(m) => m.query_range_raw(promql, window).await,
        }
    }
}

/// Everything a snapshot capture needs (shared by `snapshot` and `run`).
struct SnapshotParams<'a> {
    namespace: &'a str,
    out_dir: &'a Path,
    since: Duration,
    step: Option<Duration>,
    log_tail: i64,
    prometheus_url: Option<&'a str>,
    prometheus_service: Option<&'a str>,
    no_metrics: bool,
    queries: Vec<snapshot::NamedQuery>,
    label: Option<(&'a str, &'a str)>,
}

async fn capture(out: &mut impl Write, client: &Client, p: &SnapshotParams<'_>) -> Result<()> {
    let metrics = match (p.prometheus_url, p.prometheus_service, p.no_metrics) {
        (Some(url), _, false) => Some(Metrics::Http(HttpPrometheus::new(url)?)),
        (None, Some(svc), false) => Some(Metrics::Proxy(ServiceProxyPrometheus::new(
            client.clone(),
            svc,
        )?)),
        _ => None,
    };
    let opts = snapshot::Options {
        namespace: p.namespace.to_owned(),
        log_tail: p.log_tail,
        queries: p.queries.clone(),
        window: Window::ending_at(jiff::Timestamp::now(), p.since, p.step)?,
    };
    let snap = snapshot::collect(&KubeCluster::new(client.clone()), metrics.as_ref(), &opts)
        .await
        .context("capturing snapshot")?;
    let written = snapshot::write(&snap, p.out_dir, p.label)?;
    for w in &snap.warnings {
        writeln!(out, "warning: {w}")?;
    }
    writeln!(
        out,
        "captured {} objects, {} log lines, {} series from namespace {}",
        snap.k8s.items.len(),
        snap.logs.len(),
        snap.metrics.as_ref().map_or(0, |m| m.series.len()),
        p.namespace
    )?;
    for f in &written.files {
        writeln!(out, "  wrote {}", f.display())?;
    }
    Ok(())
}

pub async fn snapshot(out: &mut impl Write, args: &SnapshotArgs) -> Result<()> {
    let client = kube_ops::client(args.context.as_deref()).await?;
    let mut queries = if args.only_queries {
        Vec::new()
    } else {
        prometheus::default_queries()
    };
    queries.extend(args.queries.iter().cloned());
    let params = SnapshotParams {
        namespace: &args.namespace,
        out_dir: &args.out,
        since: args.since,
        step: args.step,
        log_tail: args.log_tail,
        prometheus_url: args.prometheus_url.as_deref(),
        prometheus_service: args.prometheus_service.as_deref(),
        no_metrics: args.no_metrics,
        queries,
        label: args.scenario.as_deref().zip(args.variant.as_deref()),
    };
    capture(out, &client, &params).await
}
