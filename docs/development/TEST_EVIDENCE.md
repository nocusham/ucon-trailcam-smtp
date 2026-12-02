# Verification evidence

This index records verification checkpoints and their source commits. Capture dates, counts and limitations belong to the recorded runs. The readiness matrix and roadmap track current decisions. [Readiness matrix](../PRODUCTION_READINESS.md) · [Release roadmap](../RELEASE_ROADMAP.md)

## Reference runs L1-L3

| Historical checkpoint | Recorded evidence |
| --- | --- |
| L1 · 2026-11-27 | Owner stopped after cycle 1,529. Latest cumulative counters report six relay openings and six single-image acceptances. Owner confirmed all six inbox deliveries. Three observed transient cloud failures recovered. End queue held ten sent events. |
| L2 · 2026-11-27 | Separate three-cycle idle restart on the same queue. Three successes, no relay, resend or alarm attempts, and ten sent events retained. This was a normal restart. |
| L3 · 2026-11-28 interim | Initial counters and offline examination of supplied logs record early cloud, relay and telemetry behavior. See the original interim record for its successive windows and counting limitations. |
| L3 · 2026-11-29 interim on `163f46ba2e355654a477a62073441dd61bbecb5a` | Supplied evidence through 2,658 successful cloud cycles. 29 new events, 28 verified originals, 28 SMTP acceptances and one pending original with seven persisted missing retries. No independent inbox or event-completeness verification at this checkpoint. |

Full historical analyses, test conditions, telemetry windows and findings are preserved in the [pinned service evidence](https://github.com/nocusham/ucon-trailcam-smtp/blob/a26bb7f0296b022250a04a2179f9ab6b2fb6ee65/docs/SERVICE.md). These are separate from the new candidate validation gate. The [development history](DEVELOPMENT_HISTORY.md) retains earlier camera communication, experiments and observations.

## Retention and historical delivery R1-R4

| Phase | Decision and retained evidence |
| --- | --- |
| R1 | Apply the shared automatic capture-age limit across discovery, download and SMTP, with a current-time start on new queues. Owner verification reported 259/259 at `41b3361`. |
| R2 | Distinguish accepted, expired definitely-unsent and uncertain events. Retain evidence before deletions, reconcile interrupted unlinks, age metadata and receipts separately, and track known incomplete attempts. The old checkpoints include the permission fixture analysis and its later retests. |
| R3 | Persist fresh, allowlisted camera telemetry independently of image downloads. Keep reported activity and separate photo observations distinct. |
| R4 | Add explicit historical preview, export and SMTP, separate acceptance, and grouped historical resolution. The correction at `27bfacb` recorded 74/74 targeted and 337/337 full under `umask 0002` after the earlier cleanup fixture failures. Final integration at `a5f67f7` recorded 363/363 in both full and package regressions. The separate final package marker at that checkpoint was absent. |

The exact checkpoints, test counts, failures and owner-approved requirements are interleaved in the pinned [deployment record](https://github.com/nocusham/ucon-trailcam-smtp/blob/a26bb7f0296b022250a04a2179f9ab6b2fb6ee65/deploy/README.md) and [test record](https://github.com/nocusham/ucon-trailcam-smtp/blob/a26bb7f0296b022250a04a2179f9ab6b2fb6ee65/tests/README.md).

## Technical acceptance S1-S5.5

| Historical phase | Owner-provided evidence |
| --- | --- |
| S1 · `56979da` | Simplified the installation design and removed obsolete privileged prototype paths. 253/253 and package/bundle check at the recorded checkpoint. |
| S2–S4 · `efc7aa3` through `013ab5d` | Fresh private development install, private logging, both unit renderings, backup/updates/rollback/rotation and uninstall. The complete regression at `013ab5d` was 484/484 under `umask 0002`. |
| S5.1 · `6f4a6b7` | Ubuntu/Python 3.14.4 reference regression, 484/484 in 3.848 s, and actual disposable installation with maintenance entry-point checks. Separate final package marker absent. |
| S5.2 · `527398c` | Actual disposable update. Apply retained the latest two synthetic SMTP receipts. |
| S5.3 · `498863f` | Actual code rollback and rotation. Five current synthetic receipts and three verified completed groups retained. Manual and incomplete backup fixtures preserved. |
| S5.4 · `0a6ccfe` | Actual keep-data uninstall and both full purge paths, with external fixtures preserved. |
| S5.5a/b · `debd80d` and `d236c1d` | Full package/installation marker and actual maintenance confirmed on Debian 13 x86-64 with Python 3.13.5 in unprivileged Proxmox LXC. |
| S5.5c.1/c.2 · `3b914b3`, `7c3ee72`, `c86b2d3` | User systemd and system service lifecycle and journal evidence, including automatic failure restart at about 60 seconds and clean removal. Both used local test processes. |
| S5.5c.3 · `40d27ee` and `e29b269` | User-systemd lingering probe auto-started after LXC reboot with a manager-class session and no interactive login. The owner confirmed graceful stop, unit removal, file integrity and restoration of the prior lingering state. |

The exact LXC log timeline and earlier follow-up tests remain in the pinned [LXC record](https://github.com/nocusham/ucon-trailcam-smtp/blob/a26bb7f0296b022250a04a2179f9ab6b2fb6ee65/docs/LXC.md) and [readiness record](https://github.com/nocusham/ucon-trailcam-smtp/blob/a26bb7f0296b022250a04a2179f9ab6b2fb6ee65/docs/PRODUCTION_READINESS.md). The application runtime was not started by the systemd probes.

## Phase A offline remediation

On 2026-12-02, the tested source tree `01a59fbd622596d96487ae2931ab967839466961` was verified to match the tree on `main` after merging PR #2 at `c8ac17c374e3f99025fc7742da9851374a01ec8a`. The build logs refer to the local test commit `c04a9a0233fa9c44bcad4d946135816c735480a2`. The verification used Debian 13 x86-64 with synthetic SQLite state and media. [Phase A pull request](https://github.com/nocusham/ucon-trailcam-smtp/pull/2) · [Merge commit](https://github.com/nocusham/ucon-trailcam-smtp/commit/c8ac17c374e3f99025fc7742da9851374a01ec8a)

| Check | Result and scope |
| --- | --- |
| CPython 3.13.5 and 3.14.4 | Each passed 516/516 tests, `pip check`, the development bundle check and disposable installation. Unit templates were rendered. |
| Maintenance on CPython 3.13.5 | Update, rollback, backup rotation and uninstall passed. A `SIGKILL` during program replacement left the startup interlock active. Recovery verified the previous program and preserved current SQLite receipts and media. |
| Compatibility refusal on CPython 3.13.5 | The old program rejected the new `delivery_resolutions` table during rollback preparation. Program, SQLite state and originals retained their hashes. |

The recorded bundle digests belong to the local test commit. Build a new bundle from the exact selected GitHub SHA for any later S5.6 review. The live provider checks, service-manager behavior on the current target and physical power-loss behavior are separate from these results. [Current release conditions](../RELEASE_ROADMAP.md)

## Decisions and original sources

The superseded [privileged deployment prototype](https://github.com/nocusham/ucon-trailcam-smtp/tree/c89506433d6aab9b830acf655af2a65190ed335e) used fixed installation paths and pointer-based activation. Owner review chose a freely located private installation with explicit maintenance and no automatic activation. The previous [repository layout and checkpoint record](https://github.com/nocusham/ucon-trailcam-smtp/blob/a26bb7f0296b022250a04a2179f9ab6b2fb6ee65/docs/REPOSITORY_LAYOUT.md) explains the earlier architecture and refactor. See the [original README](https://github.com/nocusham/ucon-trailcam-smtp/blob/a26bb7f0296b022250a04a2179f9ab6b2fb6ee65/README.md) and [original changelog](https://github.com/nocusham/ucon-trailcam-smtp/blob/a26bb7f0296b022250a04a2179f9ab6b2fb6ee65/CHANGELOG.md) for exact chronology and measurements.

The review brief [Phase A](PHASE_A_AUDIT_PROMPT.md) is retained for context. A later report at the same audited SHA supplies independent offline evidence summarized in the [readiness matrix](../PRODUCTION_READINESS.md). It is independent of the owner checkpoints listed above.

From any checkout with the documented refactor history, original files remain accessible under the exact baseline. The command below reads the original service record.

```sh
git show a26bb7f0296b022250a04a2179f9ab6b2fb6ee65:docs/SERVICE.md
```
