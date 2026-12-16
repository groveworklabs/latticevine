//! `latticevine-verifier`: the only judge of whether Latticevine's steps are
//! verified. Every command answers on standard output in a versioned JSON
//! message, whose schema is generated from its type in `messages`. A refused
//! request answers `refusal/v1` and exits with status 1.

mod git;
mod inventory;
mod messages;
mod plan;

use std::fs;
use std::path::{Path, PathBuf};
use std::process::ExitCode;

use clap::{Parser, Subcommand};
use serde::Serialize;

use messages::{Plan, Problem, ProblemKind, Refusal, VerifierConfig, VerifierVersion};
use serde::de::DeserializeOwned;

#[derive(Parser)]
#[command(version, about)]
struct Cli {
    #[command(subcommand)]
    command: Command,
}

#[derive(Subcommand)]
enum Command {
    /// Print this verifier's version as a `verifier_version/v1` message.
    Version,
    /// Accept a `plan/v1` file: answer `plan_accepted/v1` with its digest and
    /// step order, or refuse it naming the steps involved. It records nothing
    /// yet: the ledger arrives with issue #6.
    AcceptPlan {
        /// The plan file.
        plan: PathBuf,
    },
    /// Inventory a checkout without writing to it: answer `inventory/v1`
    /// with the per-file manifest of its eligible inputs, their workspace
    /// digest, and the digest of its patch against the base commit.
    Inventory {
        /// The verifier's `verifier_config/v1` file.
        #[arg(long)]
        config: PathBuf,
        /// The base commit the patch starts from.
        #[arg(long)]
        base: String,
        /// The checkout's top directory.
        checkout: PathBuf,
    },
}

fn main() -> ExitCode {
    let reply = match Cli::parse().command {
        Command::Version => Ok(json(&VerifierVersion::current())),
        Command::AcceptPlan { plan } => read::<Plan>(&plan, Plan::MARKER)
            .and_then(|plan| plan::accept(&plan))
            .map(|accepted| json(&accepted)),
        Command::Inventory {
            config,
            base,
            checkout,
        } => read::<VerifierConfig>(&config, VerifierConfig::MARKER)
            .and_then(|config| inventory::inventory(&checkout, &base, &config))
            .map(|inventory| json(&inventory)),
    };
    match reply {
        Ok(text) => {
            println!("{text}");
            ExitCode::SUCCESS
        }
        Err(problems) => {
            println!("{}", json(&Refusal::new(problems)));
            ExitCode::FAILURE
        }
    }
}

/// Reads a JSON input message, refusing it as unreadable when it cannot be.
fn read<T: DeserializeOwned>(path: &Path, marker: &str) -> Result<T, Vec<Problem>> {
    let unreadable = |detail: String| vec![Problem::new(ProblemKind::Unreadable, &[], detail)];
    let bytes = fs::read(path)
        .map_err(|error| unreadable(format!("cannot read {}: {error}", path.display())))?;
    serde_json::from_slice(&bytes)
        .map_err(|error| unreadable(format!("{} is not {marker}: {error}", path.display())))
}

fn json(message: &impl Serialize) -> String {
    serde_json::to_string(message).expect("every message serializes")
}
