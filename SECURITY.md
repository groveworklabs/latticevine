# Security Policy

Latticevine decides whether a coding agent's work counts as verified, and whether a consequential action, a receipt preview, may be written. Briarhedge's gateway trusts its status command as evidence. So a flaw that yields a false pass, a preview without an approval for that exact patch, a change to a developer's checkout during inspection, or code execution from a tampered checkpoint or ledger is a security issue.

## Supported Versions

During pre-`v1.0.0` development, security fixes for `Latticevine` reach `main` through pull requests like any change and ship in the next minor or patch release. Once `v1.0.0` is released, security patches will be supported for the latest `v1.x` release line.

## Reporting a Vulnerability

**Please do not report security vulnerabilities via public GitHub Issues.**

Instead, please report them privately using **GitHub Private Vulnerability Reporting** (under the repository's **Security** tab -> **Report a vulnerability**) or by contacting the maintainer directly.

Please include:
- A clear description of the vulnerability and affected component(s).
- Steps to reproduce or a minimal proof-of-concept.
- Potential security impact (e.g., data exposure, privilege escalation, secret disclosure).

You can expect an initial acknowledgment within **48 hours** and a remediation timeline once reproduced.

## Core Security Invariants in Scope

- **No false pass:** only the verifier marks a step verified, and only for a complete passing report whose full verification key is unchanged after the check. No note, checkpoint, exit code or agent message can make a step pass, and status answers `pass` to Briarhedge only when every step holds such a report.
- **Approval bound to one patch:** a preview is written only under a recorded approval for its operation ID and patch digest, after the verifier confirms the same digest and a current pass. A rejected or expired operation, or a changed patch, writes no preview, and one approved operation writes at most one.
- **Unforgeable retry keys:** operation IDs are random UUIDs minted by the workflow in a node of their own; the agent never supplies one.
- **Read-only inspection:** status, the handoff, the evidence bundle and resume never modify the agent's checkout, its Git index or its `.git` directory; status, the handoff and the evidence bundle also write no ledger event.
  - The verifier's Git reads only the index and the objects from the checkout's `.git`. Nothing else there, such as its configuration, attributes, excludes, hooks or refs, changes what the verifier runs, writes or reports.
  - So inspecting a checkout runs no command the checkout names, and the patch depends only on the eligible files and the base commit.
- **Evidence integrity:** the ledger is append-only, written only by the verifier, and read only on its own machine and operating system; history is never updated or deleted.
- **Declared environment only:** a check runs with only the environment variables declared for it, so undeclared secrets in the caller's environment never reach a check or its report.
- **Restricted deserialisation:** checkpoints are read with a serializer that allows only Latticevine's own types, so a tampered checkpoint database cannot run code on load.
- **Secrets:** no credential is committed to the repository. Releases publish through PyPI Trusted Publishing, with no stored token.
- **Synthetic test data:** tests, fixtures and published examples use only the synthetic Parcel Desk data and contain no real personal data.

Out of scope: what an agent can do inside its own checkout. Latticevine verifies what the agent changed; it does not sandbox the agent.
