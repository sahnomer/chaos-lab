//! End-to-end tests of the `chaosctl` binary against the real scenario catalog.
//! None of these touch a cluster: inject/reset run with `--dry-run`.

use std::path::PathBuf;
use std::process::{Command, Output};

use chaos_catalog::{Catalog, InjectPlan, Lab};
use chaosctl::manifests::{self, LABEL_SCENARIO, Target};

fn catalog() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../scenarios")
}

fn chaosctl(args: &[&str]) -> Output {
    Command::new(env!("CARGO_BIN_EXE_chaosctl"))
        .arg("--catalog")
        .arg(catalog())
        .args(args)
        .env_remove("KUBECONFIG")
        .output()
        .expect("chaosctl runs")
}

fn stdout(o: &Output) -> String {
    String::from_utf8_lossy(&o.stdout).into_owned()
}

#[test]
fn validate_passes_on_real_catalog() {
    let out = chaosctl(&["validate"]);
    assert!(
        out.status.success(),
        "validate failed:\n{}{}",
        stdout(&out),
        String::from_utf8_lossy(&out.stderr)
    );
    assert!(stdout(&out).contains("0 error(s)"));
}

#[test]
fn list_and_show_owned_scenarios() {
    let out = chaosctl(&["list", "--category", "kubernetes"]);
    assert!(out.status.success());
    let text = stdout(&out);
    for id in ["pod-oomkilled", "crashloop-startup", "pods-pending"] {
        assert!(
            text.contains(&format!("kubernetes/{id}")),
            "{id} missing from:\n{text}"
        );
    }

    let out = chaosctl(&["show", "pod-oomkilled", "-o", "json"]);
    assert!(out.status.success());
    let doc: serde_json::Value = serde_json::from_slice(&out.stdout).unwrap();
    let variants = doc["variants"].as_array().unwrap();
    assert_eq!(variants.len(), 4);
    assert!(variants.iter().all(|v| {
        v["fixtures"]
            .as_array()
            .unwrap()
            .iter()
            .any(|f| f == "expected.json")
    }));
}

#[test]
fn inject_dry_run_renders_namespaced_labelled_manifests() {
    let out = chaosctl(&[
        "inject",
        "pod-oomkilled",
        "--variant",
        "memory-leak",
        "--dry-run",
        "-n",
        "demo",
        "--image",
        "123456789012.dkr.ecr.eu-west-1.amazonaws.com/faulty-app",
    ]);
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    let yaml = stdout(&out);
    assert!(yaml.contains("namespace: demo"));
    assert!(yaml.contains("chaos-lab.dev/variant: memory-leak"));
    assert!(yaml.contains("123456789012.dkr.ecr.eu-west-1.amazonaws.com/faulty-app:0.1.0"));
}

#[test]
fn unknown_variant_and_scenario_fail_cleanly() {
    let out = chaosctl(&["inject", "pod-oomkilled", "--variant", "nope", "--dry-run"]);
    assert!(!out.status.success());
    assert!(String::from_utf8_lossy(&out.stderr).contains("has no variant `nope`"));
    let out = chaosctl(&["show", "does-not-exist"]);
    assert!(!out.status.success());
}

#[test]
fn reset_dry_run_covers_every_variant() {
    let out = chaosctl(&["reset", "pods-pending", "--dry-run"]);
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    assert!(
        stdout(&out).contains("persistentvolume/"),
        "{}",
        stdout(&out)
    );
}

/// Every inject/ directory in the catalog must parse and prepare cleanly.
#[test]
fn all_inject_manifests_in_catalog_are_valid() {
    let catalog = Catalog::load(catalog()).unwrap();
    let mut checked = 0;
    for (entry, scenario) in catalog.scenarios() {
        for v in &scenario.variants {
            let dir = entry.inject_dir(&v.id);
            if !dir.is_dir() {
                continue;
            }
            let has_yaml = std::fs::read_dir(&dir).unwrap().flatten().any(|f| {
                f.path()
                    .extension()
                    .is_some_and(|x| x == "yaml" || x == "yml")
            });
            if !has_yaml {
                continue;
            }
            let plan = InjectPlan::load_or_implicit(&dir)
                .unwrap_or_else(|e| panic!("{}: {e:#}", dir.display()));
            for lab in Lab::ALL {
                for step in &plan.steps {
                    for f in &step.apply {
                        assert!(
                            dir.join(f).is_file(),
                            "{}: step applies missing {f}",
                            dir.display()
                        );
                    }
                }
                // load_dir fails on an empty directory or an undefined ${VAR}.
                manifests::load_dir(&dir, &plan.vars_for(lab, "ci"))
                    .unwrap_or_else(|e| panic!("{} ({lab}): {e:#}", dir.display()));
            }
            let objects = manifests::load_dir(&dir, &plan.vars_for(Lab::Local, "ci"))
                .unwrap_or_else(|e| panic!("{}: {e:#}", dir.display()));
            let prepared = manifests::prepare(
                objects,
                &Target {
                    namespace: "ci",
                    scenario: &scenario.id,
                    variant: &v.id,
                    image: None,
                },
            );
            for obj in &prepared {
                let labels = obj.metadata.labels.as_ref().unwrap();
                assert_eq!(labels[LABEL_SCENARIO], scenario.id);
            }
            checked += 1;
        }
    }
    assert!(
        checked >= 12,
        "expected inject dirs for the owned scenarios, found {checked}"
    );
}
