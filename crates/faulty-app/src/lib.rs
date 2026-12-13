//! # faulty-app
//!
//! One small HTTP service whose misbehaviour is selected by configuration, so a single
//! image can reproduce many scenario variants: memory leaks, oversized working sets,
//! payload-proportional memory, slow or failing startup, slow/failing dependencies,
//! error-rate and latency injection, and log floods. It also ships a load generator
//! (`faulty-app loadgen`) for traffic-driven variants.

pub mod config;
pub mod loadgen;
pub mod logging;
pub mod memory;
pub mod metrics;
pub mod server;
pub mod startup;
