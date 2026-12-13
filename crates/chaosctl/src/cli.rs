//! Command-line interface definition.

use std::fmt;
use std::path::PathBuf;
use std::str::FromStr;
use std::time::Duration;

use chaos_catalog::Condition;
use clap::{Args, Parser, Subcommand, ValueEnum};

use crate::snapshot::NamedQuery;

#[derive(Debug, Parser)]
#[command(
    name = "chaosctl",
    version,
    about = "Reproduce scenario variants on a live cluster and turn live clusters back into fixtures",
    propagate_version = true
)]
pub struct Cli {
    /// Path to the scenario catalog (defaults to the nearest `scenarios/` with a SCHEMA.md).
    #[arg(long, global = true, env = "CHAOS_CATALOG")]
    pub catalog: Option<PathBuf>,

    #[command(subcommand)]
    pub command: Command,
}

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, ValueEnum)]
pub enum OutputFormat {
    #[default]
    Table,
    Json,
}

#[derive(Debug, Subcommand)]
pub enum Command {
    /// List scenarios in the catalog.
    List {
        /// Only this category (e.g. kubernetes).
        #[arg(long)]
        category: Option<String>,
        /// Only scenarios carrying this tag.
        #[arg(long)]
        tag: Option<String>,
        #[arg(long, short, value_enum, default_value_t)]
        output: OutputFormat,
    },
    /// Show a scenario: symptoms, variants, evidence and live-inject availability.
    Show {
        /// Scenario id or category/id.
        scenario: String,
        #[arg(long, short, value_enum, default_value_t)]
        output: OutputFormat,
    },
    /// Lint the catalog (ids, variants, expected.json, fixture formats, secrets).
    Validate {
        /// Treat warnings as errors.
        #[arg(long)]
        strict: bool,
        /// Print the rule set and exit.
        #[arg(long)]
        list_rules: bool,
    },
    /// Apply a variant's inject/ manifests with server-side apply (following plan.yaml steps).
    Inject(InjectArgs),
    /// Inject, wait for the symptom, snapshot, and optionally reset: one scriptable live run.
    Run(Box<RunArgs>),
    /// Delete everything any variant of a scenario may have created.
    Reset(ResetArgs),
    /// Capture objects, Events, logs and metrics from a namespace as a fixture directory.
    Snapshot(Box<SnapshotArgs>),
}

/// Which lab the cluster is. Selects per-lab plan variables and node preparation, and
/// guards `eks-only` variants.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, ValueEnum)]
pub enum LabArg {
    /// `local` for k3d-/kind-/minikube/docker-desktop/orbstack/colima/rancher-desktop contexts, else `eks`.
    #[default]
    Auto,
    Local,
    Eks,
}

#[derive(Debug, Args)]
pub struct ClusterArgs {
    /// Target namespace (created if missing).
    #[arg(long, short, default_value = "chaos-lab")]
    pub namespace: String,
    /// kubeconfig context (defaults to the current context).
    #[arg(long)]
    pub context: Option<String>,
    /// Lab type (auto-detected from the context name).
    #[arg(long, value_enum, default_value_t)]
    pub lab: LabArg,
    /// Print what would be done; never contacts the cluster.
    #[arg(long)]
    pub dry_run: bool,
}

/// How fast time-driven faults progress. `realistic` (1x) uses the manifests' values;
/// `demo` is 4x and `fast` 10x; any positive number works. See the README for the convention
/// (which `FAULTY_*` variables and plan durations are scaled).
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Speed(pub f64);

impl Default for Speed {
    fn default() -> Self {
        Self(1.0)
    }
}

impl FromStr for Speed {
    type Err = String;
    fn from_str(s: &str) -> Result<Self, Self::Err> {
        let factor = match s {
            "realistic" => 1.0,
            "demo" => 4.0,
            "fast" => 10.0,
            other => other
                .parse::<f64>()
                .map_err(|_| format!("`{s}`: expected realistic, demo, fast or a number"))?,
        };
        if !(factor > 0.0 && factor <= 100.0) {
            return Err(format!("`{s}`: speed must be in (0, 100]"));
        }
        Ok(Self(factor))
    }
}

impl fmt::Display for Speed {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}x", self.0)
    }
}

#[derive(Debug, Args)]
pub struct InjectOptions {
    /// Override the faulty-app image: a repository (tags kept, e.g. an ECR repo URL) or a full ref.
    #[arg(long)]
    pub image: Option<String>,
    /// Time compression for time-driven faults and plan pauses: realistic | demo | fast | <factor>.
    #[arg(long, default_value = "realistic")]
    pub speed: Speed,
    /// Inject an `eks-only` variant on a local lab anyway.
    #[arg(long)]
    pub force: bool,
}

#[derive(Debug, Args)]
pub struct InjectArgs {
    /// Scenario id or category/id.
    pub scenario: String,
    /// Variant to reproduce.
    #[arg(long, short)]
    pub variant: String,
    #[command(flatten)]
    pub cluster: ClusterArgs,
    #[command(flatten)]
    pub options: InjectOptions,
}

#[derive(Debug, Args)]
#[command(group(clap::ArgGroup::new("prom").args(["prometheus_url", "prometheus_service", "no_metrics"])))]
pub struct RunArgs {
    /// Scenario id or category/id.
    pub scenario: String,
    /// Variant to reproduce.
    #[arg(long, short)]
    pub variant: String,
    #[command(flatten)]
    pub cluster: ClusterArgs,
    #[command(flatten)]
    pub options: InjectOptions,
    /// Condition that must hold before the snapshot (repeatable, all must hold):
    /// available | restarts>=N | reason=X | event=X[~text] | pending>=DUR | elapsed>=DUR.
    /// Default: the variant's plan.yaml `run.waitFor`.
    #[arg(long = "wait-for", value_name = "CONDITION")]
    pub wait_for: Vec<Condition>,
    /// Give up waiting after this long (default: plan `run.timeout` / speed, at least 3m).
    /// On timeout the snapshot and reset still happen and chaosctl exits with code 2.
    #[arg(long, value_parser = humantime::parse_duration)]
    pub timeout: Option<Duration>,
    /// Poll interval while waiting.
    #[arg(long, default_value = "5s", value_parser = humantime::parse_duration)]
    pub poll: Duration,
    /// Write a fixture snapshot here once the conditions hold (or the wait timed out).
    #[arg(long)]
    pub snapshot_out: Option<PathBuf>,
    /// Prometheus base URL for the snapshot.
    #[arg(long, env = "CHAOS_PROMETHEUS_URL")]
    pub prometheus_url: Option<String>,
    /// Reach Prometheus through the API-server service proxy: NAMESPACE/SERVICE:PORT.
    #[arg(long, default_value = "monitoring/kps-prometheus:9090")]
    pub prometheus_service: Option<String>,
    /// Snapshot without metrics.
    #[arg(long)]
    pub no_metrics: bool,
    /// Log lines per container in the snapshot.
    #[arg(long, default_value_t = 500)]
    pub log_tail: i64,
    /// Reset the scenario afterwards (also after a timeout or an error).
    #[arg(long)]
    pub reset: bool,
    /// With --reset, also delete the namespace.
    #[arg(long, requires = "reset")]
    pub delete_namespace: bool,
    /// Write a JSON summary (outcome, timings, unmet conditions) to this file.
    #[arg(long)]
    pub summary_json: Option<PathBuf>,
}

#[derive(Debug, Args)]
pub struct ResetArgs {
    /// Scenario id or category/id.
    pub scenario: String,
    #[command(flatten)]
    pub cluster: ClusterArgs,
    /// Also delete the namespace.
    #[arg(long)]
    pub delete_namespace: bool,
}

#[derive(Debug, Args)]
#[command(group(clap::ArgGroup::new("prom").args(["prometheus_url", "prometheus_service", "no_metrics"])))]
pub struct SnapshotArgs {
    /// Namespace to capture.
    #[arg(long, short, default_value = "chaos-lab")]
    pub namespace: String,
    /// Output directory (e.g. scenarios/kubernetes/<id>/fixtures/<variant>).
    #[arg(long, short)]
    pub out: PathBuf,
    /// kubeconfig context.
    #[arg(long)]
    pub context: Option<String>,
    /// How far back to query metrics.
    #[arg(long, default_value = "30m", value_parser = humantime::parse_duration)]
    pub since: Duration,
    /// Range-query step (default: span/240, at least 15s).
    #[arg(long, value_parser = humantime::parse_duration)]
    pub step: Option<Duration>,
    /// Log lines per container (current and previous instance).
    #[arg(long, default_value_t = 500)]
    pub log_tail: i64,
    /// Prometheus base URL, e.g. `http://localhost:9090` (the local lab exposes this).
    #[arg(long, env = "CHAOS_PROMETHEUS_URL")]
    pub prometheus_url: Option<String>,
    /// Reach Prometheus through the API-server service proxy: NAMESPACE/SERVICE:PORT.
    #[arg(long, default_value = "monitoring/kps-prometheus:9090")]
    pub prometheus_service: Option<String>,
    /// Skip metrics entirely.
    #[arg(long)]
    pub no_metrics: bool,
    /// Extra range query NAME=PROMQL (repeatable); `{namespace}` is substituted.
    #[arg(long = "query", value_name = "NAME=PROMQL")]
    pub queries: Vec<NamedQuery>,
    /// Use only --query expressions, not the built-in set.
    #[arg(long, requires = "queries")]
    pub only_queries: bool,
    /// Scenario id; with --variant, writes an expected.json skeleton if none exists.
    #[arg(long, requires = "variant")]
    pub scenario: Option<String>,
    #[arg(long, requires = "scenario")]
    pub variant: Option<String>,
}

#[cfg(test)]
mod tests {
    use clap::CommandFactory;

    use super::*;

    #[test]
    fn cli_is_well_formed() {
        Cli::command().debug_assert();
    }

    #[test]
    fn parses_inject_and_snapshot() {
        let cli = Cli::try_parse_from([
            "chaosctl",
            "inject",
            "pod-oomkilled",
            "--variant",
            "memory-leak",
            "--dry-run",
            "-n",
            "demo",
        ])
        .unwrap();
        let Command::Inject(args) = cli.command else {
            panic!()
        };
        assert!(args.cluster.dry_run);
        assert_eq!(args.cluster.namespace, "demo");
        assert_eq!(args.options.speed, Speed(1.0));

        let cli = Cli::try_parse_from([
            "chaosctl",
            "run",
            "pods-pending",
            "-v",
            "taint-selector-mismatch",
            "--speed",
            "demo",
            "--wait-for",
            "pending>=1m",
            "--wait-for",
            "event=FailedScheduling~untolerated taint",
            "--snapshot-out",
            "out",
            "--reset",
            "--delete-namespace",
            "--lab",
            "local",
        ])
        .unwrap();
        let Command::Run(args) = cli.command else {
            panic!()
        };
        assert_eq!(args.options.speed, Speed(4.0));
        assert_eq!(args.wait_for.len(), 2);
        assert_eq!(args.cluster.lab, LabArg::Local);
        assert!(
            Cli::try_parse_from(["chaosctl", "run", "x", "-v", "y", "--delete-namespace"]).is_err(),
            "--delete-namespace requires --reset"
        );
        assert!(
            Cli::try_parse_from(["chaosctl", "run", "x", "-v", "y", "--wait-for", "bogus"])
                .is_err()
        );
        assert_eq!("2.5".parse::<Speed>().unwrap(), Speed(2.5));
        assert!("0".parse::<Speed>().is_err());
        assert!("warp".parse::<Speed>().is_err());

        let cli = Cli::try_parse_from([
            "chaosctl",
            "snapshot",
            "-o",
            "out",
            "--since",
            "2h",
            "--prometheus-url",
            "http://localhost:9090",
            "--query",
            "rss=process_resident_memory_bytes",
        ])
        .unwrap();
        let Command::Snapshot(args) = cli.command else {
            panic!()
        };
        assert_eq!(args.since, Duration::from_secs(7200));
        assert_eq!(args.queries[0].name, "rss");
    }
}
