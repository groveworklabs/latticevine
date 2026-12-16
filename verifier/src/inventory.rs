//! The checkout's inventory: its eligible inputs, the per-file manifest and
//! workspace digest over them, and the binary-safe patch against the base.
//!
//! Eligible inputs are every tracked file, and every untracked file that no
//! `.gitignore` inside the checkout excludes, less the configured exclusions.
//! `.git/info/exclude` and a user's global excludes never apply.

use std::collections::BTreeSet;
use std::fs;
use std::io::ErrorKind;
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::PermissionsExt;
use std::path::Path;

use crate::git::Git;
use crate::messages::{
    Change, Edit, FileEntry, FileMode, Inventory, Problem, ProblemKind, VerifierConfig, digest,
};

/// Refuses a configuration with another message marker.
pub fn check_config(config: &VerifierConfig) -> Result<(), Vec<Problem>> {
    if config.message == VerifierConfig::MARKER {
        return Ok(());
    }
    let detail = format!(
        "expected {}, found {:?}",
        VerifierConfig::MARKER,
        config.message
    );
    Err(vec![Problem::new(ProblemKind::Unreadable, &[], detail)])
}

/// The checkout's inventory, and, if `patch_to` names a file outside the
/// checkout, the patch's bytes written there: exactly the bytes digested.
pub fn inventory(
    checkout: &Path,
    base: &str,
    config: &VerifierConfig,
    patch_to: Option<&Path>,
) -> Result<Inventory, Vec<Problem>> {
    check_config(config)?;
    let git = Git::open(checkout).map_err(|problem| vec![problem])?;
    if let Some(path) = patch_to {
        let parent = path
            .parent()
            .filter(|parent| !parent.as_os_str().is_empty());
        // A directory that cannot be resolved is refused as if inside.
        let inside = match parent.unwrap_or(Path::new(".")).canonicalize() {
            Ok(directory) => directory.starts_with(&git.checkout),
            Err(_) => true,
        };
        if inside {
            let detail = format!(
                "{} must be in an existing directory outside the checkout",
                path.display()
            );
            return Err(vec![Problem::new(ProblemKind::Unreadable, &[], detail)]);
        }
    }
    let base = resolve(&git, base)?;
    let (files, untracked) = eligible(&git, config)?;
    add_untracked(&git, &untracked)?;
    let patch = git.run(&diff(&base, &["--binary"]), None)?;
    if let Some(path) = patch_to {
        fs::write(path, &patch).map_err(|error| {
            let detail = format!("cannot write the patch to {}: {error}", path.display());
            vec![Problem::new(ProblemKind::Unreadable, &[], detail)]
        })?;
    }
    Ok(Inventory::new(base, files, digest(&patch)))
}

/// The full ID of the commit whose ID, or a unique prefix of it, is `base`.
pub fn resolve(git: &Git, base: &str) -> Result<String, Vec<Problem>> {
    let resolved = git
        .run(
            &[
                "rev-parse",
                "--verify",
                "--end-of-options",
                &format!("{base}^{{commit}}"),
            ],
            None,
        )
        .map_err(|_| {
            let detail = format!(
                "{base:?} is not the ID of a commit in {}; the verifier reads no ref from the checkout",
                git.checkout.display()
            );
            vec![Problem::new(ProblemKind::UnknownBase, &[], detail)]
        })?;
    Ok(String::from_utf8_lossy(resolved.trim_ascii_end()).into_owned())
}

/// Adds the untracked eligible files to the private index as intent-to-add,
/// so a diff shows them as new files; --force, because `git add` would apply
/// .git/info/exclude, which never decides eligibility.
fn add_untracked(git: &Git, untracked: &BTreeSet<String>) -> Result<(), Vec<Problem>> {
    if untracked.is_empty() {
        return Ok(());
    }
    let pathspecs: Vec<u8> = untracked
        .iter()
        .flat_map(|p| [p.as_bytes(), b"\0"].concat())
        .collect();
    let add = [
        "add",
        "--force",
        "--intent-to-add",
        "--pathspec-from-file=-",
        "--pathspec-file-nul",
    ];
    git.run(&add, Some(pathspecs))?;
    Ok(())
}

/// A diff from `base` to the files on disk, with every setting that could
/// change its bytes pinned.
fn diff<'a>(base: &'a str, format: &[&'a str]) -> Vec<&'a str> {
    let mut args = vec!["diff"];
    args.extend_from_slice(format);
    args.extend([
        "--full-index",
        "--no-renames",
        "--no-ext-diff",
        "--no-textconv",
        "--no-color",
        "--diff-algorithm=myers",
        "--unified=3",
        "--src-prefix=a/",
        "--dst-prefix=b/",
        base,
        "--",
    ]);
    args
}

/// The eligible files that differ from `base`, sorted by path.
pub fn edits(
    git: &Git,
    base: &str,
    untracked: &BTreeSet<String>,
) -> Result<Vec<Edit>, Vec<Problem>> {
    add_untracked(git, untracked)?;
    let listing = git.run(&diff(base, &["--name-status", "-z"]), None)?;
    let mut fields = listing.split(|&byte| byte == 0).filter(|f| !f.is_empty());
    let mut edits = Vec::new();
    while let (Some(status), Some(path)) = (fields.next(), fields.next()) {
        let change = match status.first() {
            Some(b'A') => Change::Added,
            Some(b'D') => Change::Deleted,
            _ => Change::Modified,
        };
        let path = String::from_utf8_lossy(path).into_owned();
        edits.push(Edit { path, change });
    }
    Ok(edits)
}

/// The per-file manifest of the checkout's eligible files, sorted by path,
/// and which of them are untracked.
pub fn eligible(
    git: &Git,
    config: &VerifierConfig,
) -> Result<(Vec<FileEntry>, BTreeSet<String>), Vec<Problem>> {
    let tracked = paths(
        git.run(&["ls-files", "-z", "--cached"], None)
            .map_err(|p| vec![p])?,
    )?;
    let mut untracked_args = vec![
        "ls-files",
        "-z",
        "--others",
        "--exclude-per-directory=.gitignore",
    ];
    let excludes: Vec<String> = config
        .exclude
        .iter()
        .map(|p| format!("--exclude={p}"))
        .collect();
    untracked_args.extend(excludes.iter().map(String::as_str));
    let untracked = paths(git.run(&untracked_args, None).map_err(|p| vec![p])?)?;

    let mut files = Vec::new();
    for path in tracked.union(&untracked) {
        files.push(entry(&git.checkout, path).map_err(|problem| vec![problem])?);
    }

    Ok((files, untracked))
}

/// The NUL-separated paths `git ls-files -z` prints, sorted and once each.
fn paths(listing: Vec<u8>) -> Result<BTreeSet<String>, Vec<Problem>> {
    let unsupported =
        |detail: String| vec![Problem::new(ProblemKind::UnsupportedFile, &[], detail)];
    let mut paths = BTreeSet::new();
    for raw in listing
        .split(|&byte| byte == 0)
        .filter(|raw| !raw.is_empty())
    {
        let path = String::from_utf8(raw.to_vec())
            .map_err(|_| unsupported(format!("{:?} is not UTF-8", String::from_utf8_lossy(raw))))?;
        if path.ends_with('/') {
            return Err(unsupported(format!("{path} is a nested repository")));
        }
        paths.insert(path);
    }
    Ok(paths)
}

fn entry(checkout: &Path, path: &str) -> Result<FileEntry, Problem> {
    let full = checkout.join(path);
    let problem = |detail: String| Problem::new(ProblemKind::UnsupportedFile, &[], detail);
    let metadata = match fs::symlink_metadata(&full) {
        Err(error) if error.kind() == ErrorKind::NotFound => {
            let (mode, digest) = (FileMode::Deleted, None);
            return Ok(FileEntry {
                path: path.to_owned(),
                mode,
                digest,
            });
        }
        other => other.map_err(|error| problem(format!("{path}: {error}")))?,
    };
    let (mode, bytes) = if metadata.is_symlink() {
        let target = fs::read_link(&full).map_err(|error| problem(format!("{path}: {error}")))?;
        (FileMode::Symlink, target.as_os_str().as_bytes().to_vec())
    } else if metadata.is_file() {
        // Git keeps only whether the owner may execute a file.
        let executable = metadata.permissions().mode() & 0o100 != 0;
        let mode = if executable {
            FileMode::Executable
        } else {
            FileMode::Regular
        };
        (
            mode,
            fs::read(&full).map_err(|error| problem(format!("{path}: {error}")))?,
        )
    } else {
        return Err(problem(format!(
            "{path} is neither a file nor a link (a submodule?)"
        )));
    };
    Ok(FileEntry {
        path: path.to_owned(),
        mode,
        digest: Some(digest(&bytes)),
    })
}
