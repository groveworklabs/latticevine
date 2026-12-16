//! The evidence ledger: an append-only table of events in SQLite, one ledger
//! per checkout, in a directory outside it.
//!
//! Write commands open it with `Ledger::open`, which holds the per-checkout
//! lock beside it while the ledger is open, and every write goes through
//! `Ledger::commit`. Read-only commands open it with `Ledger::read`, which
//! takes no lock and cannot write.

use std::env;
use std::fs::{self, File, OpenOptions, TryLockError};
use std::io::{self, ErrorKind};
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt};
use std::path::{Path, PathBuf};

use rusqlite::{Connection, OpenFlags, OptionalExtension, Transaction, TransactionBehavior};

use crate::crash;
use crate::messages::{Event, Problem, ProblemKind, Record};

/// Each numbered migration, in order. `PRAGMA user_version` counts those
/// applied. Never edit a merged migration: add the next one.
const MIGRATIONS: [&str; 1] = [include_str!("../migrations/0001_events.sql")];

const DATABASE: &str = "ledger.sqlite3";
const LOCK: &str = "lock";
/// The directory under which each checkout's ledger is found.
const ROOT: &str = "LATTICEVINE_LEDGER_DIR";

impl From<rusqlite::Error> for Problem {
    fn from(error: rusqlite::Error) -> Self {
        failed(format!("the ledger: {error}"))
    }
}

fn failed(detail: String) -> Problem {
    Problem::new(ProblemKind::LedgerFailed, &[], detail)
}

/// The ledger directory a command uses: `explicit`, as `--ledger` names it,
/// made absolute with every existing part resolved; or else the checkout's
/// ledger under `$LATTICEVINE_LEDGER_DIR`. Either way, never inside
/// `checkout`, when a command names one.
pub fn directory(explicit: Option<&Path>, checkout: Option<&Path>) -> Result<PathBuf, Problem> {
    let checkout = checkout.map(top).transpose()?;
    match (explicit, checkout) {
        (Some(ledger), checkout) => {
            let real = real(ledger)
                .map_err(|error| no_ledger(format!("--ledger {}: {error}", ledger.display())))?;
            if let Some(checkout) = checkout {
                outside("--ledger", &real, &checkout)?;
            }
            Ok(real)
        }
        (None, Some(checkout)) => found(&checkout),
        (None, None) => Err(no_ledger(
            "name the ledger with --ledger, or a checkout".into(),
        )),
    }
}

/// The ledger directory for a checkout's real top: `$LATTICEVINE_LEDGER_DIR/
/// <the SHA-256 of that path>`, resolved. The root must exist, and the
/// directory must lie outside the checkout.
fn found(checkout: &Path) -> Result<PathBuf, Problem> {
    let root = env::var_os(ROOT)
        .filter(|root| !root.is_empty())
        .ok_or_else(|| no_ledger(format!("set {ROOT}, or name the ledger with --ledger")))?;
    let root = Path::new(&root)
        .canonicalize()
        .map_err(|error| no_ledger(format!("{ROOT}={}: {error}", root.display())))?;
    let name = crate::messages::digest(checkout.as_os_str().as_bytes());
    // Resolved as an explicit --ledger is: a link there could lead back inside.
    let joined = root.join(name.trim_start_matches("sha256:"));
    let directory = real(&joined)
        .map_err(|error| no_ledger(format!("{ROOT}: {}: {error}", joined.display())))?;
    outside(ROOT, &directory, checkout)?;
    Ok(directory)
}

/// The real path of a checkout's top, which must hold a `.git` directory.
fn top(checkout: &Path) -> Result<PathBuf, Problem> {
    checkout
        .canonicalize()
        .ok()
        .filter(|real| real.join(".git").is_dir())
        .ok_or_else(|| {
            let detail = format!("{} is not the top of a Git checkout", checkout.display());
            Problem::new(ProblemKind::NotACheckout, &[], detail)
        })
}

/// The one check that keeps a ledger out of the checkout it records: both
/// paths are real, so no link or relative part hides where they are.
fn outside(name: &str, directory: &Path, checkout: &Path) -> Result<(), Problem> {
    if directory.starts_with(checkout) {
        let detail = format!("{name}={} is inside the checkout", directory.display());
        return Err(no_ledger(detail));
    }
    Ok(())
}

/// `path` made absolute, with its longest existing part resolved and the
/// rest appended: a ledger directory may not exist yet. A `..` in the part
/// that does not exist is refused, since nothing can resolve it.
pub(crate) fn real(path: &Path) -> io::Result<PathBuf> {
    let absolute = std::path::absolute(path)?;
    let mut existing = absolute.as_path();
    let mut rest = Vec::new();
    loop {
        match existing.canonicalize() {
            Ok(mut real) => {
                real.extend(rest.iter().rev());
                return Ok(real);
            }
            Err(error) if error.kind() == ErrorKind::NotFound => {
                match (existing.parent(), existing.file_name()) {
                    (Some(parent), Some(name)) => {
                        rest.push(name);
                        existing = parent;
                    }
                    _ => {
                        return Err(io::Error::other(
                            "a `..` names a directory that does not exist",
                        ));
                    }
                }
            }
            Err(error) => return Err(error),
        }
    }
}

fn no_ledger(detail: String) -> Problem {
    Problem::new(ProblemKind::NoLedger, &[], detail)
}

/// Whether a check or a write command holds the lock in `directory`. It only
/// tries a shared lock on the lock file, opened read-only, and lets it go.
pub fn lock_held(directory: &Path) -> Result<bool, Problem> {
    let lock = match File::open(directory.join(LOCK)) {
        Ok(lock) => lock,
        Err(error) if error.kind() == ErrorKind::NotFound => return Ok(false),
        Err(error) => return Err(failed(format!("cannot open the lock: {error}"))),
    };
    match lock.try_lock_shared() {
        Ok(()) => Ok(false),
        Err(TryLockError::WouldBlock) => Ok(true),
        Err(TryLockError::Error(error)) => Err(failed(format!("cannot test the lock: {error}"))),
    }
}

pub struct Ledger {
    /// The ledger's directory: the database, the lock and the attempts.
    pub directory: PathBuf,
    connection: Connection,
    /// The per-checkout lock, held while a write command has the ledger open.
    lock: Option<File>,
}

impl Ledger {
    /// Opens the ledger in `directory` for writing, creating both if need be,
    /// and takes the per-checkout lock: refused while another holds it.
    pub fn open(directory: &Path) -> Result<Self, Problem> {
        let cannot = |what: &str, error: std::io::Error| {
            failed(format!("cannot {what} {}: {error}", directory.display()))
        };
        match fs::DirBuilder::new().mode(0o700).create(directory) {
            Err(error) if error.kind() != ErrorKind::AlreadyExists => {
                return Err(cannot("create", error));
            }
            _ => {}
        }
        // Readable as well, because a check gets it as its standard input.
        let lock = OpenOptions::new()
            .read(true)
            .write(true)
            .create(true)
            .truncate(false)
            .mode(0o600)
            .open(directory.join(LOCK))
            .map_err(|error| cannot("open the lock in", error))?;
        match lock.try_lock() {
            Ok(()) => {}
            Err(TryLockError::WouldBlock) => {
                let detail = format!(
                    "the lock in {} is held: a check or another write command is running",
                    directory.display()
                );
                return Err(Problem::new(ProblemKind::LedgerLocked, &[], detail));
            }
            Err(TryLockError::Error(error)) => return Err(cannot("lock", error)),
        }

        let connection = Connection::open(directory.join(DATABASE))?;
        let mode: String =
            connection.pragma_update_and_check(None, "journal_mode", "WAL", |row| row.get(0))?;
        if mode != "wal" {
            return Err(failed(format!("the ledger is in {mode} mode, not WAL")));
        }
        // A committed event survives an operating-system crash or power loss.
        connection.pragma_update(None, "synchronous", "FULL")?;
        #[cfg(target_os = "macos")]
        connection.pragma_update(None, "fullfsync", true)?;
        // So that the delete trigger also refuses `INSERT OR REPLACE`.
        connection.pragma_update(None, "recursive_triggers", true)?;

        let mut ledger = Self {
            directory: directory.to_owned(),
            connection,
            lock: Some(lock),
        };
        let applied = ledger.schema_version()?;
        for (number, migration) in MIGRATIONS.iter().enumerate().skip(applied) {
            ledger.commit("migration", |transaction| {
                transaction.execute_batch(migration)?;
                transaction.pragma_update(None, "user_version", number as i64 + 1)
            })?;
        }
        Ok(ledger)
    }

    /// Opens the ledger in `directory` read-only, taking no lock: it can
    /// write no event.
    pub fn read(directory: &Path) -> Result<Self, Problem> {
        let path = directory.join(DATABASE);
        if !path.is_file() {
            let detail = format!("no ledger at {}", path.display());
            return Err(Problem::new(ProblemKind::NoLedger, &[], detail));
        }
        let connection = Connection::open_with_flags(
            path,
            OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_NO_MUTEX,
        )?;
        let ledger = Self {
            directory: directory.to_owned(),
            connection,
            lock: None,
        };
        let applied = ledger.schema_version()?;
        // shortcut: refuses a ledger with fewer migrations; when migration 2
        // lands, read older ledgers too, as CONTRIBUTING's compatibility rule asks.
        if applied != MIGRATIONS.len() {
            let detail = format!(
                "the ledger has {applied} migrations applied, and this verifier reads {}",
                MIGRATIONS.len()
            );
            return Err(failed(detail));
        }
        Ok(ledger)
    }

    fn schema_version(&self) -> Result<usize, Problem> {
        let applied: i64 = self
            .connection
            .pragma_query_value(None, "user_version", |row| row.get(0))?;
        usize::try_from(applied)
            .ok()
            .filter(|&applied| applied <= MIGRATIONS.len())
            .ok_or_else(|| {
                failed(format!(
                    "the ledger was written by a newer verifier: {applied} migrations"
                ))
            })
    }

    /// The one way anything is written to the ledger: runs `write` in one
    /// immediate transaction and commits it. `name` names the commit for the
    /// restart harness's crash points.
    pub fn commit<T>(
        &mut self,
        name: &str,
        write: impl FnOnce(&Transaction) -> rusqlite::Result<T>,
    ) -> Result<T, Problem> {
        crash::point("before", name);
        let transaction = self
            .connection
            .transaction_with_behavior(TransactionBehavior::Immediate)?;
        let value = write(&transaction)?;
        transaction.commit()?;
        crash::point("after", name);
        Ok(value)
    }

    /// What a request recorded, oldest first: nothing for a new request. A
    /// different request under a recorded request ID is refused.
    pub fn recorded(&self, request_id: &str, request_digest: &str) -> Result<Vec<Record>, Problem> {
        let mut statement = self.connection.prepare(
            "SELECT request_digest, body FROM events WHERE request_id = ?1 ORDER BY sequence",
        )?;
        let rows = statement.query_map([request_id], |row| {
            Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?))
        })?;
        rows.map(|row| {
            let (recorded_digest, body) = row?;
            if recorded_digest != request_digest {
                let detail = format!(
                    "request {request_id} was recorded for a different request \
                     ({recorded_digest}, not {request_digest})"
                );
                return Err(Problem::new(ProblemKind::RequestConflict, &[], detail));
            }
            serde_json::from_str(&body)
                .map_err(|error| failed(format!("event for request {request_id}: {error}")))
        })
        .collect()
    }

    /// Appends one event for a request, in a commit named `name`.
    pub fn append(
        &mut self,
        name: &str,
        request_id: &str,
        request_digest: &str,
        record: &Record,
    ) -> Result<(), Problem> {
        let body = serde_json::to_value(record).expect("a record always serializes");
        let kind = body["kind"]
            .as_str()
            .expect("a record has a kind")
            .to_owned();
        self.commit(name, |transaction| {
            transaction.execute(
                "INSERT INTO events (request_id, request_digest, kind, body)
                 VALUES (?1, ?2, ?3, ?4)",
                (request_id, request_digest, kind, body.to_string()),
            )
        })?;
        Ok(())
    }

    /// Records `record` for a write request, and returns it. A request
    /// already recorded returns what it recorded first and writes nothing.
    pub fn record(
        &mut self,
        request_id: &str,
        request_digest: &str,
        record: Record,
    ) -> Result<Record, Problem> {
        if let Some(recorded) = self
            .recorded(request_id, request_digest)?
            .into_iter()
            .next()
        {
            return Ok(recorded);
        }
        let body = serde_json::to_value(&record).expect("a record always serializes");
        let kind = body["kind"].as_str().expect("a record has a kind");
        self.append(kind, request_id, request_digest, &record)?;
        Ok(record)
    }

    /// The latest accepted plan, if any.
    pub fn plan(&self) -> Result<Option<Record>, Problem> {
        let body: Option<String> = self
            .connection
            .query_row(
                "SELECT body FROM events WHERE kind = 'plan_accepted'
                 ORDER BY sequence DESC LIMIT 1",
                [],
                |row| row.get(0),
            )
            .optional()?;
        body.map(|body| {
            serde_json::from_str(&body).map_err(|error| failed(format!("the plan: {error}")))
        })
        .transpose()
    }

    /// Another handle on the per-checkout lock, for a check's processes to
    /// hold: the lock lasts until every handle is closed.
    pub fn lock(&self) -> std::io::Result<File> {
        self.lock
            .as_ref()
            .expect("only a write command runs a check")
            .try_clone()
    }

    /// Every event, oldest first.
    pub fn events(&self) -> Result<Vec<Event>, Problem> {
        let mut statement = self.connection.prepare(
            "SELECT sequence, recorded_at, request_id, body FROM events ORDER BY sequence",
        )?;
        let rows = statement.query_map([], |row| {
            Ok((
                row.get(0)?,
                row.get(1)?,
                row.get(2)?,
                row.get::<_, String>(3)?,
            ))
        })?;
        rows.map(|row| {
            let (sequence, recorded_at, request_id, body) = row?;
            let record = serde_json::from_str(&body)
                .map_err(|error| failed(format!("event {sequence}: {error}")))?;
            Ok(Event {
                sequence,
                recorded_at,
                request_id,
                record,
            })
        })
        .collect()
    }
}

#[cfg(test)]
mod tests {
    use std::env;
    use std::fs;
    use std::path::PathBuf;
    use std::process;

    use super::{Ledger, MIGRATIONS};
    use crate::messages::{ProblemKind, Record};

    /// A fresh directory for one test's ledger, removed when dropped.
    struct Scratch(PathBuf);

    impl Scratch {
        fn new(name: &str) -> Self {
            let path = env::temp_dir().join(format!("latticevine-ledger-{}-{name}", process::id()));
            let _ = fs::remove_dir_all(&path);
            Self(path)
        }
    }

    impl Drop for Scratch {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    fn plan_accepted(thread_id: &str) -> Record {
        Record::PlanAccepted {
            thread_id: thread_id.into(),
            goal: None,
            plan_digest: format!("sha256:{}", "0".repeat(64)),
            order: vec!["a".into()],
            steps: vec![],
        }
    }

    #[test]
    fn a_ledger_is_durable_in_wal_mode() {
        let scratch = Scratch::new("durable");
        let ledger = Ledger::open(&scratch.0).unwrap();
        let pragma = |name: &str| -> String {
            ledger
                .connection
                .pragma_query_value(None, name, |row| row.get::<_, rusqlite::types::Value>(0))
                .map(|value| format!("{value:?}"))
                .unwrap()
        };
        assert_eq!(pragma("journal_mode"), r#"Text("wal")"#);
        assert_eq!(pragma("synchronous"), "Integer(2)"); // FULL
        let fullfsync = if cfg!(target_os = "macos") { 1 } else { 0 };
        assert_eq!(pragma("fullfsync"), format!("Integer({fullfsync})"));
        assert_eq!(
            pragma("user_version"),
            format!("Integer({})", MIGRATIONS.len())
        );
    }

    #[test]
    fn events_are_never_updated_or_deleted() {
        let scratch = Scratch::new("append-only");
        let mut ledger = Ledger::open(&scratch.0).unwrap();
        let id = "00000000-0000-4000-8000-000000000001";
        ledger.record(id, "sha256:x", plan_accepted(id)).unwrap();

        for statement in [
            "UPDATE events SET kind = 'other'",
            "DELETE FROM events",
            "INSERT OR REPLACE INTO events (request_id, request_digest, kind, body)
             SELECT request_id, request_digest, kind, body FROM events",
        ] {
            let error = ledger
                .commit("test", |transaction| transaction.execute(statement, []))
                .unwrap_err();
            assert_eq!(error.kind, ProblemKind::LedgerFailed);
            assert!(
                error.detail.contains("append-only"),
                "{statement}: {error:?}"
            );
        }
        assert_eq!(ledger.events().unwrap().len(), 1);
    }

    #[test]
    fn reopening_applies_no_migration_twice() {
        let scratch = Scratch::new("reopen");
        drop(Ledger::open(&scratch.0).unwrap());
        let ledger = Ledger::open(&scratch.0).unwrap();
        assert_eq!(ledger.schema_version().unwrap(), MIGRATIONS.len());
    }

    #[test]
    fn a_second_writer_is_refused_while_the_lock_is_held() {
        let scratch = Scratch::new("lock");
        let first = Ledger::open(&scratch.0).unwrap();
        let refused = Ledger::open(&scratch.0).err().unwrap();
        assert_eq!(refused.kind, ProblemKind::LedgerLocked);
        // Reading takes no lock.
        assert!(Ledger::read(&scratch.0).is_ok());
        drop(first);
        assert!(Ledger::open(&scratch.0).is_ok());
    }

    #[test]
    fn a_read_only_ledger_cannot_write() {
        let scratch = Scratch::new("read-only");
        drop(Ledger::open(&scratch.0).unwrap());
        let mut reader = Ledger::read(&scratch.0).unwrap();
        let id = "00000000-0000-4000-8000-000000000002";
        let refused = reader
            .record(id, "sha256:x", plan_accepted(id))
            .err()
            .unwrap();
        assert_eq!(refused.kind, ProblemKind::LedgerFailed);
        assert!(reader.events().unwrap().is_empty());
    }
}
