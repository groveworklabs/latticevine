//! `latticevine-verifier`: the only judge of whether Latticevine's steps are
//! verified. Every command answers on standard output in a versioned JSON
//! message, whose schema is generated from its type in `messages`. A refused
//! request answers `refusal/v1` and exits with status 1.

mod check;
mod crash;
mod git;
mod inventory;
mod ledger;
mod messages;
mod plan;
mod status;

use std::fs;
use std::path::{Path, PathBuf};
use std::process::ExitCode;

use clap::{Args, Parser, Subcommand};
use serde::Serialize;
use serde::de::DeserializeOwned;

use ledger::Ledger;
use messages::{
    Handoff, LedgerEvents, NOTE_LIMIT, Note, PATH_LIMIT, PATHS_LIMIT, Plan, PlanAccepted, Problem,
    ProblemKind, ProgressSaved, QUESTION_LIMIT, Record, Refusal, VerifierConfig, VerifierVersion,
    digest,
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
    /// Save an agent's progress note in the ledger: answer
    /// `progress_saved/v1`. A note is a claim: it never changes a step's state.
    SaveProgress {
        #[command(flatten)]
        request: Request,
        #[command(flatten)]
        ledger: LedgerArgs,
        /// The step the note is about.
        #[arg(long)]
        step: Option<String>,
        /// The note, at most 1,024 bytes.
        #[arg(long)]
        note: String,
        /// A path the note concerns; repeat for each, at most 16.
        #[arg(long = "path")]
        paths: Vec<String>,
        /// A question left unresolved, at most 512 bytes.
        #[arg(long)]
        question: Option<String>,
    },
    /// Answer `status/v1`: each step's state and eligibility, why any
    /// evidence is stale, the next check and the current edits. It writes
    /// nothing.
    Status {
        #[command(flatten)]
        inspect: Inspect,
    },
    /// Answer `handoff/v1`: the status as Markdown of at most 6 KiB for the
    /// next session. It writes nothing.
    Handoff {
        #[command(flatten)]
        inspect: Inspect,
    },
    /// Inventory a checkout without writing to it: answer `inventory/v1`
    /// with the per-file manifest of its eligible inputs, their workspace
    /// digest, and the digest of its patch against the base commit.
    Inventory {
        /// The verifier's `verifier_config/v1` file.
        #[arg(long)]
        config: PathBuf,
        /// The ID of the base commit the patch starts from. The verifier reads
        /// no ref from the checkout, so a branch or tag name is refused.
        #[arg(long)]
        base: String,
        /// Also write the patch's bytes, which `patch_digest` digests, to
        /// this file, outside the checkout.
        #[arg(long)]
        patch_to: Option<PathBuf>,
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

/// What the read-only status and handoff read.
#[derive(Args)]
struct Inspect {
    /// The verifier's `verifier_config/v1` file, as the checks ran with it.
    #[arg(long)]
    config: PathBuf,
    /// The ID of the base commit the current edits are measured from. The
    /// verifier reads no ref from the checkout, so a branch or tag name is
    /// refused.
    #[arg(long)]
    base: String,
    /// The ledger's directory; by default, the checkout's ledger under
    /// `$LATTICEVINE_LEDGER_DIR`.
    #[arg(long)]
    ledger: Option<PathBuf>,
    /// The checkout's top directory.
    checkout: PathBuf,
}

impl Inspect {
    fn status(&self) -> Result<(messages::Status, PathBuf), Vec<Problem>> {
        let config = read::<VerifierConfig>(&self.config, VerifierConfig::MARKER)?;
        inventory::check_config(&config)?;
        let directory = match &self.ledger {
            Some(directory) => directory.clone(),
            None => ledger::found(&self.checkout)?,
        };
        let status = status::status(&config, &self.base, &directory, &self.checkout)?;
        Ok((status, directory))
    }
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
        Command::SaveProgress {
            request,
            ledger,
            step,
            note,
            paths,
            question,
        } => {
            let note = Note {
                step,
                note,
                paths,
                question,
            };
            save_progress(&request, &ledger, note).map(|saved| json(&saved))
        }
        Command::Status { inspect } => inspect.status().map(|(status, _)| json(&status)),
        Command::Handoff { inspect } => inspect.status().map(|(status, directory)| {
            let full = [
                "latticevine-verifier status --config".to_owned(),
                quote(&inspect.config.to_string_lossy()),
                "--base".to_owned(),
                status.base.clone(),
                "--ledger".to_owned(),
                quote(&directory.to_string_lossy()),
                quote(&inspect.checkout.to_string_lossy()),
            ]
            .join(" ");
            json(&Handoff::new(status::handoff(&status, &full)))
        }),
        Command::Inventory {
            config,
            base,
            patch_to,
            checkout,
        } => read::<VerifierConfig>(&config, VerifierConfig::MARKER)
            .and_then(|config| inventory::inventory(&checkout, &base, &config, patch_to.as_deref()))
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
        goal: plan.goal.clone(),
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

/// Records an agent's progress note, or answers what a repeat recorded.
fn save_progress(
    request: &Request,
    ledger: &LedgerArgs,
    note: Note,
) -> Result<ProgressSaved, Vec<Problem>> {
    let mut problems = Vec::new();
    let mut too_long = |what: &str, limit: usize| {
        let detail = format!("the {what} is longer than {limit} bytes");
        problems.push(Problem::new(ProblemKind::TooLong, &[], detail));
    };
    if note.note.len() > NOTE_LIMIT {
        too_long("note", NOTE_LIMIT);
    }
    if note
        .question
        .as_ref()
        .is_some_and(|q| q.len() > QUESTION_LIMIT)
    {
        too_long("question", QUESTION_LIMIT);
    }
    if note.paths.len() > PATHS_LIMIT {
        let detail = format!("a note names at most {PATHS_LIMIT} paths");
        problems.push(Problem::new(ProblemKind::TooLong, &[], detail));
    }
    if note.paths.iter().any(|path| path.len() > PATH_LIMIT) {
        let detail = format!("a path is longer than {PATH_LIMIT} bytes");
        problems.push(Problem::new(ProblemKind::TooLong, &[], detail));
    }
    if !problems.is_empty() {
        return Err(problems);
    }
    let mut ledger = Ledger::open(&ledger.directory()?)?;
    if let Some(step) = &note.step {
        let Some(Record::PlanAccepted { steps, .. }) = ledger.plan()? else {
            let detail = "the ledger holds no accepted plan".to_owned();
            return Err(vec![Problem::new(ProblemKind::NoPlan, &[], detail)]);
        };
        if !steps.iter().any(|planned| &planned.id == step) {
            let detail = format!("the plan has no step {step:?}");
            return Err(vec![Problem::new(
                ProblemKind::UnknownStep,
                &[step],
                detail,
            )]);
        }
    }
    let asked = serde_json::json!({"command": "save-progress", "note": note});
    let request_digest = digest(asked.to_string().as_bytes());
    let Record::ProgressSaved(note) = ledger.record(
        &request.request_id,
        &request_digest,
        Record::ProgressSaved(note),
    )?
    else {
        let detail = format!("request {} recorded no note", request.request_id);
        return Err(vec![Problem::new(ProblemKind::LedgerFailed, &[], detail)]);
    };
    Ok(ProgressSaved::new(note))
}

/// A path as a shell word: quoted unless it is plainly safe.
fn quote(word: &str) -> String {
    let plain = |c: char| c.is_ascii_alphanumeric() || "/._-:@%+=,".contains(c);
    if !word.is_empty() && word.chars().all(plain) {
        word.to_owned()
    } else {
        format!("'{}'", word.replace('\'', r"'\''"))
    }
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
