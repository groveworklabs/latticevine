//! Running a named check from the registry. Each attempt runs in a new
//! directory beside the ledger, on an export there of exactly the eligible
//! files its key covers, with only its declared environment, while its
//! processes hold the per-checkout lock. Its start is committed before it runs;
//! its finish judges the JUnit report and the verification key recomputed
//! after the run.

use std::collections::{BTreeMap, BTreeSet};
use std::env;
use std::ffi::OsString;
use std::fs::{self, File};
use std::io::{self, ErrorKind, Read, Write};
use std::os::unix::fs::DirBuilderExt;
use std::os::unix::process::CommandExt;
use std::path::Path;
use std::process::{Child, Command, ExitStatus, Stdio};
use std::thread;
use std::time::{Duration, Instant};

use serde::Deserialize;
use serde::de::IgnoredAny;
use serde_json::{Value, json};

use crate::git::Git;
use crate::inventory;
use crate::ledger::Ledger;
use crate::messages::{
    AttemptState, Case, CheckAttempt, CheckCommand, CheckFinished, CheckStarted, FileEntry,
    Ingredients, Outcome, Problem, ProblemKind, Reason, Record, Verdict, VerificationKey,
    VerifierConfig, digest, workspace_digest,
};

const REPORT: &str = "report.xml";
const LOG: &str = "log";
pub const MANIFEST: &str = "manifest.json";
/// The attempt's export of the eligible files, which `{checkout}` names.
const EXPORT: &str = "checkout";
const PROBE_TIMEOUT: Duration = Duration::from_secs(60);

/// Runs `check` for `step` under a request, or answers the attempt a repeat
/// of the request started: finished, interrupted, or running while a check's
/// processes hold the lock.
pub fn run_check(
    request_id: &str,
    config: &VerifierConfig,
    step: &str,
    check: &str,
    directory: &Path,
    checkout: &Path,
) -> Result<CheckAttempt, Vec<Problem>> {
    let request = json!({"command": "run-check", "step": step, "check": check});
    let request_digest = digest(request.to_string().as_bytes());
    let mut ledger = match Ledger::open(directory) {
        Ok(ledger) => ledger,
        Err(locked) if locked.kind == ProblemKind::LedgerLocked => {
            // Never a second check while the lock is held; a repeat of the
            // running check's own request reads as running.
            let running = Ledger::read(directory)
                .and_then(|reader| reader.recorded(request_id, &request_digest))
                .ok()
                .and_then(|records| attempt(records, AttemptState::Running));
            return running.ok_or_else(|| vec![locked]);
        }
        Err(problem) => return Err(vec![problem]),
    };
    let recorded = ledger.recorded(request_id, &request_digest)?;
    if let Some(attempt) = attempt(recorded, AttemptState::Interrupted) {
        return Ok(attempt);
    }

    let unknown = |kind: ProblemKind, detail: String| vec![Problem::new(kind, &[step], detail)];
    let Some(Record::PlanAccepted {
        plan_digest, steps, ..
    }) = ledger.plan()?
    else {
        let detail = "the ledger holds no accepted plan".to_owned();
        return Err(vec![Problem::new(ProblemKind::NoPlan, &[], detail)]);
    };
    let Some(planned) = steps.iter().find(|planned| planned.id == step) else {
        return Err(unknown(
            ProblemKind::UnknownStep,
            format!("the plan has no step {step:?}"),
        ));
    };
    if !planned.checks.iter().any(|named| named == check) {
        let detail = format!("step {step:?} names no check {check:?}");
        return Err(unknown(ProblemKind::UnknownCheck, detail));
    }
    let Some(command) = config.commands.get(check) else {
        let detail = format!("the registry has no check {check:?}");
        return Err(unknown(ProblemKind::UnknownCheck, detail));
    };

    let git = Git::open(checkout)?;
    let inputs = Inputs::new(&git, config, &plan_digest);

    let failed = |what: &str, error: io::Error| {
        let detail = format!("cannot {what} in {}: {error}", directory.display());
        vec![Problem::new(ProblemKind::LedgerFailed, &[], detail)]
    };
    let attempt_id = random_uuid().map_err(|error| failed("mint an attempt ID", error))?;
    let attempts = ledger.directory.join("attempts");
    let attempt = attempts.join(&attempt_id);
    let export = attempt.join(EXPORT);
    fs::DirBuilder::new()
        .mode(0o700)
        .recursive(true)
        .create(&attempts)
        .and_then(|()| fs::DirBuilder::new().mode(0o700).create(&attempt))
        .and_then(|()| fs::DirBuilder::new().mode(0o700).create(&export))
        .map_err(|error| failed("create the attempt directory", error))?;
    // Measuring the files exports them: the check sees what its key covers.
    let measured = match inputs.measure(Some(&export)) {
        Ok(measured) => measured,
        Err(mut problems) => {
            // No event names the attempt yet, so nothing of it is kept.
            if let Err(error) = fs::remove_dir_all(&attempt) {
                problems.extend(failed("remove the unstarted attempt", error));
            }
            return Err(problems);
        }
    };
    let before = inputs.key(&measured, step, check, command);
    fs::write(attempt.join(MANIFEST), json!(measured.files).to_string())
        .map_err(|error| failed("create the attempt directory", error))?;
    let log = File::create(attempt.join(LOG)).map_err(|error| failed("create the log", error))?;
    let lock = ledger
        .lock()
        .map_err(|error| failed("share the lock", error))?;

    let started = CheckStarted {
        attempt_id,
        step: step.to_owned(),
        check: check.to_owned(),
        key: before,
    };
    ledger.append(
        &format!("check_started:{step}"),
        request_id,
        &request_digest,
        &Record::CheckStarted(started.clone()),
    )?;

    // From here a failure leaves a start without a finish: the attempt then
    // reads as interrupted, never as a pass or a failure.
    let run = execute(&inputs, command, &attempt, log, lock)
        .map_err(|error| failed("run the check", error))?;
    let after = inputs.key(&inputs.measure(None)?, step, check, command);
    let finished = judge(command, &run, &attempt, &started, after)
        .map_err(|error| failed("read the attempt", error))?;
    ledger.append(
        &format!("check_finished:{step}"),
        request_id,
        &request_digest,
        &Record::CheckFinished(finished.clone()),
    )?;
    Ok(CheckAttempt::new(
        AttemptState::Finished,
        started,
        Some(finished),
    ))
}

/// The attempt a request recorded, if any: finished, or else `unfinished`.
fn attempt(records: Vec<Record>, unfinished: AttemptState) -> Option<CheckAttempt> {
    let (mut started, mut finished) = (None, None);
    for record in records {
        match record {
            Record::CheckStarted(record) => started = Some(record),
            Record::CheckFinished(record) => finished = Some(record),
            Record::PlanAccepted { .. } | Record::ProgressSaved(_) => {}
        }
    }
    let state = match finished {
        Some(_) => AttemptState::Finished,
        None => unfinished,
    };
    Some(CheckAttempt::new(state, started?, finished))
}

/// What every check's verification key covers besides its step and command:
/// the checkout, the configuration and the accepted plan.
pub struct Inputs<'a> {
    pub git: &'a Git,
    pub config: &'a VerifierConfig,
    environment: BTreeMap<String, Option<OsString>>,
    plan_digest: &'a str,
}

/// The inputs as measured at one moment.
pub struct Measured {
    /// The per-file manifest of the eligible files.
    pub files: Vec<FileEntry>,
    /// Which of them are untracked.
    pub untracked: BTreeSet<String>,
    pub workspace: String,
    toolchain: String,
    lockfile: String,
    parcel_desk: String,
}

impl<'a> Inputs<'a> {
    pub fn new(git: &'a Git, config: &'a VerifierConfig, plan_digest: &'a str) -> Self {
        let environment = config
            .environment
            .iter()
            .map(|name| (name.clone(), env::var_os(name)))
            .collect();
        Self {
            git,
            config,
            environment,
            plan_digest,
        }
    }

    /// Measures what can change between two moments: the eligible files,
    /// the lockfile and the toolchain. With `export`, it also writes the
    /// eligible files there, as `inventory::eligible` does.
    pub fn measure(&self, export: Option<&Path>) -> Result<Measured, Vec<Problem>> {
        let (files, untracked) = inventory::eligible(self.git, &self.config.exclude, export)?;
        let lockfile = self.config.lockfile.as_ref().map(|path| {
            match fs::read(self.git.checkout.join(path)) {
                Ok(bytes) => json!(digest(&bytes)),
                Err(error) if error.kind() == ErrorKind::NotFound => Value::Null,
                Err(error) => json!(format!("unreadable: {error}")),
            }
        });
        Ok(Measured {
            workspace: workspace_digest(&files),
            files,
            untracked,
            toolchain: self.toolchain()?,
            lockfile: of(json!({"path": self.config.lockfile, "digest": lockfile})),
            parcel_desk: self.parcel_desk()?,
        })
    }

    /// The pin, and the digest of the files of the clone it names: the checks
    /// run from there. A clone that cannot be read is refused, naming it, since
    /// no fixed value could show a later change to it.
    fn parcel_desk(&self) -> Result<String, Vec<Problem>> {
        let pin = self.config.parcel_desk.as_ref();
        let files = match pin.and_then(|pin| pin.clone.as_deref()) {
            None => None,
            Some(clone) => {
                let named = |mut problem: Problem| {
                    let detail = &problem.detail;
                    problem.detail = format!("the parcel-desk clone {}: {detail}", clone.display());
                    problem
                };
                let git = Git::open(clone).map_err(|problem| vec![named(problem)])?;
                let (files, _) = inventory::eligible(&git, &[], None)
                    .map_err(|problems| problems.into_iter().map(named).collect::<Vec<_>>())?;
                Some(workspace_digest(&files))
            }
        };
        Ok(of(json!({"pin": pin, "files": files})))
    }

    /// The verification key of a step's check over measured inputs.
    pub fn key(
        &self,
        measured: &Measured,
        step: &str,
        check: &str,
        command: &CheckCommand,
    ) -> VerificationKey {
        let mut configuration = json!(self.config);
        configuration
            .as_object_mut()
            .expect("a configuration is an object")
            .remove("commands");
        let environment: BTreeMap<&String, Option<String>> = self
            .environment
            .iter()
            .map(|(name, value)| (name, value.as_ref().map(|v| v.to_string_lossy().into())))
            .collect();
        let ingredients = Ingredients {
            plan: self.plan_digest.to_owned(),
            step: digest(step.as_bytes()),
            command: of(json!({"name": check, "entry": command})),
            toolchain: measured.toolchain.clone(),
            lockfile: measured.lockfile.clone(),
            parcel_desk: measured.parcel_desk.clone(),
            configuration: of(configuration),
            environment: of(json!(environment)),
            workspace: measured.workspace.clone(),
        };
        VerificationKey {
            digest: of(json!(ingredients)),
            ingredients,
        }
    }

    /// The verifier's version, `git --version`, and each configured
    /// toolchain command's exit status and output.
    fn toolchain(&self) -> Result<String, Problem> {
        let git = self.git.run(&["--version"], None)?;
        let mut fingerprint = vec![
            json!({"verifier": env!("CARGO_PKG_VERSION")}),
            json!({"git": String::from_utf8_lossy(&git)}),
        ];
        for argv in &self.config.toolchain {
            fingerprint.push(match self.probe(argv) {
                Ok((status, output)) => json!({
                    "argv": argv,
                    "status": status.map(|status| status.code()),
                    "output": String::from_utf8_lossy(&output),
                }),
                Err(error) => json!({"argv": argv, "error": error.to_string()}),
            });
        }
        Ok(digest(json!(fingerprint).to_string().as_bytes()))
    }

    /// Runs a toolchain command as a check runs: its exit status, or none if
    /// it timed out, and its standard output.
    fn probe(&self, argv: &[String]) -> io::Result<(Option<ExitStatus>, Vec<u8>)> {
        let (program, args) = argv.split_first().expect("the schema requires a program");
        let mut child = Command::new(program)
            .args(args)
            .env_clear()
            .envs(check_environment(&self.environment))
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .process_group(0)
            .spawn()?;
        let mut stdout = child.stdout.take().expect("stdout is piped");
        let reader = thread::spawn(move || {
            let mut output = Vec::new();
            stdout.read_to_end(&mut output).map(|_| output)
        });
        let status = wait(&mut child, PROBE_TIMEOUT)?;
        let output = reader.join().expect("a pipe reader never panics")?;
        Ok((status, output))
    }
}

/// The digest of a JSON value's text.
fn of(value: Value) -> String {
    digest(value.to_string().as_bytes())
}

/// What a check sees: the declared variables that are set, and settings that
/// stop Python and pytest writing bytecode or a cache into the checkout.
fn check_environment(declared: &BTreeMap<String, Option<OsString>>) -> BTreeMap<String, OsString> {
    let mut environment: BTreeMap<String, OsString> = declared
        .iter()
        .filter_map(|(name, value)| Some((name.clone(), value.clone()?)))
        .collect();
    environment.insert("PYTHONDONTWRITEBYTECODE".into(), "1".into());
    let mut addopts = OsString::from("-p no:cacheprovider");
    if let Some(declared) = environment.get("PYTEST_ADDOPTS") {
        addopts.push(" ");
        addopts.push(declared);
    }
    environment.insert("PYTEST_ADDOPTS".into(), addopts);
    environment
}

struct Run {
    exit_status: Option<i32>,
    timed_out: bool,
}

/// Runs the check in its own process group, from the attempt directory,
/// logging its output there.
fn execute(
    inputs: &Inputs,
    command: &CheckCommand,
    attempt: &Path,
    mut log: File,
    lock: File,
) -> io::Result<Run> {
    let checkout = attempt.join(EXPORT);
    let checkout = checkout.to_string_lossy();
    let report = attempt.join(REPORT);
    let report = report.to_string_lossy();
    let argv: Vec<String> = command
        .argv
        .iter()
        .map(|arg| {
            arg.replace("{checkout}", &checkout)
                .replace("{report}", &report)
        })
        .collect();
    let (program, args) = argv.split_first().expect("the schema requires a program");
    // A temporary directory of the attempt's own: checks running at once, in
    // two checkouts, never share one, and pytest's basetemp with it. It is
    // not a declared variable, so it stays out of the key.
    let temporary = attempt.join("tmp");
    fs::DirBuilder::new().mode(0o700).create(&temporary)?;
    let spawned = Command::new(program)
        .args(args)
        .env_clear()
        .envs(check_environment(&inputs.environment))
        .env("TMPDIR", &temporary)
        .current_dir(attempt)
        // The lock is the check's standard input, so every process of the
        // check holds it until the last one exits, even past the verifier.
        // Python's subprocess closes other inherited descriptors, not this one.
        .stdin(Stdio::from(lock))
        .stdout(Stdio::from(log.try_clone()?))
        .stderr(Stdio::from(log.try_clone()?))
        .process_group(0)
        .spawn();
    let mut child = match spawned {
        Ok(child) => child,
        Err(error) => {
            writeln!(
                log,
                "latticevine-verifier: cannot start {program:?}: {error}"
            )?;
            return Ok(Run {
                exit_status: None,
                timed_out: false,
            });
        }
    };
    let timeout = Duration::from_secs(command.timeout_seconds);
    let status = wait(&mut child, timeout)?;
    Ok(Run {
        exit_status: status.and_then(|status| status.code()),
        timed_out: status.is_none(),
    })
}

/// Waits for a child that leads its own process group. At the timeout it
/// kills the whole group and returns no status. Processes the group leaves
/// behind after a normal exit keep the lock until they exit.
fn wait(child: &mut Child, timeout: Duration) -> io::Result<Option<ExitStatus>> {
    let deadline = Instant::now() + timeout;
    while Instant::now() < deadline {
        if let Some(status) = child.try_wait()? {
            return Ok(Some(status));
        }
        thread::sleep(Duration::from_millis(10));
    }
    // SAFETY: killpg only sends a signal. The leader is not yet reaped, so
    // its process group ID cannot have passed to another group.
    unsafe { libc::killpg(child.id() as libc::pid_t, libc::SIGKILL) };
    child.wait()?;
    Ok(None)
}

/// Judges an attempt. Only a complete passing report, from a check that
/// exited 0, for inputs that did not change while it ran, is a pass.
fn judge(
    command: &CheckCommand,
    run: &Run,
    attempt: &Path,
    started: &CheckStarted,
    after: VerificationKey,
) -> io::Result<CheckFinished> {
    let mut reasons = Vec::new();
    if run.timed_out {
        reasons.push(Reason::TimedOut);
    }
    let (report_digest, cases) = match fs::read(attempt.join(REPORT)) {
        Err(error) if error.kind() == ErrorKind::NotFound => {
            reasons.push(Reason::NoReport);
            (None, Vec::new())
        }
        Err(error) => return Err(error),
        Ok(bytes) => match cases(&bytes) {
            None => {
                reasons.push(Reason::UnreadableReport);
                (Some(digest(&bytes)), Vec::new())
            }
            Some(cases) => {
                let mut found: Vec<&str> = cases.iter().map(|case| case.id.as_str()).collect();
                let mut required: Vec<&str> = command.cases.iter().map(String::as_str).collect();
                found.sort_unstable();
                required.sort_unstable();
                required.dedup();
                if found != required {
                    reasons.push(Reason::OtherCases);
                }
                let executed = cases
                    .iter()
                    .filter(|case| case.outcome != Outcome::Skipped)
                    .count();
                if executed == 0 {
                    reasons.push(Reason::NoCasesExecuted);
                } else if executed < cases.len() {
                    reasons.push(Reason::CasesSkipped);
                }
                (Some(digest(&bytes)), cases)
            }
        },
    };
    if after != started.key {
        reasons.push(Reason::InputsChanged);
    }
    let failed = cases
        .iter()
        .any(|case| matches!(case.outcome, Outcome::Failed | Outcome::Error));
    let verdict = if !reasons.is_empty() {
        Verdict::Inconclusive
    } else if failed == (run.exit_status == Some(0)) {
        reasons.push(Reason::ExitStatusDisagrees);
        Verdict::Inconclusive
    } else if failed {
        Verdict::Fail
    } else {
        Verdict::Pass
    };
    Ok(CheckFinished {
        attempt_id: started.attempt_id.clone(),
        verdict,
        reasons,
        exit_status: run.exit_status,
        cases,
        report_digest,
        log_digest: digest(&fs::read(attempt.join(LOG))?),
        key: after,
    })
}

/// pytest's JUnit XML, in the xunit2 family that `parcel-desk` pins.
#[derive(Deserialize)]
struct TestSuites {
    #[serde(rename = "testsuite", default)]
    suites: Vec<TestSuite>,
}

#[derive(Deserialize)]
struct TestSuite {
    #[serde(rename = "testcase", default)]
    cases: Vec<TestCase>,
}

#[derive(Deserialize)]
struct TestCase {
    #[serde(rename = "@classname")]
    classname: String,
    #[serde(rename = "@name")]
    name: String,
    failure: Option<IgnoredAny>,
    error: Option<IgnoredAny>,
    skipped: Option<IgnoredAny>,
}

/// A report's test cases, or none if it is not such a report.
fn cases(report: &[u8]) -> Option<Vec<Case>> {
    let text = std::str::from_utf8(report).ok()?;
    let report: TestSuites = quick_xml::de::from_str(text).ok()?;
    let cases = report.suites.into_iter().flat_map(|suite| suite.cases);
    Some(
        cases
            .map(|case| Case {
                id: format!("{}::{}", case.classname, case.name),
                outcome: if case.error.is_some() {
                    Outcome::Error
                } else if case.failure.is_some() {
                    Outcome::Failed
                } else if case.skipped.is_some() {
                    Outcome::Skipped
                } else {
                    Outcome::Passed
                },
            })
            .collect(),
    )
}

/// A random UUID, version 4, in its canonical lowercase form.
fn random_uuid() -> io::Result<String> {
    let mut bytes = [0u8; 16];
    File::open("/dev/urandom")?.read_exact(&mut bytes)?;
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    let hex: String = bytes.iter().map(|byte| format!("{byte:02x}")).collect();
    Ok(format!(
        "{}-{}-{}-{}-{}",
        &hex[..8],
        &hex[8..12],
        &hex[12..16],
        &hex[16..20],
        &hex[20..]
    ))
}

#[cfg(test)]
mod tests {
    use super::{cases, random_uuid};
    use crate::messages::Outcome;

    #[test]
    fn reads_pytests_junit_report() {
        let report = r#"<?xml version="1.0" encoding="utf-8"?><testsuites name="pytest tests"><testsuite name="store-nickname" errors="0" failures="1" skipped="1" tests="4"><testcase classname="test_a" name="test_passes" time="0.002" /><testcase classname="test_a" name="test_fails"><failure message="AssertionError: no">tmp &gt; x</failure></testcase><testcase classname="test_a" name="test_errs"><error message="fixture">boom</error></testcase><testcase classname="test_a" name="test_skips"><skipped type="pytest.skip" message="later" /></testcase></testsuite></testsuites>"#;
        let read: Vec<(String, Outcome)> = cases(report.as_bytes())
            .unwrap()
            .into_iter()
            .map(|case| (case.id, case.outcome))
            .collect();
        assert_eq!(
            read,
            [
                ("test_a::test_passes".into(), Outcome::Passed),
                ("test_a::test_fails".into(), Outcome::Failed),
                ("test_a::test_errs".into(), Outcome::Error),
                ("test_a::test_skips".into(), Outcome::Skipped),
            ]
        );
        assert!(cases(b"not xml <").is_none());
        assert_eq!(cases(b"<testsuites/>").unwrap().len(), 0);
    }

    #[test]
    fn attempt_ids_are_random_version_4_uuids() {
        let (first, second) = (random_uuid().unwrap(), random_uuid().unwrap());
        assert_ne!(first, second);
        assert!(crate::uuid(&first).is_ok(), "{first}");
        assert_eq!(&first[14..15], "4");
    }
}
