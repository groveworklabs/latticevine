//! `latticevine-verifier`: the only judge of whether Latticevine's steps are
//! verified. Every command answers on standard output in a versioned JSON
//! message, whose schema is generated from its type in `messages`. A refused
//! request answers `refusal/v1` and exits with status 1.

mod check;
mod git;
mod inventory;
mod ledger;
mod messages;
mod plan;

use std::fs;
use std::path::{Path, PathBuf};
use std::process::ExitCode;

use clap::{Args, Parser, Subcommand};
use serde::Serialize;
use serde::de::DeserializeOwned;

use ledger::Ledger;
use messages::{
    LedgerEvents, Plan, PlanAccepted, Problem, ProblemKind, Record, Refusal, VerifierConfig,
    VerifierVersion, digest,
};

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
    /// Accept a `plan/v1` file for a thread and record it in the ledger:
    /// answer `plan_accepted/v1` with its digest and step order, or refuse it
    /// naming the steps involved. A repeated request answers what it recorded.
    AcceptPlan {
        #[command(flatten)]
        request: Request,
        /// The thread the plan is for, a UUID.
        #[arg(long, value_parser = uuid)]
        thread_id: String,
        #[command(flatten)]
        ledger: LedgerArgs,
        /// The plan file.
        plan: PathBuf,
    },
    /// List the ledger's events in `ledger_events/v1`, oldest first. It
    /// writes no event and takes no lock.
    Events {
        #[command(flatten)]
        ledger: LedgerArgs,
    },
    /// Run a check from the configuration's registry for a step of the
    /// accepted plan, recording its start and finish: answer
    /// `check_attempt/v1`. A repeated request answers its attempt, running
    /// or interrupted if it never finished; no second check starts while the
    /// lock is held.
    RunCheck {
        #[command(flatten)]
        request: Request,
        /// The verifier's `verifier_config/v1` file, with the command registry.
        #[arg(long)]
        config: PathBuf,
        /// The plan step the check verifies.
        #[arg(long)]
        step: String,
        /// The check's name in the registry.
        #[arg(long)]
        check: String,
        /// The ledger's directory; by default, the checkout's ledger under
        /// `$LATTICEVINE_LEDGER_DIR`.
        #[arg(long)]
        ledger: Option<PathBuf>,
        /// The checkout's top directory.
        checkout: PathBuf,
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

/// What every write command takes: its request ID.
#[derive(Args)]
struct Request {
    /// The request's ID, a UUID the workflow checkpointed before the call.
    #[arg(long, value_parser = uuid)]
    request_id: String,
}

/// Which ledger a command uses: named, or found from a checkout's real path.
#[derive(Args)]
#[group(required = true, multiple = false)]
struct LedgerArgs {
    /// The ledger's directory, outside every checkout.
    #[arg(long)]
    ledger: Option<PathBuf>,
    /// A checkout, whose ledger is found under `$LATTICEVINE_LEDGER_DIR`.
    #[arg(long)]
    checkout: Option<PathBuf>,
}

impl LedgerArgs {
    fn directory(&self) -> Result<PathBuf, Problem> {
        match (&self.ledger, &self.checkout) {
            (Some(ledger), _) => Ok(ledger.clone()),
            (None, Some(checkout)) => ledger::found(checkout),
            (None, None) => unreachable!("clap requires one of them"),
        }
    }
}

fn main() -> ExitCode {
    let reply = match Cli::parse().command {
        Command::Version => Ok(json(&VerifierVersion::current())),
        Command::AcceptPlan {
            request,
            thread_id,
            ledger,
            plan,
        } => accept_plan(&request, thread_id, &ledger, &plan).map(|accepted| json(&accepted)),
        Command::Events { ledger } => ledger
            .directory()
            .and_then(|directory| Ledger::read(&directory)?.events())
            .map(|events| json(&LedgerEvents::new(events)))
            .map_err(Vec::from),
        Command::RunCheck {
            request,
            config,
            step,
            check,
            ledger,
            checkout,
        } => read::<VerifierConfig>(&config, VerifierConfig::MARKER)
            .and_then(|config| {
                inventory::check_config(&config)?;
                let directory = match ledger {
                    Some(directory) => directory,
                    None => ledger::found(&checkout)?,
                };
                check::run_check(
                    &request.request_id,
                    &config,
                    &step,
                    &check,
                    &directory,
                    &checkout,
                )
            })
            .map(|attempt| json(&attempt)),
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

/// Accepts a plan and records it for the thread, or answers what a repeat of
/// the request recorded.
fn accept_plan(
    request: &Request,
    thread_id: String,
    ledger: &LedgerArgs,
    path: &Path,
) -> Result<PlanAccepted, Vec<Problem>> {
    let plan = read::<Plan>(path, Plan::MARKER)?;
    let accepted = plan::accept(&plan)?;
    let request_digest = digest(
        serde_json::json!({
            "command": "accept-plan",
            "thread_id": thread_id,
            "plan_digest": accepted.plan_digest,
        })
        .to_string()
        .as_bytes(),
    );
    let record = Record::PlanAccepted {
        thread_id,
        plan_digest: accepted.plan_digest,
        order: accepted.order,
        steps: plan::canonical(&plan).steps,
    };
    let mut ledger = Ledger::open(&ledger.directory()?)?;
    let Record::PlanAccepted {
        plan_digest, order, ..
    } = ledger.record(&request.request_id, &request_digest, record)?
    else {
        // The request digest names the command, so this cannot happen.
        let detail = format!("request {} recorded no plan", request.request_id);
        return Err(vec![Problem::new(ProblemKind::LedgerFailed, &[], detail)]);
    };
    Ok(PlanAccepted::new(plan_digest, order))
}

/// Parses a UUID in its canonical lowercase form, as `messages::UUID_PATTERN`.
fn uuid(text: &str) -> Result<String, String> {
    let valid = text.len() == 36
        && text.char_indices().all(|(at, c)| match at {
            8 | 13 | 18 | 23 => c == '-',
            _ => c.is_ascii_digit() || ('a'..='f').contains(&c),
        });
    if valid {
        Ok(text.to_owned())
    } else {
        Err("expected a lowercase UUID, such as 0b7c4f9e-3a1d-4e2f-9c8b-5d6e7f8a9b0c".into())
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

#[cfg(test)]
mod tests {
    use super::uuid;

    #[test]
    fn ids_are_lowercase_uuids() {
        assert!(uuid("0b7c4f9e-3a1d-4e2f-9c8b-5d6e7f8a9b0c").is_ok());
        for refused in [
            "",
            "0B7C4F9E-3A1D-4E2F-9C8B-5D6E7F8A9B0C",
            "0b7c4f9e3a1d4e2f9c8b5d6e7f8a9b0c",
            "0b7c4f9e-3a1d-4e2f-9c8b-5d6e7f8a9b0",
            "0b7c4f9e-3a1d-4e2f-9c8b_5d6e7f8a9b0c",
            "{0b7c4f9e-3a1d-4e2f-9c8b-5d6e7f8a9b0}",
        ] {
            assert!(uuid(refused).is_err(), "{refused:?}");
        }
    }
}
