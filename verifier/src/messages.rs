//! The verifier's JSON messages. Each carries a `message` marker of the form
//! `<message>/v<major>`, and its JSON Schema in `verifier/schemas` is generated
//! from its type here: run `make schemas`, never edit a schema by hand.

use schemars::JsonSchema;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

/// A step ID or a check's name: lowercase letters and digits, in words joined
/// by single hyphens.
pub const NAME_PATTERN: &str = "^[a-z0-9]+(-[a-z0-9]+)*$";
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

/// The reply to a request the verifier refused. Nothing was recorded.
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
}

impl VerifierConfig {
    pub const MARKER: &str = "verifier_config/v1";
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
        let bytes = serde_json::to_vec(&files).expect("a manifest always serializes");
        Self {
            message: Self::MARKER,
            base,
            workspace_digest: digest(&bytes),
            patch_digest,
            files,
        }
    }
}

/// One eligible file.
#[derive(Serialize, JsonSchema)]
pub struct FileEntry {
    /// The path from the checkout's root, with `/` between its parts.
    pub path: String,
    pub mode: FileMode,
    /// The SHA-256 digest of the file's bytes, or of a link's target; absent
    /// for a deleted file.
    #[serde(skip_serializing_if = "Option::is_none")]
    #[schemars(pattern(DIGEST_PATTERN))]
    pub digest: Option<String>,
}

/// A file's kind, as Git records it.
#[derive(Serialize, JsonSchema)]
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
        #[schemars(pattern(DIGEST_PATTERN))]
        plan_digest: String,
        /// Every step ID once, each after its prerequisites.
        order: Vec<String>,
        /// The plan's steps in canonical form, sorted by ID: their
        /// prerequisites are the plan's dependency edges.
        steps: Vec<Step>,
    },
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
    /// A file the inventory cannot count: a nested repository, a submodule or
    /// a path that is not UTF-8.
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
}

#[cfg(test)]
mod tests {
    use std::collections::BTreeSet;
    use std::env;
    use std::fs;
    use std::path::Path;

    use schemars::schema_for;

    use super::{
        Inventory, LedgerEvents, Plan, PlanAccepted, Refusal, VerifierConfig, VerifierVersion,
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
