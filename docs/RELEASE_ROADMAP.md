# Release roadmap — phases A–G

Status: 2026-11-30. This is the current coordination plan following the technical acceptance of the refactor. It does not grant production approval. Historical checkpoint evidence remains in the existing documentation and Git history.

## Baseline and protected environments

- Repository: nocusham/ucon-trailcam-smtp; development branch `refactor/repository-layout`, draft [PR #1](https://github.com/nocusham/ucon-trailcam-smtp/pull/1).
- Technical acceptance baseline: `e29b269514fc10cd7880d9269076250daadc5ea4`. Record the full reviewed commit for each subsequent phase; documentation-only additions do not imply new runtime acceptance.
- Main and the running L3 reference remain `163f46ba2e355654a477a62073441dd61bbecb5a`. Never modify the active checkout, venv, config, database, media, logs, service or camera session during offline work. No parallel live worker on the same stream.
- S5.1–S5.5 accepted: Ubuntu/Python 3.14.4 reference regression and actual lifecycle; Debian 13 x86_64/Python 3.13.5 LXC package/installation, maintenance and systemd local-probe tests. 484 regression tests reported passing. Independent Ubuntu S5.1 package final marker not supplied; Debian full package final marker supplied. Both systemd modes and user lingering/reboot passed with local probes, not a real camera worker.
- L3 planned minimum end: 2026-12-04 17:11:34 Europe/Berlin (16:11:34 UTC). Calendar time alone is not evidence of continuous successful operation. Actual results and inbox receipt must be reviewed.
- Reference camera: DEATTI DL04; historical H4 label is not a separately validated model. UBIA backend remains required. SDK license/redistribution not resolved; no third-party wheels bundled. Production LXC and release deferred.

## Work packages

| Phase | Status | Scope | Deliverable / exit gate |
| --- | --- | --- | --- |
| A — independent repository audit | Ready | Review tracked source, structure, security, runtime/state invariants, deployment, dependency provenance, tests, documentation and release hygiene. | Evidence-based prioritized report, coverage and limits, reproducers where safe, proposed fixes and verification plan; owner reviews findings before code changes. See [agent brief](PHASE_A_AUDIT_PROMPT.md). |
| B — documentation consolidation | Pending A review | Establish canonical current documents; reconcile historical/superseded instructions, contradictory status, duplicate checkpoint text, configuration/CLI claims and model terminology; retain historical evidence. | Reviewed information architecture, current status and accurate cross-links; historical notes clearly separated. |
| C — operator documentation | Pending B / relevant fixes | Installation, configuration, credential handling, manual/systemd modes, safe service lifecycle, monitoring, backup/update/rollback, uninstall, troubleshooting and recovery. | End-user instructions checked against actual commands/templates in a disposable environment; destructive operations and limits explicit. |
| D — SDK and dependency review | Open; may begin in parallel | Confirm SDK terms, distribution/use rights, third-party notices, package provenance, supported Python/platforms, build requirements, security advisories and version pin rationale. | Written license conclusion and evidence (or explicit unresolved release blocker), dependency inventory and decisions; no unapproved redistribution. |
| E — L3 closure | Running | Finish minimum test duration, verify continuity, counters, receipts and actual inbox, missing originals/retries, telemetry, outages and resource use. | Final reference report with exact observation interval, evidence, limitations and decision; owner approves ending reference run. Do not force failure or login in parallel. |
| F — S5.6 isolated live candidate | Blocked by E and relevant A fixes | Freeze reviewed candidate and artifact digest; agree test scope, camera/account isolation, independent state, stopping conditions and recovery plan. Exercise real discovery, original download, SMTP and restart/retry behavior with consent. | Actual evidence for tested camera and scenarios, no unresolved release-blocking defects; explicitly label untested behavior. No competing worker on the same stream. |
| G — release and production approval | Blocked | Resolve release-blocking A findings, complete B–F, verify final commit regression and package/lifecycle checks as affected, versioning, changelog, artifact contents/digests, release instructions and rollback readiness. | Explicit owner approval before production LXC provisioning/activation, merge, tag or publishing. Revierwelt delivery is a later separate validation. |

## Change and evidence policy

- A is a read-only audit of tracked repository content, with isolated local analysis/tests allowed. Do not implement fixes, push, open pull requests or deploy during A. Report suspected secrets without exposing values. No live cloud/SMTP/camera endpoints; public package/advisory metadata is permitted when needed.
- Owner reviews A findings and chooses remediation order. Address confirmed critical/high or otherwise release-blocking findings before F/G; record dispositions for remaining findings. Re-test affected behavior and update documentation. Do not silently weaken permissions, lock guards, retention or receipt guarantees to make tests pass.
- Use dedicated clones/temp workspaces and fresh dependencies; never install into the live reference venv. Only synthetic state in offline tests. Do not start systemd units or perform destructive maintenance outside a deliberately disposable workspace.
- Preserve verified SMTP acceptance and latest state during code rollback; do not rewind SQLite to undo external delivery. Distinguish tested, inferred, untested and blocked claims.
- Track phase status in this roadmap with reviewed commit, evidence references, date, open blockers and owner decision. Audit output is a proposal, not automatic approval. B/C/D may overlap where safe; E continues independently. A–G are release coordination phases, not a replacement for S/R checkpoint evidence.

## Next action

Run Phase A using the [standalone agent prompt](PHASE_A_AUDIT_PROMPT.md). Review its report before implementing fixes or consolidating documentation. Retain the Debian test LXC for later isolated verification; do not convert synthetic test state to production.
