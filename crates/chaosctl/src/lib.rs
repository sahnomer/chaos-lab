//! # chaosctl
//!
//! The chaos-lab control plane:
//!
//! * `list` / `show` / `validate`: browse and lint the scenario catalog,
//! * `inject` / `reset`: reproduce a variant on a live cluster with server-side apply
//!   (ordered plan steps, reversible node preparation),
//! * `run`: inject, wait for the symptom, snapshot, reset (scriptable live regression),
//! * `snapshot`: turn a live namespace back into an offline fixture.
//!
//! Cluster and metrics access are behind traits ([`snapshot::ClusterSource`],
//! [`snapshot::MetricsSource`]) so everything except the thin kube-rs adapters is tested
//! without a cluster.

pub mod cli;
pub mod commands;
pub mod kube_ops;
pub mod manifests;
pub mod nodeprep;
pub mod snapshot;
pub mod wait;
