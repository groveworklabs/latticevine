## Summary
<!-- Briefly describe what this PR changes and why. -->

## Linked Issue
<!-- Use `Closes #<number>` for the sub-issue this PR completes, or `Refs #<number>` if a later PR will complete it. -->
Closes #

## Type of Change
- [ ] `feat` — New feature or capability
- [ ] `fix` — Bug fix
- [ ] `docs` — Documentation only
- [ ] `refactor` — Code change without behavior change
- [ ] `test` — Tests or fixtures
- [ ] `ci` / `chore` — Tooling, CI, or repo maintenance
- [ ] `security` — Security hardening or vulnerability fix

## Testing & Verification
<!-- Describe how you tested these changes (unit tests, integration tests, manual verification). -->
- [ ] Added/updated automated tests
- [ ] Verified locally

## Project Invariants (check all that apply)
- [ ] Only the verifier marks a step verified; checkpoints hold references (invariant 1)
- [ ] The full key is recomputed after a check; no partial or empty report passes (invariant 2)
- [ ] Check start and finish stay separate events, with the per-checkout lock (invariant 3)
- [ ] An unanswered dispatch routes to review, never to a new operation ID (invariant 4)
- [ ] New check inputs are in the verification key (invariant 5)
- [ ] Eligible inputs come only from the checkout and the configured exclusions (invariant 6)
- [ ] The ledger stays append-only (invariant 7)
- [ ] Operation IDs are random UUIDs minted in their own node (invariant 8)
- [ ] A preview needs a recorded approval for the same patch digest (invariant 9)
- [ ] Git runs on the private index with pinned configuration (invariant 10)
- [ ] Repeated calls are harmless: guarded edits and checkpointed request IDs (invariant 11)
- [ ] Graph changes keep paused threads resumable (invariant 12)
- [ ] No secrets or real personal data in code, fixtures or logs
- [ ] N/A (docs or chore only)
