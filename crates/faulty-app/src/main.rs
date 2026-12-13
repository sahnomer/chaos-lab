use std::process::ExitCode;

use clap::{Parser, Subcommand};
use faulty_app::config::{LogMode, ServeArgs};
use faulty_app::loadgen::{self, LoadgenArgs};
use faulty_app::server::{AppState, router, spawn_background};
use faulty_app::{logging, startup};
use tokio::signal::unix::{SignalKind, signal};

#[derive(Debug, Parser)]
#[command(
    name = "faulty-app",
    version,
    about = "A deliberately misbehaving HTTP service for chaos-lab"
)]
#[command(args_conflicts_with_subcommands = true)]
struct Cli {
    #[command(subcommand)]
    command: Option<Command>,
    /// With no subcommand, `faulty-app` behaves like `faulty-app serve`.
    #[command(flatten)]
    serve: Box<ServeArgs>,
}

#[derive(Debug, Subcommand)]
enum Command {
    /// Run the HTTP service (default).
    Serve(Box<ServeArgs>),
    /// Generate HTTP load against a target.
    Loadgen(LoadgenArgs),
}

/// Exit code conventionally used when a process is terminated by SIGTERM (128 + 15).
const EXIT_SIGTERM: u8 = 143;

#[tokio::main]
async fn main() -> ExitCode {
    let cli = Cli::parse();
    match cli.command {
        Some(Command::Loadgen(args)) => {
            logging::init(LogMode::Normal);
            match loadgen::run(args).await {
                Ok(_) => ExitCode::SUCCESS,
                Err(e) => {
                    tracing::error!(error = %e, "load generation failed");
                    ExitCode::FAILURE
                }
            }
        }
        Some(Command::Serve(args)) => serve(*args).await,
        None => serve(*cli.serve).await,
    }
}

async fn serve(args: ServeArgs) -> ExitCode {
    let log_control = logging::init(args.faults.log_mode);
    let cfg = &args.startup;
    tracing::info!(service = %cfg.service_name, version = env!("CARGO_PKG_VERSION"), "starting");

    if let Err(e) = args.faults.validate() {
        tracing::error!(error = %e, "invalid fault configuration");
        return ExitCode::from(2);
    }
    if let Err(e) =
        startup::check_prerequisites(cfg, |k| std::env::var(k).ok(), std::path::Path::exists)
    {
        tracing::error!(error = %e, "startup failed: configuration incomplete");
        return ExitCode::from(u8::try_from(e.exit_code()).unwrap_or(1));
    }

    let mut sigterm = match signal(SignalKind::terminate()) {
        Ok(s) => s,
        Err(e) => {
            tracing::error!(error = %e, "cannot install SIGTERM handler");
            return ExitCode::FAILURE;
        }
    };

    // Slow startup phases run before the port is bound; SIGTERM (e.g. from a liveness kill)
    // interrupts them.
    let boot = async {
        startup::connect_dependency(cfg).await;
        startup::startup_delay(cfg).await;
    };
    tokio::select! {
        () = boot => {}
        _ = sigterm.recv() => {
            tracing::warn!("received SIGTERM during startup, exiting before ready");
            return ExitCode::from(EXIT_SIGTERM);
        }
    }

    let ballast = startup::allocate_ballast(cfg);
    let state = AppState::new(cfg.service_name.clone(), args.faults.clone(), log_control);
    state
        .metrics()
        .ballast_bytes
        .set(i64::try_from(ballast.len()).unwrap_or(i64::MAX));

    let listener = match tokio::net::TcpListener::bind(cfg.listen_addr).await {
        Ok(l) => l,
        Err(e) => {
            tracing::error!(addr = %cfg.listen_addr, error = %e, "failed to bind");
            return ExitCode::FAILURE;
        }
    };
    spawn_background(&state);
    state.set_ready(true);
    tracing::info!(addr = %cfg.listen_addr, faults = %serde_json::json!(args.faults), "server listening");

    let served = axum::serve(listener, router(state))
        .with_graceful_shutdown(async move {
            sigterm.recv().await;
            tracing::info!("received SIGTERM, draining connections");
        })
        .await;
    drop(ballast);
    match served {
        Ok(()) => {
            tracing::info!("shutdown complete");
            ExitCode::SUCCESS
        }
        Err(e) => {
            tracing::error!(error = %e, "server error");
            ExitCode::FAILURE
        }
    }
}
