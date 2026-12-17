//! Git, run so that it never writes to a checkout, its index or its `.git`,
//! and nothing in the checkout's `.git` but its index and objects changes
//! what it does.
//!
//! Every call runs on a private Git directory outside the checkout, with the
//! checkout as its work tree: a copy of the index, an object directory that
//! reads the checkout's objects as alternates, and no configuration,
//! attributes, excludes, hooks or refs. The index is rebuilt from the
//! checkout's entries alone, with no file metadata or flags that would let Git
//! skip reading a file, and no attributes in the checkout apply. System and global configuration and
//! attribute files, and `core.fsmonitor`, are off, and no inherited `GIT_*`
//! variable applies. `core.ignorecase` follows the checkout's file system. A base is therefore named by its commit ID: no ref of the
//! checkout's is read.

use std::env;
use std::fs;
use std::io::{ErrorKind, Read, Write};
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::{DirBuilderExt, MetadataExt};
use std::os::unix::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::thread;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use crate::messages::{Problem, ProblemKind};

const TIMEOUT: Duration = Duration::from_secs(120);
/// Git's empty tree, the source of attributes: none in the checkout apply, so
/// the patch holds the eligible files' bytes as they are. Needs Git 2.40.
const NO_ATTRIBUTES: &str = "--attr-source=4b825dc642cb6eb9a060e54bf8d69288fbee4904";

pub struct Git {
    /// The checkout's top directory, canonical.
    pub checkout: PathBuf,
    private: PathBuf,
    objects: PathBuf,
    /// Whether the checkout's file system ignores case in names. Git's own
    /// `core.ignorecase` is not read, so this is found as `git init` finds it.
    ignore_case: bool,
}

impl Git {
    /// Prepares private Git state for the checkout whose top is `checkout`,
    /// which must hold its repository in a `.git` directory.
    pub fn open(checkout: &Path) -> Result<Self, Problem> {
        let checkout = checkout
            .canonicalize()
            .unwrap_or_else(|_| checkout.to_owned());
        let repository = checkout.join(".git");
        if !repository.is_dir() {
            let detail = format!("{} has no .git directory", checkout.display());
            return Err(Problem::new(ProblemKind::NotACheckout, &[], detail));
        }
        let index = repository.join("index");
        let objects = repository.join("objects");

        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_nanos();
        let name = format!("latticevine-verifier-{}-{nanos}", std::process::id());
        let private = env::temp_dir().join(name);
        let failed = |error: std::io::Error| {
            let detail = format!("cannot prepare a private index: {error}");
            Problem::new(ProblemKind::GitFailed, &[], detail)
        };
        fs::DirBuilder::new()
            .mode(0o700)
            .create(&private)
            .map_err(failed)?;
        // From here, dropping `git` removes the private directory.
        let ignore_case = same_file(&repository, &checkout.join(".GIT"));
        let git = Self {
            checkout,
            private,
            objects,
            ignore_case,
        };
        let private = git.private.canonicalize().map_err(failed)?;
        if private.starts_with(&git.checkout) {
            let detail = format!(
                "the temporary directory {} is inside the checkout",
                private.display()
            );
            return Err(Problem::new(ProblemKind::GitFailed, &[], detail));
        }
        fs::create_dir(git.private.join("objects")).map_err(failed)?;
        fs::create_dir(git.private.join("refs")).map_err(failed)?;
        // An unborn branch: enough for Git to take the directory as a repository.
        fs::write(git.private.join("HEAD"), "ref: refs/heads/latticevine\n").map_err(failed)?;
        // A checkout with no index yet has nothing to copy: Git reads none as empty.
        if index.exists() {
            fs::copy(&index, git.private.join("index")).map_err(failed)?;
        }
        // A split index keeps its shared part beside it, in the Git directory.
        for entry in fs::read_dir(&repository).map_err(failed)? {
            let entry = entry.map_err(failed)?;
            let name = entry.file_name();
            if name.as_bytes().starts_with(b"sharedindex.")
                && entry.file_type().map_err(failed)?.is_file()
            {
                fs::copy(entry.path(), git.private.join(name)).map_err(failed)?;
            }
        }
        // Rebuild the index from its entries alone. Its file metadata would let
        // Git skip reading a file, and its flags would let Git skip it: without
        // them, the patch covers every tracked file's bytes as they are on disk.
        let entries = git.run(&["ls-files", "-z", "--stage"], None)?;
        match fs::remove_file(git.private.join("index")) {
            Err(error) if error.kind() != ErrorKind::NotFound => return Err(failed(error)),
            _ => {}
        }
        if !entries.is_empty() {
            git.run(&["update-index", "-z", "--index-info"], Some(entries))?;
        }
        Ok(git)
    }

    /// Runs `git args` in the checkout on the private state, feeding it `stdin`.
    pub fn run(&self, args: &[&str], stdin: Option<Vec<u8>>) -> Result<Vec<u8>, Problem> {
        let private = Private {
            directory: &self.private,
            index: self.private.join("index"),
            objects: self.private.join("objects"),
            alternates: &self.objects,
            ignore_case: self.ignore_case,
        };
        run(&self.checkout, private, args, stdin)
    }
}

impl Drop for Git {
    fn drop(&mut self) {
        if let Err(error) = fs::remove_dir_all(&self.private) {
            eprintln!(
                "latticevine-verifier: cannot remove {}: {error}",
                self.private.display()
            );
        }
    }
}

struct Private<'a> {
    directory: &'a Path,
    index: PathBuf,
    objects: PathBuf,
    alternates: &'a Path,
    ignore_case: bool,
}

/// Whether two paths name one file, as on a file system that ignores case.
fn same_file(a: &Path, b: &Path) -> bool {
    match (fs::metadata(a), fs::metadata(b)) {
        (Ok(a), Ok(b)) => (a.dev(), a.ino()) == (b.dev(), b.ino()),
        _ => false,
    }
}

fn run(
    cwd: &Path,
    private: Private,
    args: &[&str],
    stdin: Option<Vec<u8>>,
) -> Result<Vec<u8>, Problem> {
    let failed = |detail: String| {
        let detail = format!("git {} failed: {detail}", args.first().unwrap_or(&""));
        Problem::new(ProblemKind::GitFailed, &[], detail)
    };
    let mut command = Command::new("git");
    for (name, _) in env::vars_os() {
        if name.as_bytes().starts_with(b"GIT_") {
            command.env_remove(name);
        }
    }
    command
        .env("GIT_CONFIG_NOSYSTEM", "1")
        .env("GIT_CONFIG_GLOBAL", "/dev/null")
        .env("GIT_ATTR_NOSYSTEM", "1")
        .env("GIT_OPTIONAL_LOCKS", "0")
        .env("GIT_LITERAL_PATHSPECS", "1");
    command
        .env("GIT_DIR", private.directory)
        .env("GIT_WORK_TREE", cwd)
        .env("GIT_INDEX_FILE", private.index)
        .env("GIT_OBJECT_DIRECTORY", private.objects)
        .env("GIT_ALTERNATE_OBJECT_DIRECTORIES", private.alternates)
        .args([
            "-c",
            "core.fsmonitor=false",
            "-c",
            "core.attributesFile=/dev/null",
            NO_ATTRIBUTES,
        ])
        .args(if private.ignore_case {
            &["-c", "core.ignorecase=true"][..]
        } else {
            &[]
        })
        .args(args)
        .current_dir(cwd)
        .stdin(if stdin.is_some() {
            Stdio::piped()
        } else {
            Stdio::null()
        })
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .process_group(0);
    let mut child = command.spawn().map_err(|error| failed(error.to_string()))?;

    let writer = child
        .stdin
        .take()
        .zip(stdin)
        .map(|(mut pipe, bytes)| thread::spawn(move || pipe.write_all(&bytes)));
    let read = |mut pipe: Box<dyn Read + Send>| {
        thread::spawn(move || {
            let mut bytes = Vec::new();
            pipe.read_to_end(&mut bytes).map(|_| bytes)
        })
    };
    let stdout = read(Box::new(child.stdout.take().expect("stdout is piped")));
    let stderr = read(Box::new(child.stderr.take().expect("stderr is piped")));

    let deadline = Instant::now() + TIMEOUT;
    let status = loop {
        match child.try_wait() {
            Ok(Some(status)) => break status,
            Ok(None) if Instant::now() < deadline => thread::sleep(Duration::from_millis(5)),
            Ok(None) => {
                // shortcut: kills git, not its process group; git starts no
                // children for these commands. Checks (#7) need the group killed.
                let _ = child.kill();
                let _ = child.wait();
                return Err(failed(format!("timed out after {}s", TIMEOUT.as_secs())));
            }
            Err(error) => return Err(failed(error.to_string())),
        }
    };
    let join = |handle: thread::JoinHandle<std::io::Result<Vec<u8>>>| {
        handle
            .join()
            .expect("a pipe reader never panics")
            .map_err(|e| failed(e.to_string()))
    };
    let out = join(stdout)?;
    let err = join(stderr)?;
    if !status.success() {
        return Err(failed(String::from_utf8_lossy(&err).trim().to_owned()));
    }
    if let Some(writer) = writer {
        writer
            .join()
            .expect("a pipe writer never panics")
            .map_err(|e| failed(e.to_string()))?;
    }
    Ok(out)
}
