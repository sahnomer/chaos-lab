//! # chaosctl
//!
//! The chaos-lab control plane:
//!
//! * `inject` / `reset`: reproduce a variant on a live cluster with server-side apply
//!   (ordered plan steps, reversible node preparation),
//! * `run`: inject, wait for the symptom, reset (scriptable live regression).
//!
//! Only the thin kube-rs adapters talk to a cluster; manifest rendering, node-prep planning
//! and wait conditions are pure and tested without one.

pub mod kube_ops;
pub mod manifests;
pub mod nodeprep;
pub mod wait;
