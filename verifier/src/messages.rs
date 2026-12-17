//! The verifier's JSON messages. Each carries a `message` marker of the form
//! `<message>/v<major>`, and its JSON Schema in `verifier/schemas` is generated
//! from its type here: run `make schemas`, never edit a schema by hand.

use std::collections::BTreeMap;
use std::path::PathBuf;

use schemars::JsonSchema;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

/// A step ID or a check's name: lowercase letters and digits, in words joined
/// by single hyphens.
pub const NAME_PATTERN: &str = "^[a-z0-9]+(-[a-z0-9]+)*$";
/// The longest goal a plan may state, in bytes.
pub const GOAL_LIMIT: usize = 500;
/// The longest progress note, in bytes.
pub const NOTE_LIMIT: usize = 1024;
/// The longest unresolved question a progress note may carry, in bytes.
pub const QUESTION_LIMIT: usize = 512;
/// The most paths a progress note may name, and the longest each may be.
pub const PATHS_LIMIT: usize = 16;
pub const PATH_LIMIT: usize = 256;
/// A SHA-256 digest, as the shared contract writes every digest.
pub const DIGEST_PATTERN: &str = "^sha256:[0-9a-f]{64}$";
/// A UUID in its canonical lowercase form, as request and thread IDs are written.
pub const UUID_PATTERN: &str = "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$";

/// The SHA-256 digest of bytes, written as `DIGEST_PATTERN` requires.
pub fn digest(bytes: &[u8]) -> String {
    let hex: String = Sha256::digest(bytes)
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect();
    format!("sha256:{hex}")
}

/// The verifier's version, so that the workflow can refuse a verifier
/// other than the one it was released with.
#[derive(Serialize, JsonSchema)]
pub struct VerifierVersion {
    /// The message marker.
    #[schemars(extend("const" = VerifierVersion::MARKER))]
    message: &'static str,
    /// The verifier's package version.
    version: &'static str,
}

impl VerifierVersion {
    pub const MARKER: &str = "verifier_version/v1";

    pub fn current() -> Self {
        Self {
            message: Self::MARKER,
            version: env!("CARGO_PKG_VERSION"),
        }
    }
}

/// A plan: the steps of one feature, each with its prerequisites and the
/// named checks that verify it. Unknown fields are refused.
#[derive(Clone, Serialize, Deserialize, JsonSchema)]
#[serde(deny_unknown_fields)]
pub struct Plan {
    /// The message marker.
    #[schemars(extend("const" = Plan::MARKER))]
    pub message: String,
    /// What the feature is for, in a sentence or two: the handoff's goal.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    #[schemars(length(max = 500))]
    pub goal: Option<String>,
    /// The steps, in any order: the verifier orders them by their
    /// prerequisites, and the order in the file changes neither that order nor
    /// the plan's digest.
    #[schemars(length(min = 1))]
    pub steps: Vec<Step>,
}

impl Plan {
    pub const MARKER: &str = "plan/v1";
}

/// One step of a plan.
#[derive(Clone, Serialize, Deserialize, JsonSchema)]
#[serde(deny_unknown_fields)]
pub struct Step {
    /// The step's stable ID, unique in the plan.
    #[schemars(pattern(NAME_PATTERN))]
    pub id: String,
    /// The IDs of the steps that come before this one.
    #[schemars(inner(pattern(NAME_PATTERN)))]
    pub prerequisites: Vec<String>,
    /// The acceptance checks: the names of verification commands in the
    /// verifier's command registry, whose passing reports verify this step.
    #[schemars(length(min = 1), inner(pattern(NAME_PATTERN)))]
    pub checks: Vec<String>,
}

/// The reply to an accepted plan.
#[derive(Serialize, JsonSchema)]
pub struct PlanAccepted {
    /// The message marker.
    #[schemars(extend("const" = PlanAccepted::MARKER))]
    message: &'static str,
    /// The SHA-256 digest of the plan's canonical form: the same plan always
    /// has the same digest, however its file is laid out.
    #[schemars(pattern(DIGEST_PATTERN))]
    pub plan_digest: String,
    /// Every step ID once, each after its prerequisites, in the order
    /// petgraph's topological sort gives.
    pub order: Vec<String>,
}

impl PlanAccepted {
    pub const MARKER: &str = "plan_accepted/v1";

    pub fn new(plan_digest: String, order: Vec<String>) -> Self {
        Self {
            message: Self::MARKER,
            plan_digest,
            order,
        }
    }
}

/// The reply to a request the verifier refused, which recorded nothing, or
/// could not finish: a check that started and could not finish reads as
/// interrupted.
#[derive(Serialize, JsonSchema)]
pub struct Refusal {
    /// The message marker.
    #[schemars(extend("const" = Refusal::MARKER))]
    message: &'static str,
    /// Every problem found, at least one.
    #[schemars(length(min = 1))]
    pub problems: Vec<Problem>,
}

impl Refusal {
    pub const MARKER: &str = "refusal/v1";

    pub fn new(problems: Vec<Problem>) -> Self {
        Self {
            message: Self::MARKER,
            problems,
        }
    }
}

/// One reason for a refusal.
#[derive(Debug, PartialEq, Serialize, JsonSchema)]
pub struct Problem {
    pub kind: ProblemKind,
    /// The IDs of the steps involved, sorted; empty when no step is.
    pub steps: Vec<String>,
    /// The problem in words, for a person.
    pub detail: String,
}

impl From<Problem> for Vec<Problem> {
    fn from(problem: Problem) -> Self {
        vec![problem]
    }
}

impl Problem {
    pub fn new(kind: ProblemKind, steps: &[&str], detail: String) -> Self {
        let mut steps: Vec<String> = steps.iter().map(|&step| step.to_owned()).collect();
        steps.sort();
        steps.dedup();
        Self {
            kind,
            steps,
            detail,
        }
    }
}

/// The verifier's configuration. Unknown fields are refused.
#[derive(Serialize, Deserialize, JsonSchema)]
#[serde(deny_unknown_fields)]
pub struct VerifierConfig {
    /// The message marker.
    #[schemars(extend("const" = VerifierConfig::MARKER))]
    pub message: String,
    /// Patterns, in `.gitignore` syntax, for untracked files that are never
    /// inputs, such as `.venv/`. Like `.gitignore`, they never hide a tracked file.
    pub exclude: Vec<String>,
    /// The lockfile, from the checkout's top, whose bytes every verification
    /// key covers, such as `uv.lock`.
    #[serde(default)]
    pub lockfile: Option<String>,
    /// The `parcel-desk` release the checks come from.
    #[serde(default)]
    pub parcel_desk: Option<Pin>,
    /// The environment variables a check sees, by name, with the verifier's
    /// values. A check sees no others, except `PYTHONDONTWRITEBYTECODE=1`,
    /// `PYTEST_ADDOPTS` with `-p no:cacheprovider`, and `TMPDIR` in its own
    /// attempt directory.
    #[serde(default)]
    #[schemars(inner(pattern("^[A-Za-z_][A-Za-z0-9_]*$")))]
    pub environment: Vec<String>,
    /// Commands, each a program and its arguments, whose exit status and
    /// output fingerprint the toolchain, along with the verifier's version
    /// and `git --version`. They see the checks' environment.
    #[serde(default)]
    #[schemars(inner(length(min = 1)))]
    pub toolchain: Vec<Vec<String>>,
    /// The named command registry: the checks a plan's steps may name.
    #[serde(default)]
    pub commands: BTreeMap<String, CheckCommand>,
}

impl VerifierConfig {
    pub const MARKER: &str = "verifier_config/v1";
}

/// A pinned release: its tag, the commit the tag names, and the clone the
/// checks run from.
#[derive(Serialize, Deserialize, JsonSchema)]
#[serde(deny_unknown_fields)]
pub struct Pin {
    pub tag: String,
    #[schemars(pattern("^[0-9a-f]{40}$"))]
    pub commit: String,
    /// The clone's top directory. Every verification key covers its files,
    /// counted as a checkout's eligible files are, so a change to them makes
    /// evidence stale.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub clone: Option<PathBuf>,
}

/// A check in the registry. Unknown fields are refused.
#[derive(Serialize, Deserialize, JsonSchema)]
#[serde(deny_unknown_fields)]
pub struct CheckCommand {
    /// The command's version: change it whenever what the check means
    /// changes, so that results from the earlier version go stale.
    pub version: String,
    /// The program and its arguments. In each, `{checkout}` stands for the
    /// path of a copy of exactly the checkout's eligible files, in the
    /// attempt directory and as the key records them, and `{report}` for the
    /// JUnit report's path in the attempt directory.
    #[schemars(length(min = 1))]
    pub argv: Vec<String>,
    /// The test cases the report must hold, exactly these, each written
    /// `<classname>::<name>` from its JUnit `testcase`.
    #[schemars(length(min = 1))]
    pub cases: Vec<String>,
    /// How long the check may run before its process group is killed.
    #[schemars(range(min = 1))]
    pub timeout_seconds: u64,
}

/// A checkout's inventory: its eligible inputs, their digest, and the
/// digest of its patch against the base commit.
#[derive(Serialize, JsonSchema)]
pub struct Inventory {
    /// The message marker.
    #[schemars(extend("const" = Inventory::MARKER))]
    message: &'static str,
    /// The base commit's full ID.
    #[schemars(pattern("^[0-9a-f]{40}$"))]
    pub base: String,
    /// The SHA-256 digest of `files`: it changes when any eligible file is
    /// added, removed, or changes its bytes or mode.
    #[schemars(pattern(DIGEST_PATTERN))]
    pub workspace_digest: String,
    /// The SHA-256 digest of the binary-safe patch from the base commit to the
    /// eligible files on disk.
    #[schemars(pattern(DIGEST_PATTERN))]
    pub patch_digest: String,
    /// The per-file manifest: every eligible file, sorted by path.
    pub files: Vec<FileEntry>,
}

impl Inventory {
    pub const MARKER: &str = "inventory/v1";

    pub fn new(base: String, files: Vec<FileEntry>, patch_digest: String) -> Self {
        Self {
            message: Self::MARKER,
            base,
            workspace_digest: workspace_digest(&files),
            patch_digest,
            files,
        }
    }
}

/// The workspace digest: the SHA-256 digest of the per-file manifest.
pub fn workspace_digest(files: &[FileEntry]) -> String {
    digest(&serde_json::to_vec(files).expect("a manifest always serializes"))
}

/// One eligible file.
#[derive(Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct FileEntry {
    /// The path from the checkout's root, with `/` between its parts.
    pub path: String,
    pub mode: FileMode,
    /// The SHA-256 digest of the file's bytes, or of a link's target; absent
    /// for a deleted file.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    #[schemars(pattern(DIGEST_PATTERN))]
    pub digest: Option<String>,
}

/// A file's kind, as Git records it.
#[derive(Clone, Copy, PartialEq, Serialize, Deserialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum FileMode {
    /// A regular file (Git's 100644).
    Regular,
    /// A file its owner can execute (Git's 100755).
    Executable,
    /// A symbolic link (Git's 120000).
    Symlink,
    /// A tracked file missing from the disk.
    Deleted,
}

/// The ledger's events, oldest first: the reply to `events`, which writes
/// nothing.
#[derive(Serialize, JsonSchema)]
pub struct LedgerEvents {
    /// The message marker.
    #[schemars(extend("const" = LedgerEvents::MARKER))]
    message: &'static str,
    pub events: Vec<Event>,
}

impl LedgerEvents {
    pub const MARKER: &str = "ledger_events/v1";

    pub fn new(events: Vec<Event>) -> Self {
        Self {
            message: Self::MARKER,
            events,
        }
    }
}

/// One event of the ledger.
#[derive(Serialize, JsonSchema)]
pub struct Event {
    /// The event's place in the ledger: 1 for the first, then one more for each.
    #[schemars(range(min = 1))]
    pub sequence: i64,
    /// When it was recorded, in UTC to the millisecond, such as
    /// `2026-12-15T09:30:00.000Z`.
    pub recorded_at: String,
    /// The ID of the write request that recorded it.
    #[schemars(pattern(UUID_PATTERN))]
    pub request_id: String,
    #[serde(flatten)]
    pub record: Record,
}

/// What an event records, by its kind.
#[derive(Serialize, Deserialize, JsonSchema)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum Record {
    /// A plan accepted for a thread, recorded before the thread first runs.
    PlanAccepted {
        /// The thread the plan is for: one feature in one checkout.
        #[schemars(pattern(UUID_PATTERN))]
        thread_id: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        goal: Option<String>,
        #[schemars(pattern(DIGEST_PATTERN))]
        plan_digest: String,
        /// Every step ID once, each after its prerequisites.
        order: Vec<String>,
        /// The plan's steps in canonical form, sorted by ID: their
        /// prerequisites are the plan's dependency edges.
        steps: Vec<Step>,
    },
    /// A check about to run, committed before it starts.
    CheckStarted(CheckStarted),
    /// A check that ran, with its report judged and its key recomputed.
    CheckFinished(CheckFinished),
    /// An agent's note: its claim, never evidence.
    ProgressSaved(Note),
}

/// A progress note an agent saved: what it believes, carried as its claim
/// apart from verified results. It never changes a step's state.
#[derive(Clone, Serialize, Deserialize, JsonSchema)]
pub struct Note {
    /// The step the note is about, if any.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    #[schemars(pattern(NAME_PATTERN))]
    pub step: Option<String>,
    #[schemars(length(max = 1024))]
    pub note: String,
    /// Paths from the checkout's top that the note concerns.
    #[schemars(length(max = 16), inner(length(max = 256)))]
    pub paths: Vec<String>,
    /// A question the agent left unresolved.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    #[schemars(length(max = 512))]
    pub question: Option<String>,
}

/// The reply to `save-progress`: the note as recorded.
#[derive(Serialize, JsonSchema)]
pub struct ProgressSaved {
    /// The message marker.
    #[schemars(extend("const" = ProgressSaved::MARKER))]
    message: &'static str,
    #[serde(flatten)]
    pub note: Note,
}

impl ProgressSaved {
    pub const MARKER: &str = "progress_saved/v1";

    pub fn new(note: Note) -> Self {
        Self {
            message: Self::MARKER,
            note,
        }
    }
}

/// The reply to `status`: each step's state and eligibility from the ledger
/// and the checkout as they are now. It writes nothing.
#[derive(Serialize, JsonSchema)]
pub struct Status {
    /// The message marker.
    #[schemars(extend("const" = Status::MARKER))]
    message: &'static str,
    #[schemars(pattern(UUID_PATTERN))]
    pub thread_id: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub goal: Option<String>,
    #[schemars(pattern(DIGEST_PATTERN))]
    pub plan_digest: String,
    /// The base commit's full ID.
    #[schemars(pattern("^[0-9a-f]{40}$"))]
    pub base: String,
    #[schemars(pattern(DIGEST_PATTERN))]
    pub workspace_digest: String,
    /// The SHA-256 digest of every check's current verification key and the
    /// sorted case IDs and outcomes of its latest report for those inputs. It
    /// holds no time, attempt ID, log or report bytes, so a rerun on unchanged
    /// files gives the same digest.
    #[schemars(pattern(DIGEST_PATTERN))]
    pub evidence_digest: String,
    /// The earliest eligible step and the first of its checks to run, or
    /// none when every step is verified or none is eligible.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub next: Option<Next>,
    /// Every step, in plan order.
    pub steps: Vec<StepStatus>,
    /// The eligible files that differ from the base commit.
    pub edits: Vec<Edit>,
    /// The latest progress note: a claim, not a verified result.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub claim: Option<Note>,
    /// What needs attention, in words.
    pub warnings: Vec<String>,
}

impl Status {
    pub const MARKER: &str = "status/v1";

    #[allow(clippy::too_many_arguments)]
    pub fn new(
        thread_id: String,
        goal: Option<String>,
        plan_digest: String,
        base: String,
        workspace_digest: String,
        evidence_digest: String,
        next: Option<Next>,
        steps: Vec<StepStatus>,
        edits: Vec<Edit>,
        claim: Option<Note>,
        warnings: Vec<String>,
    ) -> Self {
        Self {
            message: Self::MARKER,
            thread_id,
            goal,
            plan_digest,
            base,
            workspace_digest,
            evidence_digest,
            next,
            steps,
            edits,
            claim,
            warnings,
        }
    }
}

/// The next thing to do: a step and one of its checks.
#[derive(Clone, Serialize, JsonSchema)]
pub struct Next {
    #[schemars(pattern(NAME_PATTERN))]
    pub step: String,
    #[schemars(pattern(NAME_PATTERN))]
    pub check: String,
}

/// A step's state from its own evidence, and whether it can run now.
#[derive(Serialize, JsonSchema)]
pub struct StepStatus {
    #[schemars(pattern(NAME_PATTERN))]
    pub step: String,
    /// The most serious of its checks' states.
    pub state: State,
    /// Its prerequisites that are not verified: it is eligible when there
    /// are none and it is not verified itself.
    pub blocked_by: Vec<String>,
    pub eligible: bool,
    pub checks: Vec<CheckStatus>,
}

/// A check's state, from its latest attempt.
#[derive(Serialize, JsonSchema)]
pub struct CheckStatus {
    #[schemars(pattern(NAME_PATTERN))]
    pub check: String,
    pub state: State,
    /// The latest attempt, if any.
    #[serde(skip_serializing_if = "Option::is_none")]
    #[schemars(pattern(UUID_PATTERN))]
    pub attempt_id: Option<String>,
    /// When its latest attempt started.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub started_at: Option<String>,
    /// Why its latest attempt was inconclusive.
    pub reasons: Vec<Reason>,
    /// What changed since its latest attempt started, when it is stale.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub stale: Option<Staleness>,
}

/// A step's or a check's state, most serious first.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Serialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum State {
    /// Its latest complete report, for the current inputs, fails.
    Failed,
    /// It started and has not finished, and its processes hold the lock.
    Running,
    /// It started and never finished, and nothing holds the lock.
    Interrupted,
    /// Its latest attempt, for the current inputs, was inconclusive.
    Inconclusive,
    /// An input changed since its latest attempt started.
    Stale,
    /// It has never run, or the registry lacks it.
    Missing,
    /// Its latest complete report passes for the current inputs.
    Verified,
}

/// What made evidence stale: the key's ingredients and the files that changed.
#[derive(Serialize, JsonSchema)]
pub struct Staleness {
    /// The names of the ingredients whose digests changed, such as `workspace`.
    pub ingredients: Vec<String>,
    /// The files that changed since the attempt's manifest; absent when the
    /// manifest is missing or no longer matches its recorded digest.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub files: Option<Vec<Edit>>,
}

/// A file that changed.
#[derive(Clone, Serialize, JsonSchema)]
pub struct Edit {
    pub path: String,
    pub change: Change,
}

#[derive(Clone, Copy, Debug, PartialEq, Serialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum Change {
    Added,
    Modified,
    Deleted,
}

/// The reply to `handoff`: Markdown of at most 6 KiB for the next session,
/// rendered from the ledger and the checkout alone. It writes nothing.
#[derive(Serialize, JsonSchema)]
pub struct Handoff {
    /// The message marker.
    #[schemars(extend("const" = Handoff::MARKER))]
    message: &'static str,
    /// The handoff, at most 6,144 bytes of UTF-8.
    #[schemars(length(max = 6144))]
    pub markdown: String,
}

impl Handoff {
    pub const MARKER: &str = "handoff/v1";
    /// The most bytes a handoff may take.
    pub const LIMIT: usize = 6 * 1024;

    pub fn new(markdown: String) -> Self {
        Self {
            message: Self::MARKER,
            markdown,
        }
    }
}

/// A check's start: its attempt, and the verification key of its inputs.
#[derive(Clone, Serialize, Deserialize, JsonSchema)]
pub struct CheckStarted {
    /// The attempt's ID, a random UUID: its directory's name.
    #[schemars(pattern(UUID_PATTERN))]
    pub attempt_id: String,
    #[schemars(pattern(NAME_PATTERN))]
    pub step: String,
    #[schemars(pattern(NAME_PATTERN))]
    pub check: String,
    /// The key before the check ran.
    pub key: VerificationKey,
}

/// A check's finish.
#[derive(Clone, Serialize, Deserialize, JsonSchema)]
pub struct CheckFinished {
    #[schemars(pattern(UUID_PATTERN))]
    pub attempt_id: String,
    pub verdict: Verdict,
    /// Why the verdict is inconclusive; empty for a pass or a failure.
    pub reasons: Vec<Reason>,
    /// The check's exit status; absent when it was killed or never started.
    pub exit_status: Option<i32>,
    /// Each test case the report holds, as it reads.
    pub cases: Vec<Case>,
    /// The digest of the JUnit report; absent when there is none.
    #[schemars(pattern(DIGEST_PATTERN))]
    pub report_digest: Option<String>,
    /// The digest of the check's log: its standard output and error.
    #[schemars(pattern(DIGEST_PATTERN))]
    pub log_digest: String,
    /// The key recomputed after the check ran. If it differs from the key
    /// at the start, the result is discarded as inconclusive.
    pub key: VerificationKey,
}

/// The verification key: a digest over every input a check depends on.
#[derive(Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct VerificationKey {
    /// The SHA-256 digest of `ingredients`.
    #[schemars(pattern(DIGEST_PATTERN))]
    pub digest: String,
    pub ingredients: Ingredients,
}

/// Each input of a check, by its own digest, so a stale result can name
/// what changed.
#[derive(Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct Ingredients {
    /// The accepted plan's digest.
    #[schemars(pattern(DIGEST_PATTERN))]
    pub plan: String,
    /// The step's ID.
    #[schemars(pattern(DIGEST_PATTERN))]
    pub step: String,
    /// The check's name and its registry entry, version included.
    #[schemars(pattern(DIGEST_PATTERN))]
    pub command: String,
    /// The verifier's version, `git --version` and the configured toolchain
    /// commands' exit statuses and output.
    #[schemars(pattern(DIGEST_PATTERN))]
    pub toolchain: String,
    /// The lockfile's path and bytes.
    #[schemars(pattern(DIGEST_PATTERN))]
    pub lockfile: String,
    /// The pinned `parcel-desk` tag and commit, and the files of the clone
    /// the checks run from.
    #[schemars(pattern(DIGEST_PATTERN))]
    pub parcel_desk: String,
    /// The verifier's configuration, less its command registry.
    #[schemars(pattern(DIGEST_PATTERN))]
    pub configuration: String,
    /// The declared environment variables' names and values.
    #[schemars(pattern(DIGEST_PATTERN))]
    pub environment: String,
    /// The workspace digest of the checkout's eligible files.
    #[schemars(pattern(DIGEST_PATTERN))]
    pub workspace: String,
}

/// A check's verdict. Only a complete passing report for unchanged inputs
/// is a pass.
#[derive(Clone, Copy, Debug, PartialEq, Serialize, Deserialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum Verdict {
    Pass,
    Fail,
    Inconclusive,
}

/// Why a check is inconclusive.
#[derive(Clone, Copy, Debug, PartialEq, Serialize, Deserialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum Reason {
    /// It ran past its timeout, and its process group was killed.
    TimedOut,
    /// It wrote no report.
    NoReport,
    /// Its report is not the JUnit XML expected.
    UnreadableReport,
    /// Its report names other cases than the check requires.
    OtherCases,
    /// It executed none of its cases.
    NoCasesExecuted,
    /// It skipped some of its cases.
    CasesSkipped,
    /// Its exit status disagrees with its report.
    ExitStatusDisagrees,
    /// An input changed while it ran: the keys before and after differ.
    InputsChanged,
}

/// One test case of a report.
#[derive(Clone, Serialize, Deserialize, JsonSchema)]
pub struct Case {
    /// `<classname>::<name>`.
    pub id: String,
    pub outcome: Outcome,
}

/// A test case's outcome.
#[derive(Clone, Copy, Debug, PartialEq, Serialize, Deserialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum Outcome {
    Passed,
    Failed,
    Error,
    Skipped,
}

/// The reply to `run-check`: the attempt its request started, and how it
/// stands.
#[derive(Serialize, JsonSchema)]
pub struct CheckAttempt {
    /// The message marker.
    #[schemars(extend("const" = CheckAttempt::MARKER))]
    message: &'static str,
    pub state: AttemptState,
    pub started: CheckStarted,
    /// Present once the check finished.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub finished: Option<CheckFinished>,
}

impl CheckAttempt {
    pub const MARKER: &str = "check_attempt/v1";

    pub fn new(
        state: AttemptState,
        started: CheckStarted,
        finished: Option<CheckFinished>,
    ) -> Self {
        Self {
            message: Self::MARKER,
            state,
            started,
            finished,
        }
    }
}

/// How an attempt stands. A start without a finish is never a pass or a
/// failure: it is running while the per-checkout lock is held, and was
/// interrupted otherwise.
#[derive(Clone, Copy, Debug, PartialEq, Serialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum AttemptState {
    Running,
    Interrupted,
    Finished,
}

/// What kind of problem a refusal names.
#[derive(Debug, PartialEq, Serialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum ProblemKind {
    /// The input could not be read, was not JSON, or did not match its format.
    Unreadable,
    /// A plan with no steps.
    NoSteps,
    /// A step ID or check name that does not match the name pattern.
    InvalidName,
    /// Two steps with one ID.
    DuplicateStep,
    /// A step that names no check, so it could never be verified.
    NoChecks,
    /// A prerequisite that is no step of the plan.
    UnknownPrerequisite,
    /// Steps that are, directly or not, their own prerequisites.
    Cycle,
    /// A path that is not the top of a Git checkout.
    NotACheckout,
    /// A base that names no commit in the checkout.
    UnknownBase,
    /// An object the base commit reaches that is missing from the checkout's
    /// object store, or whose content does not match its ID.
    CorruptObject,
    /// A file the inventory cannot count: a nested repository, a submodule, a
    /// path that is not UTF-8, or a link that is absolute or leaves the
    /// checkout.
    UnsupportedFile,
    /// A Git command failed or timed out.
    GitFailed,
    /// A request ID already recorded for a different request.
    RequestConflict,
    /// The ledger's lock is held: a check, or another write command, is running.
    LedgerLocked,
    /// No ledger exists where one was looked for, or none can be found.
    NoLedger,
    /// The ledger could not be opened, read or written.
    LedgerFailed,
    /// The ledger holds no accepted plan.
    NoPlan,
    /// A step that is not in the accepted plan.
    UnknownStep,
    /// A check that the step does not name, or that the registry lacks.
    UnknownCheck,
    /// A goal, note, question or path longer than its limit.
    TooLong,
}

#[cfg(test)]
mod tests {
    use std::collections::BTreeSet;
    use std::env;
    use std::fs;
    use std::path::Path;

    use schemars::schema_for;

    use super::{
        CheckAttempt, Handoff, Inventory, LedgerEvents, Plan, PlanAccepted, ProgressSaved, Refusal,
        Status, VerifierConfig, VerifierVersion,
    };

    /// Regenerates each schema and fails if the committed file differs, or if
    /// a committed file belongs to no message. With `LATTICEVINE_WRITE_SCHEMAS`
    /// set (`make schemas`), it writes the regenerated schemas first.
    #[test]
    fn committed_schemas_match_the_message_types() {
        let dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("schemas");
        let write = env::var_os("LATTICEVINE_WRITE_SCHEMAS").is_some();
        let mut expected = BTreeSet::new();
        // Every message, each with its marker.
        let messages = [
            (VerifierVersion::MARKER, schema_for!(VerifierVersion)),
            (Plan::MARKER, schema_for!(Plan)),
            (PlanAccepted::MARKER, schema_for!(PlanAccepted)),
            (Refusal::MARKER, schema_for!(Refusal)),
            (VerifierConfig::MARKER, schema_for!(VerifierConfig)),
            (Inventory::MARKER, schema_for!(Inventory)),
            (LedgerEvents::MARKER, schema_for!(LedgerEvents)),
            (CheckAttempt::MARKER, schema_for!(CheckAttempt)),
            (ProgressSaved::MARKER, schema_for!(ProgressSaved)),
            (Status::MARKER, schema_for!(Status)),
            (Handoff::MARKER, schema_for!(Handoff)),
        ];
        for (marker, schema) in messages {
            // "verifier_version/v1" is kept as "verifier_version.v1.json".
            let name = format!("{}.json", marker.replace('/', "."));
            let text = serde_json::to_string_pretty(&schema).unwrap() + "\n";
            if write {
                fs::create_dir_all(&dir).unwrap();
                fs::write(dir.join(&name), &text).unwrap();
            }
            let committed = fs::read_to_string(dir.join(&name)).unwrap_or_default();
            assert!(committed == text, "{name} is stale: run `make schemas`");
            expected.insert(name);
        }
        let found: BTreeSet<String> = fs::read_dir(&dir)
            .unwrap()
            .map(|entry| entry.unwrap().file_name().into_string().unwrap())
            .collect();
        assert_eq!(found, expected, "remove each schema no message generates");
    }
}
