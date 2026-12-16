//! Crash points for the restart harness. `LATTICEVINE_CRASH` set to
//! `<before|after>:ledger:<commit>` ends this process's group abruptly just
//! before or after the ledger's commit function commits `<commit>`. A commit is
//! named by its event kind and, for a check's events, its step, such as
//! `check_started:return-nickname`; a kind alone names it for every step.

use std::env;

pub fn point(when: &str, commit: &str) {
    let Ok(spec) = env::var("LATTICEVINE_CRASH") else {
        return;
    };
    let Some(target) = spec.strip_prefix(&format!("{when}:ledger:")) else {
        return;
    };
    if commit == target || commit.starts_with(&format!("{target}:")) {
        // SAFETY: killpg only sends a signal, here to this process's own group.
        unsafe { libc::killpg(libc::getpgrp(), libc::SIGKILL) };
    }
}
