//! The checkout's inventory: its eligible inputs, the per-file manifest and
//! workspace digest over them, and the binary-safe patch against the base.
//!
//! Eligible inputs are every tracked file, and every untracked file that no
//! `.gitignore` inside the checkout excludes, less the configured exclusions.
//! `.git/info/exclude` and a user's global excludes never apply. A check runs
//! on an export of exactly these files, so no other file reaches it.

use std::collections::{BTreeMap, BTreeSet};
use std::ffi::OsStr;
use std::fs;
use std::io::{self, ErrorKind, Write};
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::{OpenOptionsExt, PermissionsExt, symlink};
use std::path::{Component, Path};

use sha1::{Digest, Sha1};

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
    let (files, untracked) = eligible(&git, &config.exclude, None)?;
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
    let full = String::from_utf8_lossy(resolved.trim_ascii_end()).into_owned();
    check_objects(git, &full)?;
    Ok(full)
}

/// Checks every object the base commit reaches (the commit, its trees and
/// their files) against its ID. Git reads the checkout's object store without
/// re-hashing it, so a rewritten object could otherwise hide a change from the
/// patch and the edits.
fn check_objects(git: &Git, base: &str) -> Result<(), Vec<Problem>> {
    let tree = git.run(&["rev-parse", &format!("{base}^{{tree}}")], None)?;
    let tree = String::from_utf8_lossy(tree.trim_ascii_end()).into_owned();
    let mut objects = BTreeMap::from([
        (base.to_owned(), "the base commit".to_owned()),
        (tree, "the base's top tree".to_owned()),
    ]);
    let listing = git.run(&["ls-tree", "-r", "-t", "-z", "--full-tree", base], None)?;
    for record in listing.split(|&byte| byte == 0) {
        // `<mode> <type> <id>\t<path>`; a submodule's commit is in another store.
        let Some(tab) = record.iter().position(|&byte| byte == b'\t') else {
            continue;
        };
        let fields: Vec<&[u8]> = record[..tab].split(|&byte| byte == b' ').collect();
        if let [_, b"blob" | b"tree", id] = fields[..] {
            let path = String::from_utf8_lossy(&record[tab + 1..]);
            let id = String::from_utf8_lossy(id).into_owned();
            objects.entry(id).or_insert(format!("the base's {path}"));
        }
    }
    let request: String = objects.keys().map(|id| format!("{id}\n")).collect();
    let batch = git.run(&["cat-file", "--batch"], Some(request.into_bytes()))?;
    let mut rest = &batch[..];
    for (id, what) in &objects {
        let corrupt = |state: &str| {
            let detail = format!("{what}: object {id} {state} in the checkout's object store");
            vec![Problem::new(ProblemKind::CorruptObject, &[], detail)]
        };
        // `<id> <type> <size>\n<content>\n`, or `<id> missing\n`.
        let end = rest
            .iter()
            .position(|&byte| byte == b'\n')
            .ok_or_else(|| corrupt("is missing"))?;
        let header = String::from_utf8_lossy(&rest[..end]).into_owned();
        rest = &rest[end + 1..];
        let mut fields = header.split(' ').skip(1);
        let (Some(kind), Some(size)) = (fields.next(), fields.next()) else {
            return Err(corrupt("is missing"));
        };
        let size: usize = size.parse().map_err(|_| corrupt("is unreadable"))?;
        let content = rest.get(..size).ok_or_else(|| corrupt("is unreadable"))?;
        rest = rest.get(size + 1..).unwrap_or_default();
        let mut hasher = Sha1::new();
        hasher.update(format!("{kind} {size}\0").as_bytes());
        hasher.update(content);
        let actual: String = hasher
            .finalize()
            .iter()
            .map(|byte| format!("{byte:02x}"))
            .collect();
        if actual != *id {
            return Err(corrupt("does not match its ID"));
        }
    }
    Ok(())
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

/// The per-file manifest of the checkout's eligible files, less `exclude`,
/// sorted by path, and which of them are untracked. With `export`, an
/// existing empty directory, each file is also written there with the very
/// bytes and mode the manifest records.
pub fn eligible(
    git: &Git,
    exclude: &[String],
    export: Option<&Path>,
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
    let excludes: Vec<String> = exclude.iter().map(|p| format!("--exclude={p}")).collect();
    untracked_args.extend(excludes.iter().map(String::as_str));
    let untracked = paths(git.run(&untracked_args, None).map_err(|p| vec![p])?)?;

    let mut files = Vec::new();
    for path in tracked.union(&untracked) {
        files.push(entry(&git.checkout, path, export).map_err(|problem| vec![problem])?);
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

fn entry(checkout: &Path, path: &str, export: Option<&Path>) -> Result<FileEntry, Problem> {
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
        if !stays_inside(checkout, path, &full, &target) {
            let target = target.display();
            return Err(problem(format!(
                "{path} links to {target}, outside the checkout"
            )));
        }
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
    if let Some(root) = export {
        write(root, path, mode, &bytes).map_err(|error| {
            let detail = format!("cannot export {path} into {}: {error}", root.display());
            Problem::new(ProblemKind::LedgerFailed, &[], detail)
        })?;
    }
    Ok(FileEntry {
        path: path.to_owned(),
        mode,
        digest: Some(digest(&bytes)),
    })
}

/// Whether the link at `path` (`full` in the checkout) stays inside
/// `checkout`, a real path. Only its target's text is an input, so what it
/// reaches must be in the key too. Read as text from the link's directory,
/// the target must never climb above the checkout's top, since an export at
/// another depth follows the same text; and resolved through any links on
/// the way, it must land inside. An absolute target never counts.
fn stays_inside(checkout: &Path, path: &str, full: &Path, target: &Path) -> bool {
    let Some(parent) = full.parent() else {
        return false;
    };
    let mut depth = Path::new(path).components().count().saturating_sub(1);
    for part in target.components() {
        match part {
            Component::Normal(_) => depth += 1,
            Component::CurDir => {}
            Component::ParentDir => match depth.checked_sub(1) {
                Some(up) => depth = up,
                None => return false,
            },
            Component::RootDir | Component::Prefix(_) => return false,
        }
    }
    crate::ledger::real(&parent.join(target)).is_ok_and(|real| real.starts_with(checkout))
}

/// Writes a file or link at `path` under `root`, making its directories, and
/// never through a link: nothing it writes lands outside `root`.
fn write(root: &Path, path: &str, mode: FileMode, bytes: &[u8]) -> io::Result<()> {
    let unsafe_path = || io::Error::other("not a plain relative path");
    let mut destination = root.to_path_buf();
    let mut parts = Path::new(path).components().peekable();
    while let Some(part) = parts.next() {
        let Component::Normal(part) = part else {
            return Err(unsafe_path());
        };
        destination.push(part);
        if parts.peek().is_none() {
            break;
        }
        match fs::symlink_metadata(&destination) {
            Ok(metadata) if metadata.is_dir() => {}
            Ok(_) => return Err(unsafe_path()),
            Err(error) if error.kind() == ErrorKind::NotFound => fs::create_dir(&destination)?,
            Err(error) => return Err(error),
        }
    }
    match mode {
        FileMode::Symlink => symlink(OsStr::from_bytes(bytes), &destination),
        FileMode::Regular | FileMode::Executable => fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(if mode == FileMode::Executable {
                0o755
            } else {
                0o644
            })
            .open(&destination)?
            .write_all(bytes),
        FileMode::Deleted => Ok(()),
    }
}

#[cfg(test)]
mod tests {
    use std::env;
    use std::fs;
    use std::os::unix::fs::{PermissionsExt, symlink};
    use std::process;

    use super::write;
    use crate::messages::FileMode;

    #[test]
    fn an_export_never_writes_through_a_link_or_out_of_its_root() {
        let scratch = env::temp_dir().join(format!("latticevine-export-{}", process::id()));
        let _ = fs::remove_dir_all(&scratch);
        let (root, outside) = (scratch.join("root"), scratch.join("outside"));
        fs::create_dir_all(&root).unwrap();
        fs::create_dir_all(&outside).unwrap();

        write(&root, "a/b/run.sh", FileMode::Executable, b"echo\n").unwrap();
        let mode = fs::metadata(root.join("a/b/run.sh"))
            .unwrap()
            .permissions()
            .mode();
        assert_eq!(mode & 0o100, 0o100);
        write(
            &root,
            "link",
            FileMode::Symlink,
            outside.as_os_str().as_encoded_bytes(),
        )
        .unwrap();
        assert_eq!(fs::read_link(root.join("link")).unwrap(), outside);
        // A file is written once: never over a link, or over another file.
        symlink(outside.join("target"), root.join("leaf")).unwrap();
        for path in [
            "link/escaped",
            "a/b/run.sh/x",
            "../escaped",
            "/escaped",
            "a/../x",
            "leaf",
        ] {
            assert!(
                write(&root, path, FileMode::Regular, b"x").is_err(),
                "{path}"
            );
        }
        assert!(write(&root, "a/b/run.sh", FileMode::Regular, b"x").is_err());
        assert_eq!(fs::read_dir(&outside).unwrap().count(), 0);
        assert!(!scratch.join("escaped").exists());
        fs::remove_dir_all(&scratch).unwrap();
    }
}
