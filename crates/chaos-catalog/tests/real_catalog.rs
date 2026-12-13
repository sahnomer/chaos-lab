//! Lints the real in-repo catalog. Fails CI when any scenario breaks the schema.

use std::path::PathBuf;

use chaos_catalog::{Catalog, Validator};

fn catalog_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../scenarios")
}

#[test]
fn real_catalog_has_no_errors() {
    let catalog = Catalog::load(catalog_root()).expect("catalog loads");
    assert!(
        catalog
            .entries
            .iter()
            .any(|e| e.dir_name == "pod-oomkilled"),
        "expected the seed scenario to be present"
    );
    let report = Validator::default().validate(&catalog);
    for f in &report.findings {
        eprintln!("{f}");
    }
    let errors: Vec<_> = report.errors().collect();
    assert!(
        errors.is_empty(),
        "{} catalog error(s), see stderr",
        errors.len()
    );
}

#[test]
fn discover_finds_catalog_from_project_dir() {
    let found = Catalog::discover(env!("CARGO_MANIFEST_DIR").as_ref()).expect("discoverable");
    assert!(found.join("SCHEMA.md").is_file());
}
