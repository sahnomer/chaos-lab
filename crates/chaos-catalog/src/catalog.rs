//! Discovering and loading the on-disk catalog.

use std::fs;
use std::path::{Path, PathBuf};

use crate::model::Scenario;

#[derive(Debug, thiserror::Error)]
pub enum CatalogError {
    #[error("catalog directory {0} does not exist")]
    Missing(PathBuf),
    #[error("could not find a `scenarios/SCHEMA.md` above {0}; pass --catalog")]
    NotFound(PathBuf),
    #[error("i/o error reading {path}: {source}")]
    Io {
        path: PathBuf,
        #[source]
        source: std::io::Error,
    },
    #[error("unknown scenario `{query}`; run `chaosctl list` to see available scenarios")]
    UnknownScenario { query: String },
    #[error("scenario `{query}` is ambiguous, qualify it with its category: {candidates:?}")]
    Ambiguous {
        query: String,
        candidates: Vec<String>,
    },
    #[error("scenario at {path} failed to parse: {message}")]
    Invalid { path: PathBuf, message: String },
}

fn io_err(path: &Path) -> impl FnOnce(std::io::Error) -> CatalogError + '_ {
    move |source| CatalogError::Io {
        path: path.to_path_buf(),
        source,
    }
}

/// One `<category>/<scenario>/` directory. Parse failures are kept (not raised) so the
/// linter can report every broken scenario in one pass.
#[derive(Debug, Clone)]
pub struct ScenarioEntry {
    /// Absolute-ish path to the scenario directory.
    pub dir: PathBuf,
    /// Name of the parent (category) directory.
    pub category_dir: String,
    /// Name of the scenario directory.
    pub dir_name: String,
    pub parsed: Result<Scenario, String>,
}

impl ScenarioEntry {
    /// `category/dir-name`, the stable qualified name.
    pub fn qualified_name(&self) -> String {
        format!("{}/{}", self.category_dir, self.dir_name)
    }

    pub fn fixtures_dir(&self, variant: &str) -> PathBuf {
        self.dir.join("fixtures").join(variant)
    }

    /// The directory holding live-injection assets for `variant`
    /// (honours a `live_inject` path when set, defaults to `inject/<variant>/`; the
    /// `eks-only` keyword also uses the default).
    pub fn inject_dir(&self, variant: &str) -> PathBuf {
        let declared = self
            .parsed
            .as_ref()
            .ok()
            .and_then(|s| s.variant(variant))
            .and_then(|v| v.live_inject_path());
        match declared {
            Some(rel) => self.dir.join(rel.trim_end_matches('/')),
            None => self.dir.join("inject").join(variant),
        }
    }

    /// The parsed scenario, or a [`CatalogError::Invalid`].
    pub fn scenario(&self) -> Result<&Scenario, CatalogError> {
        self.parsed
            .as_ref()
            .map_err(|message| CatalogError::Invalid {
                path: self.dir.clone(),
                message: message.clone(),
            })
    }
}

#[derive(Debug, Clone)]
pub struct Catalog {
    pub root: PathBuf,
    pub entries: Vec<ScenarioEntry>,
}

impl Catalog {
    /// Walks up from `start` looking for a `scenarios/` directory that contains `SCHEMA.md`.
    pub fn discover(start: &Path) -> Result<PathBuf, CatalogError> {
        start
            .ancestors()
            .flat_map(|dir| [dir.join("scenarios"), dir.to_path_buf()])
            .find(|candidate| candidate.join("SCHEMA.md").is_file())
            .ok_or_else(|| CatalogError::NotFound(start.to_path_buf()))
    }

    /// Loads every `<category>/<scenario>/scenario.yaml` under `root`.
    pub fn load(root: impl Into<PathBuf>) -> Result<Self, CatalogError> {
        let root = root.into();
        if !root.is_dir() {
            return Err(CatalogError::Missing(root));
        }
        let mut entries = Vec::new();
        for category in sorted_subdirs(&root)? {
            let category_dir = file_name(&category);
            for dir in sorted_subdirs(&category)? {
                let manifest = dir.join("scenario.yaml");
                if !manifest.is_file() {
                    continue;
                }
                let text = fs::read_to_string(&manifest).map_err(io_err(&manifest))?;
                let parsed = serde_yaml_ng::from_str::<Scenario>(&text).map_err(|e| e.to_string());
                entries.push(ScenarioEntry {
                    dir_name: file_name(&dir),
                    category_dir: category_dir.clone(),
                    dir,
                    parsed,
                });
            }
        }
        Ok(Self { root, entries })
    }

    /// Successfully parsed scenarios with their entries.
    pub fn scenarios(&self) -> impl Iterator<Item = (&ScenarioEntry, &Scenario)> {
        self.entries
            .iter()
            .filter_map(|e| e.parsed.as_ref().ok().map(|s| (e, s)))
    }

    /// Resolves `id` or `category/id`.
    pub fn find(&self, query: &str) -> Result<&ScenarioEntry, CatalogError> {
        let matches: Vec<&ScenarioEntry> = match query.split_once('/') {
            Some((cat, id)) => self
                .entries
                .iter()
                .filter(|e| e.category_dir == cat && e.dir_name == id)
                .collect(),
            None => self
                .entries
                .iter()
                .filter(|e| e.dir_name == query)
                .collect(),
        };
        match matches.as_slice() {
            [] => Err(CatalogError::UnknownScenario {
                query: query.to_owned(),
            }),
            [one] => Ok(one),
            many => Err(CatalogError::Ambiguous {
                query: query.to_owned(),
                candidates: many.iter().map(|e| e.qualified_name()).collect(),
            }),
        }
    }
}

pub(crate) fn sorted_subdirs(dir: &Path) -> Result<Vec<PathBuf>, CatalogError> {
    let mut dirs = Vec::new();
    for entry in fs::read_dir(dir).map_err(io_err(dir))? {
        let path = entry.map_err(io_err(dir))?.path();
        if path.is_dir() && !file_name(&path).starts_with('.') {
            dirs.push(path);
        }
    }
    dirs.sort();
    Ok(dirs)
}

pub(crate) fn file_name(path: &Path) -> String {
    path.file_name()
        .map(|n| n.to_string_lossy().into_owned())
        .unwrap_or_default()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn write(root: &Path, rel: &str, body: &str) {
        let p = root.join(rel);
        fs::create_dir_all(p.parent().unwrap()).unwrap();
        fs::write(p, body).unwrap();
    }

    const MINI: &str = "id: x\ntitle: X\ncategory: kubernetes\nseverity: low\nvariants:\n  - {id: a, summary: s, root_cause: r}\n";

    #[test]
    fn loads_and_finds() {
        let tmp = tempfile::tempdir().unwrap();
        write(tmp.path(), "SCHEMA.md", "");
        write(tmp.path(), "kubernetes/x/scenario.yaml", MINI);
        write(tmp.path(), "aws/x/scenario.yaml", "not: [valid");
        write(tmp.path(), "aws/no-manifest/README.md", "");

        let cat = Catalog::load(tmp.path()).unwrap();
        assert_eq!(cat.entries.len(), 2);
        assert_eq!(cat.scenarios().count(), 1);
        assert!(matches!(cat.find("x"), Err(CatalogError::Ambiguous { .. })));
        assert_eq!(cat.find("kubernetes/x").unwrap().dir_name, "x");
        assert!(cat.find("aws/x").unwrap().scenario().is_err());
        assert!(matches!(
            cat.find("nope"),
            Err(CatalogError::UnknownScenario { .. })
        ));

        let nested = tmp.path().join("kubernetes/x");
        assert_eq!(Catalog::discover(&nested).unwrap(), tmp.path());
    }

    #[test]
    fn inject_dir_honours_live_inject() {
        let tmp = tempfile::tempdir().unwrap();
        write(
            tmp.path(),
            "kubernetes/x/scenario.yaml",
            &MINI.replace("root_cause: r}", "root_cause: r, live_inject: custom/a/}"),
        );
        let cat = Catalog::load(tmp.path()).unwrap();
        let e = cat.find("x").unwrap();
        assert_eq!(e.inject_dir("a"), e.dir.join("custom/a"));
        assert_eq!(e.inject_dir("b"), e.dir.join("inject/b"));

        write(
            tmp.path(),
            "kubernetes/x/scenario.yaml",
            &MINI.replace("root_cause: r}", "root_cause: r, live_inject: eks-only}"),
        );
        let cat = Catalog::load(tmp.path()).unwrap();
        let e = cat.find("x").unwrap();
        assert_eq!(e.inject_dir("a"), e.dir.join("inject/a"));
    }
}
