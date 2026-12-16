//! The read-only status and the handoff. Each check's state comes from its
//! latest attempt, compared with the verification key of the inputs as they
//! are now; a step takes its most serious check's state. Neither writes to
//! the ledger or the checkout, and both give the same answer for the same
//! ledger and workspace.

use std::collections::{BTreeMap, HashMap};
use std::fmt::Write;
use std::fs;
use std::path::Path;

use serde_json::json;

use crate::check::{Inputs, MANIFEST, Measured};
use crate::git::Git;
use crate::inventory;
use crate::ledger::{self, Ledger};
use crate::messages::{
    Change, CheckFinished, CheckStarted, CheckStatus, Edit, Event, FileEntry, FileMode, Handoff,
    Next, Note, Problem, ProblemKind, Record, Staleness, State, Status, StepStatus, Verdict,
    VerifierConfig, digest, workspace_digest,
};

/// How many changed files a warning names before it counts the rest.
const FILES_NAMED: usize = 10;

/// Each step's state and eligibility, the current edits and the latest note.
pub fn status(
    config: &VerifierConfig,
    base: &str,
    directory: &Path,
    checkout: &Path,
) -> Result<Status, Vec<Problem>> {
    let events = Ledger::read(directory)?.events()?;
    let Some((thread_id, goal, plan_digest, order, steps)) =
        events.iter().rev().find_map(|event| match &event.record {
            Record::PlanAccepted {
                thread_id,
                goal,
                plan_digest,
                order,
                steps,
            } => Some((thread_id, goal, plan_digest, order, steps)),
            _ => None,
        })
    else {
        let detail = "the ledger holds no accepted plan".to_owned();
        return Err(vec![Problem::new(ProblemKind::NoPlan, &[], detail)]);
    };
    let attempts = Attempts::new(&events);
    let claim = events.iter().rev().find_map(|event| match &event.record {
        Record::ProgressSaved(note) => Some(note.clone()),
        _ => None,
    });
    let locked = ledger::lock_held(directory)?;

    let git = Git::open(checkout)?;
    let base = inventory::resolve(&git, base)?;
    let inputs = Inputs::new(&git, config, plan_digest);
    let measured = inputs.measure(None)?;
    let edits = inventory::edits(&git, &base, &measured.untracked)?;

    let judged = Judged {
        inputs: &inputs,
        measured: &measured,
        directory,
        locked,
    };
    let mut warnings = Vec::new();
    let mut states: HashMap<&str, State> = HashMap::new();
    let mut statuses = Vec::new();
    let mut evidence = Vec::new();
    // `order` puts each step after its prerequisites.
    for id in order {
        let step = steps
            .iter()
            .find(|step| &step.id == id)
            .expect("the order names each step");
        let checks: Vec<CheckStatus> = step
            .checks
            .iter()
            .map(|check| judged.check(id, check, attempts.latest(id, check), &mut warnings))
            .collect();
        for check in &step.checks {
            evidence.push(judged.evidence(id, check, attempts.latest(id, check)));
        }
        let state = checks
            .iter()
            .map(|check| check.state)
            .min()
            .unwrap_or(State::Missing);
        let blocked_by: Vec<String> = step
            .prerequisites
            .iter()
            .filter(|prerequisite| states.get(prerequisite.as_str()) != Some(&State::Verified))
            .cloned()
            .collect();
        states.insert(id, state);
        statuses.push(StepStatus {
            step: id.clone(),
            eligible: blocked_by.is_empty() && state != State::Verified,
            state,
            blocked_by,
            checks,
        });
    }
    let next = statuses.iter().find(|step| step.eligible).map(|step| Next {
        step: step.step.clone(),
        check: step
            .checks
            .iter()
            .find(|check| check.state != State::Verified)
            .map(|check| check.check.clone())
            .expect("an eligible step has a check that is not verified"),
    });
    Ok(Status::new(
        thread_id.clone(),
        goal.clone(),
        plan_digest.clone(),
        base,
        measured.workspace.clone(),
        digest(json!(evidence).to_string().as_bytes()),
        next,
        statuses,
        edits,
        claim,
        warnings,
    ))
}

/// Each check's latest attempt: its start, when it started, and its finish.
struct Attempts<'a> {
    latest: HashMap<(&'a str, &'a str), (&'a CheckStarted, &'a str)>,
    finished: HashMap<&'a str, &'a CheckFinished>,
}

type Attempt<'a> = (&'a CheckStarted, &'a str, Option<&'a CheckFinished>);

impl<'a> Attempts<'a> {
    fn new(events: &'a [Event]) -> Self {
        let mut attempts = Self {
            latest: HashMap::new(),
            finished: HashMap::new(),
        };
        for event in events {
            match &event.record {
                Record::CheckStarted(started) => {
                    let check = (started.step.as_str(), started.check.as_str());
                    let at = event.recorded_at.as_str();
                    attempts.latest.insert(check, (started, at));
                }
                Record::CheckFinished(finished) => {
                    attempts
                        .finished
                        .insert(finished.attempt_id.as_str(), finished);
                }
                Record::PlanAccepted { .. } | Record::ProgressSaved(_) => {}
            }
        }
        attempts
    }

    fn latest(&self, step: &str, check: &str) -> Option<Attempt<'a>> {
        let &(started, at) = self.latest.get(&(step, check))?;
        let finished = self.finished.get(started.attempt_id.as_str()).copied();
        Some((started, at, finished))
    }
}

struct Judged<'a> {
    inputs: &'a Inputs<'a>,
    measured: &'a Measured,
    directory: &'a Path,
    locked: bool,
}

impl Judged<'_> {
    /// What a check contributes to the evidence digest: its current key, and
    /// the sorted cases of its latest report if that report is for this key.
    fn evidence(&self, step: &str, check: &str, attempt: Option<Attempt>) -> serde_json::Value {
        let key = self
            .inputs
            .config
            .commands
            .get(check)
            .map(|command| self.inputs.key(self.measured, step, check, command));
        let mut cases: Vec<(String, serde_json::Value)> = attempt
            .and_then(|(started, _, finished)| {
                let finished = finished?;
                (Some(&started.key) == key.as_ref()).then(|| {
                    let cases = finished.cases.iter();
                    cases
                        .map(|case| (case.id.clone(), json!(case.outcome)))
                        .collect()
                })
            })
            .unwrap_or_default();
        cases.sort_by(|a, b| a.0.cmp(&b.0));
        json!({
            "step": step,
            "check": check,
            "key": key.map(|key| key.digest),
            "cases": cases,
        })
    }

    /// A check's state from its latest attempt and the inputs now.
    fn check(
        &self,
        step: &str,
        check: &str,
        attempt: Option<Attempt>,
        warnings: &mut Vec<String>,
    ) -> CheckStatus {
        let mut status = CheckStatus {
            check: check.to_owned(),
            state: State::Missing,
            attempt_id: None,
            started_at: None,
            reasons: Vec::new(),
            stale: None,
        };
        let Some(command) = self.inputs.config.commands.get(check) else {
            warnings.push(format!(
                "Step `{step}`: the registry has no check `{check}`, so the step cannot be verified."
            ));
            return status;
        };
        let Some((started, at, finished)) = attempt else {
            return status;
        };
        status.attempt_id = Some(started.attempt_id.clone());
        status.started_at = Some(at.to_owned());
        let named = format!("Step `{step}`: check `{check}`");
        let Some(finished) = finished else {
            status.state = if self.locked {
                warnings.push(format!(
                    "{named} is still running (attempt `{}`).",
                    started.attempt_id
                ));
                State::Running
            } else {
                warnings.push(format!(
                    "{named} was interrupted: attempt `{}` started at {at} and never finished.",
                    started.attempt_id
                ));
                State::Interrupted
            };
            return status;
        };

        let current = self.inputs.key(self.measured, step, check, command);
        if current != started.key {
            let before = json!(started.key.ingredients);
            let now = json!(current.ingredients);
            let ingredients: Vec<String> = before
                .as_object()
                .expect("ingredients are an object")
                .iter()
                .filter(|(name, digest)| now.get(name.as_str()) != Some(*digest))
                .map(|(name, _)| name.clone())
                .collect();
            let files = if ingredients.iter().any(|name| name == "workspace") {
                self.changed_files(started)
            } else {
                Some(Vec::new())
            };
            let mut warning = format!("{named} is stale: {} changed", ingredients.join(", "));
            match &files {
                Some(files) if !files.is_empty() => {
                    let shown: Vec<String> = files
                        .iter()
                        .take(FILES_NAMED)
                        .map(|edit| format!("{} `{}`", change(edit.change), edit.path))
                        .collect();
                    let _ = write!(warning, " ({}", shown.join(", "));
                    if files.len() > FILES_NAMED {
                        let _ = write!(warning, ", and {} more", files.len() - FILES_NAMED);
                    }
                    warning.push(')');
                }
                Some(_) => {}
                None => warning
                    .push_str(" (its manifest is missing or changed, so the files are unknown)"),
            }
            warning.push('.');
            warnings.push(warning);
            status.state = State::Stale;
            status.stale = Some(Staleness { ingredients, files });
            return status;
        }
        status.state = match finished.verdict {
            Verdict::Pass => State::Verified,
            Verdict::Fail => {
                warnings.push(format!("{named} fails for the current files."));
                State::Failed
            }
            Verdict::Inconclusive => {
                status.reasons = finished.reasons.clone();
                let reasons: Vec<String> = finished
                    .reasons
                    .iter()
                    .map(|reason| json!(reason).as_str().unwrap_or_default().replace('_', " "))
                    .collect();
                warnings.push(format!(
                    "{named} was inconclusive for the current files: {}.",
                    reasons.join(", ")
                ));
                State::Inconclusive
            }
        };
        status
    }

    /// The files that changed since an attempt's manifest, or none if the
    /// manifest is missing or no longer matches the key it was recorded with.
    fn changed_files(&self, started: &CheckStarted) -> Option<Vec<Edit>> {
        let path = self
            .directory
            .join("attempts")
            .join(&started.attempt_id)
            .join(MANIFEST);
        let before: Vec<FileEntry> = serde_json::from_slice(&fs::read(path).ok()?).ok()?;
        if workspace_digest(&before) != started.key.ingredients.workspace {
            return None;
        }
        let before: BTreeMap<&str, &FileEntry> = before
            .iter()
            .map(|file| (file.path.as_str(), file))
            .collect();
        let now: BTreeMap<&str, &FileEntry> = self
            .measured
            .files
            .iter()
            .map(|file| (file.path.as_str(), file))
            .collect();
        let mut paths: Vec<&str> = before.keys().chain(now.keys()).copied().collect();
        paths.sort_unstable();
        paths.dedup();
        let present =
            |file: Option<&&FileEntry>| file.is_some_and(|file| file.mode != FileMode::Deleted);
        Some(
            paths
                .into_iter()
                .filter(|path| before.get(path) != now.get(path))
                .map(|path| Edit {
                    path: path.to_owned(),
                    change: match (present(before.get(path)), present(now.get(path))) {
                        (false, _) => Change::Added,
                        (true, false) => Change::Deleted,
                        (true, true) => Change::Modified,
                    },
                })
                .collect(),
        )
    }
}

fn change(change: Change) -> &'static str {
    match change {
        Change::Added => "added",
        Change::Modified => "modified",
        Change::Deleted => "deleted",
    }
}

fn state(state: State) -> String {
    json!(state).as_str().unwrap_or_default().to_owned()
}

/// The handoff: Markdown of at most `Handoff::LIMIT` bytes. When the whole of
/// it would not fit, the lowest sections shrink, then go, and the link to the
/// full status and the warnings, near the top, stay.
pub fn handoff(status: &Status, full_status: &str) -> String {
    let goal = status
        .goal
        .as_deref()
        .unwrap_or("complete the accepted plan");
    let mut head = format!("# Handoff: {goal}\n\nFull status and inventory: `{full_status}`\n\n");
    let step = |id: &str| status.steps.iter().find(|step| step.step == id);
    match &status.next {
        Some(next) => {
            let _ = writeln!(
                head,
                "**Next:** run check `{}` for step `{}`.",
                next.check, next.step
            );
            let blocker = step(&next.step)
                .and_then(|step| step.checks.iter().find(|check| check.check == next.check))
                .map(blocker)
                .unwrap_or_default();
            let _ = writeln!(head, "**Blocker:** {blocker}\n");
        }
        None => head.push_str("**Next:** nothing: every step is verified.\n**Blocker:** none.\n\n"),
    }
    let mut warnings = String::from("## Warnings\n\n");
    if status.warnings.is_empty() {
        warnings.push_str("None.\n\n");
    }
    for warning in &status.warnings {
        let _ = writeln!(warnings, "- {warning}");
    }
    if !status.warnings.is_empty() {
        warnings.push('\n');
    }

    let mut steps = String::from("## Steps\n\n| Step | State | Checks |\n| :--- | :--- | :--- |\n");
    let mut compact_steps = String::from("## Steps\n\n");
    for step in &status.steps {
        let mut state = state(step.state);
        if !step.blocked_by.is_empty() {
            let blocked: Vec<String> = step.blocked_by.iter().map(|id| format!("`{id}`")).collect();
            let _ = write!(state, ", blocked by {}", blocked.join(", "));
        }
        let checks: Vec<String> = step
            .checks
            .iter()
            .map(|check| format!("`{}`: {}", check.check, self::state(check.state)))
            .collect();
        let _ = writeln!(
            steps,
            "| `{}` | {state} | {} |",
            step.step,
            checks.join("; ")
        );
        let _ = writeln!(compact_steps, "- `{}`: {state}", step.step);
    }
    steps.push('\n');
    compact_steps.push('\n');

    let reliable = status
        .steps
        .iter()
        .flat_map(|step| step.checks.iter().map(move |check| (step, check)))
        .filter(|(_, check)| matches!(check.state, State::Verified | State::Failed))
        .max_by(|(_, a), (_, b)| a.started_at.cmp(&b.started_at));
    let last = match reliable {
        Some((step, check)) => format!(
            "## Last reliable result\n\nCheck `{}` for step `{}` {} on the current files (attempt `{}`, started at {}).\n\n",
            check.check,
            step.step,
            if check.state == State::Verified { "passed" } else { "failed" },
            check.attempt_id.as_deref().unwrap_or_default(),
            check.started_at.as_deref().unwrap_or_default(),
        ),
        None => "## Last reliable result\n\nNone: no check has a complete report for the current files.\n\n".to_owned(),
    };

    let short = &status.base[..status.base.len().min(12)];
    let (edits, compact_edits) = if status.edits.is_empty() {
        let none = format!("## Current edits\n\nNone: the checkout matches base `{short}`.\n\n");
        (none.clone(), none)
    } else {
        let count = format!(
            "## Current edits\n\n{} files differ from base `{short}`",
            status.edits.len()
        );
        let mut edits = format!("{count}:\n\n");
        for edit in &status.edits {
            let _ = writeln!(edits, "- {} `{}`", change(edit.change), edit.path);
        }
        edits.push('\n');
        (edits, format!("{count}; the full status lists them.\n\n"))
    };

    let (claims, compact_claims) = match &status.claim {
        None => {
            let none = "## Claims, not verified\n\nNo progress note.\n".to_owned();
            (none.clone(), none)
        }
        Some(note) => (claims(note), "## Claims, not verified\n\nThe latest progress note is in the full status. It changes no step's state.\n".to_owned()),
    };

    // Highest priority first; the last shrinks first.
    let mut sections = [
        (steps, compact_steps),
        (last.clone(), last),
        (edits, compact_edits),
        (claims, compact_claims),
    ];
    let render = |sections: &[(String, String)]| {
        let mut text = head.clone() + &warnings;
        for (section, _) in sections {
            text.push_str(section);
        }
        text
    };
    let mut text = render(&sections);
    for index in (0..sections.len()).rev() {
        if text.len() <= Handoff::LIMIT {
            break;
        }
        sections[index].0 = sections[index].1.clone();
        text = render(&sections);
    }
    for index in (0..sections.len()).rev() {
        if text.len() <= Handoff::LIMIT {
            break;
        }
        sections[index].0 = String::new();
        text = render(&sections);
    }
    if text.len() > Handoff::LIMIT {
        let marker = "\n\n_Cut to fit 6 KiB: see the full status._\n";
        let mut end = Handoff::LIMIT - marker.len();
        while !text.is_char_boundary(end) {
            end -= 1;
        }
        text.truncate(end);
        text.push_str(marker);
    }
    text
}

fn blocker(check: &CheckStatus) -> String {
    let attempt = check.attempt_id.as_deref().unwrap_or_default();
    match check.state {
        State::Missing => "none: the check has not run yet.".to_owned(),
        State::Failed => {
            format!("its latest report fails for the current files (attempt `{attempt}`).")
        }
        State::Running => format!(
            "the check is still running (attempt `{attempt}`): wait for it, or stop its processes."
        ),
        State::Interrupted => format!(
            "the check was interrupted: attempt `{attempt}` started at {} and never finished. Rerun it.",
            check.started_at.as_deref().unwrap_or_default()
        ),
        State::Inconclusive => {
            format!("its latest attempt (`{attempt}`) was inconclusive. Rerun it.")
        }
        State::Stale => {
            let changed = check
                .stale
                .as_ref()
                .map(|stale| stale.ingredients.join(", "))
                .unwrap_or_default();
            format!("its evidence is stale: {changed} changed since attempt `{attempt}`. Rerun it.")
        }
        State::Verified => "none.".to_owned(),
    }
}

fn claims(note: &Note) -> String {
    let mut text = String::from(
        "## Claims, not verified\n\nThe latest progress note, as its author saved it. It changes no step's state.\n\n",
    );
    if let Some(step) = &note.step {
        let _ = writeln!(text, "About step `{step}`:\n");
    }
    for line in note.note.lines() {
        let _ = writeln!(text, "> {line}");
    }
    if !note.paths.is_empty() {
        let paths: Vec<String> = note.paths.iter().map(|path| format!("`{path}`")).collect();
        let _ = write!(text, "\nPaths: {}\n", paths.join(", "));
    }
    if let Some(question) = &note.question {
        let _ = write!(text, "\nUnresolved question: {question}\n");
    }
    text
}
