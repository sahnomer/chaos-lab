use std::io::{self, Write};
use std::path::PathBuf;
use std::process::ExitCode;

use anyhow::{Context, Result};
use chaos_catalog::Catalog;
use chaosctl::cli::{Cli, Command};
use chaosctl::commands;
use clap::Parser;

#[tokio::main]
async fn main() -> ExitCode {
    let cli = Cli::parse();
    match run(cli).await {
        Ok(code) => code,
        Err(e) => {
            let _ = writeln!(io::stderr(), "error: {e:#}");
            ExitCode::FAILURE
        }
    }
}

fn load_catalog(path: Option<PathBuf>) -> Result<Catalog> {
    let root = match path {
        Some(p) => p,
        None => Catalog::discover(&std::env::current_dir().context("reading current directory")?)?,
    };
    Ok(Catalog::load(root)?)
}

async fn run(cli: Cli) -> Result<ExitCode> {
    let mut out = io::stdout().lock();
    match cli.command {
        Command::List {
            category,
            tag,
            output,
        } => {
            let catalog = load_catalog(cli.catalog)?;
            commands::list(
                &mut out,
                &catalog,
                category.as_deref(),
                tag.as_deref(),
                output,
            )?;
        }
        Command::Show { scenario, output } => {
            commands::show(&mut out, &load_catalog(cli.catalog)?, &scenario, output)?;
        }
        Command::Validate { strict, list_rules } => {
            return commands::validate(&mut out, &load_catalog(cli.catalog)?, strict, list_rules);
        }
        Command::Inject(args) => {
            commands::inject(&mut out, &load_catalog(cli.catalog)?, &args).await?;
        }
        Command::Run(args) => {
            return commands::run(&mut out, &load_catalog(cli.catalog)?, &args).await;
        }
        Command::Reset(args) => {
            commands::reset(&mut out, &load_catalog(cli.catalog)?, &args).await?;
        }
        Command::Snapshot(args) => commands::snapshot(&mut out, &args).await?,
    }
    Ok(ExitCode::SUCCESS)
}
