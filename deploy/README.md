# Deployment and maintenance

Private DL04 source builds of [`c0873ec95479`](https://github.com/nocusham/ucon-trailcam-smtp/commit/c0873ec954792557364d9f52273708dfc5b2e86b) are approved for private two-route schema-2 operation (subject to an [explicit Pillow 13.0.0 exception](../docs/RELEASE_ROADMAP.md#dl04-schema-2-production-decision)), superseding the earlier single-route [Phase G baseline](../docs/RELEASE_ROADMAP.md#phase-g-publication-and-production-decision) (`2a3ecbbbf744`); use a fresh disposable development installation for unapproved `main` changes. Never point development tooling at the protected L3 checkout or its data.

## Installation contract

Linux and Python 3.12 or later with `venv`/`pip` are required. Run installation, backup and maintenance as the unprivileged owner. Use a dedicated, private directory chosen by that owner. The default installation target is `~/ucon-trailcam-smtp`. Use an explicit new target for testing. A separately provisioned service account is optional. System packages, account provisioning and a system unit may require an administrator. [Validated targets](../docs/PRODUCTION_READINESS.md) · [Debian LXC](../docs/LXC.md)

| Path inside the installation | Role |
| --- | --- |
| `.venv/` | Installed application and its dependencies. |
| `config/config.toml`, `config/.env` | Owner-private settings and credentials. |
| `data/events.sqlite3`, `data/events.sqlite3.lock` | Queue and advisory lock once initialized. |
| `media/`, `logs/` | Managed images and opt-in file logs. |
| `backups/` | Manual backup destinations and managed update groups. |
| `artifacts/current.zip`, `install-info.json` | Retained exact program bundle and installation completion record. |

The installer creates the target and inner directories with mode `0700` and private configuration, marker and bundle files with mode `0600`. It rejects an existing target, including an empty directory. A failed install may leave a new incomplete directory. Verify the completion record and use the [configuration reference](../docs/CONFIGURATION.md) before any authorized first run.

## Private source installation

Use this procedure for a **new private DL04 installation** on Linux x86-64. Check the [queue version boundary](#dl04-migration) before updating any installation. Keep the checkout, build output and installation in separate directories outside any protected installation.

Start at the root of a clean, trusted Git checkout of [this repository](https://github.com/nocusham/ucon-trailcam-smtp) at the revision you intend to run. Check the full commit against the version you reviewed. Use Bash, Git, tar, sha256sum and a Python 3.12 or newer interpreter with `venv` and `pip`. Package downloads need network access. If KCP has no compatible wheel, install a C compiler and the matching Python development headers first. See the [tested combinations](../docs/development/DEPENDENCY_REVIEW.md#artifacts-and-advisory-checks).

The example uses `python3` on your path. Set `REF_PY` to a different absolute interpreter path if needed. Choose a new installation path before running the block.

```bash
(
    set -euo pipefail
    umask 077
    REF_PY="$(command -v python3)"
    COMMIT="$(git rev-parse --verify 'HEAD^{commit}')"
    INSTALL="$HOME/ucon-dl04"
    if [[ -e "$INSTALL" || -L "$INSTALL" ]]; then
        echo 'Choose an unused installation path.' >&2
        exit 1
    fi
    BUILD="$(mktemp -d "$HOME/ucon-build.XXXXXXXX")"
    BUNDLE="$BUILD/application.zip"
    SHA256="$(bash deploy/build-local.sh "$REF_PY" "$BUNDLE")"
    printf 'Commit %s\nZIP %s\nSHA-256 %s\n' "$COMMIT" "$BUNDLE" "$SHA256"
    PYTHON="$REF_PY" bash install.sh --bundle "$BUNDLE" --commit "$COMMIT" \
        --sha256 "$SHA256" --directory "$INSTALL"
    "$REF_PY" -EsB -m deploy.program_backup inspect-fresh --directory "$INSTALL"
)
```

The [builder](build-local.sh) exports committed `HEAD`, builds in a temporary environment and checks the wheel and ZIP. Uncommitted files stay out. It refuses to overwrite a file or symlink. Progress goes to standard error. Only the digest of the newly built ZIP goes to standard output. Save that value with the commit and the private archive. A new build can have a different digest.

Installation creates a separate virtual environment, installs the pinned runtime dependencies and retains the exact ZIP in `artifacts/current.zip`. The final check inspects the fresh installation before you edit the [configuration](../docs/CONFIGURATION.md) and [credentials](../docs/CREDENTIALS.md). The worker stays stopped. The installation makes no camera or account requests and sends no email. Keep the matching checkout for maintenance.

## Development bundle

The wheel contains the runtime and project metadata. The development ZIP contains the wheel, project license, changelog, public templates, selected helpers and requirements, plus `manifest.json`. Its README is sourced from `deploy/RELEASE_README.md`. The ZIP contains no dependency wheels, private state or credentials. Python requirements and reference pins live in [pyproject.toml](../pyproject.toml), [requirements.txt](../requirements.txt) and [deployment requirements](requirements-reference.txt). [Build tools](requirements-build.txt)

Use the matching trusted checkout. The builder operates on a committed source export and the corresponding built wheel. Verify the commit, ZIP allowlist and per-file digests. Installation also requires the full SHA-256 from the trusted local build or an independently trusted channel. Calculating a new digest from an unfamiliar ZIP cannot establish trust. These checks establish consistency with trusted inputs. They provide no signature or publication provenance. The installer builds the virtual environment at its final path and fetches the pinned dependencies. A later rollback rebuild can also need those dependencies. The reference pins are version constraints and do not provide a hash-locked, offline artifact set.

For disposable verification, run these checks from a separate checkout with an absolute Python path containing `venv` support. They use temporary data and public package dependencies. The checks remove their own test installations on success.

```sh
REF_PY=/absolute/path/to/python3
bash deploy/check-package.sh "$REF_PY"
bash deploy/check-install.sh "$REF_PY"
```

For commit-bound dependency evidence, pass a fresh absolute JSON output path as the second argument to `check-package.sh`. This mode reinstalls the pinned build tools in a disposable environment so the report includes the pip artifact even when the version already matches. It resolves the checkout recorder separately with a dry run. The recorder stays outside the worker environment. While upstream advisory `GHSA-rr9w-vmjp-9cg9` remains open against pinned `Pillow==13.0.0` (tracked in [#74](https://github.com/nocusham/ucon-trailcam-smtp/issues/74) until `Pillow 13.1.0`), run `bash deploy/check-package.sh "$REF_PY"` without the optional second report argument for offline verification gates.

The report includes the development ZIP digest, interpreter and platform, package URLs and SHA-256 values, native wheel build evidence and OSV results. Review `packages`, `native.isolated_inputs` and `capture_inputs`. Isolated build dependencies come from pip's verbose log and have version evidence only. A returned advisory in any group makes the check exit unsuccessfully after writing the report. An incomplete build or query can fail before the report exists. [Artifact hashes, notices and review limits](../docs/development/DEPENDENCY_REVIEW.md)

To install a previously verified local bundle, use its original commit and digest from the matching trusted checkout.

```sh
bash install.sh --bundle "$BUNDLE" --commit "$COMMIT" --sha256 "$SHA256" \
  --directory "$INSTALL"
```

`BUNDLE` is the matching local development ZIP, `COMMIT` the whole 40-character source SHA, `SHA256` its trusted lowercase outer digest and `INSTALL` a fresh absolute target under an existing parent. The wrappers accept `PYTHON` as the maintenance interpreter override. Keep that interpreter outside the installation for subsequent maintenance.

## Execution and systemd

The [service guide](../docs/SERVICE.md) covers foreground operation and the installed CLI. In the checkout, render a unit after validating a finished installation. Rendering prints unit text and makes no changes to systemd. The examples show rendering only.

```sh
python3 -m deploy.systemd_unit --directory "$INSTALL" --mode user
python3 -m deploy.systemd_unit --directory "$INSTALL" --mode system \
  --user "$SERVICE_USER"
```

The user variant uses the current account and `default.target`. The system variant requires an existing named non-root owner and uses `multi-user.target`. `--interval` defaults to 60 seconds and accepts 10–900. Relay, image SMTP and alarm SMTP are individually enabled in the rendered unit only through `--download`, `--send` and `--send-alerts`. A running worker still polls enabled providers without those flags. Both units use explicit absolute paths, `UMask=0077`, `NoNewPrivileges=true` and journal output. The renderer declares a 60-second failure restart, SIGINT stop and a 90-second stop timeout.

Installing or enabling a unit and setting lingering are separate administrative operations. Lingering allows the user manager to run without an interactive login. Starting an enabled camera worker requires the applicable approval. Before maintenance, stop all writers and ensure the worker stays stopped, including possible automatic activation after reboot. [LXC and lingering evidence](../docs/LXC.md)

## Backups and restore

Use a fresh dedicated backup destination under a private parent. Stop runtime and other writers first. Installed backup requires an initialized queue, an existing lock, private files and the exact supported schema. The lock coordinates cooperating writers. A fresh installation has no queue/lock until initialization. Use a different authorized offline path or defer this maintenance when these prerequisites are absent.

| Operation | CLI and scope |
| --- | --- |
| Full state backup | `python3 -m deploy.state_backup create-installation --directory "$INSTALL" --destination "$BACKUP"`. Includes config, credentials, standalone SQLite snapshot and the media tree. |
| Partial state backup | Append `--without-media`. Creation still verifies referenced source images while locked. The result contains no original images. |
| Verify | `python3 -m deploy.state_backup verify --backup "$BACKUP"`. Add `--allow-without-media` for explicit partial verification. |
| Inert full-restore rehearsal | `python3 -m deploy.state_backup rehearse --backup "$BACKUP" --destination "$REHEARSAL"`. Copies only the full verified DB and media into a separate destination, with an inactive database name. |
| Program backup | `python3 -m deploy.program_backup save --directory "$INSTALL" --destination "$PROGRAM_BACKUP"`. Copies the retained program bundle and its metadata. `python3 -m deploy.program_backup verify --backup "$PROGRAM_BACKUP"` validates the result. |

State backups exclude the venv, logs, program artifact and external historical exports. Both formats contain secrets. Protect them as private data. A same-disk copy cannot cover disk loss. Full restore remains a rehearsal, with original absolute media references and no activation or overwrite procedure. Partial backups cannot restore originals. A dedicated media root or external backup location may be its own mount. Media cleanup and backup reject nested mounts, including bind mounts on the same filesystem. Purge still requires an installation tree without embedded mounts.

## DL04 migration

**Use a new queue for schema 4 (`user_version = 4`).** Runtime and maintenance reject schema 1, 2 and 3 queues (versions 0, 2 and 3) without modifying them. There is no migration tool. Preserve the previous installation, configuration, media and database together. Resolve uncertain mail with the matching program. Use a separate directory for the new installation and stop earlier workers before using the same accounts. A new queue has no evidence of earlier deliveries. Overlapping historical requests can duplicate mail.

Set `provider`, `reader = "native"`, the verified camera time zone and named SMTP routes for each enabled camera. For automatic UBox delivery, make system FFmpeg available to the worker and check [video processing settings](../docs/CONFIGURATION.md#video-to-jpeg-fallback). Backups validate the UBox camera key, scan timestamps, burst flag and retry counters in addition to the route evidence.

For later compatible schema-4 updates, verify the private configuration with the candidate checkout and an interpreter containing its dependencies. This offline check makes no provider request and validates cloud credentials strictly for enabled providers (`UCON_*` for enabled `ucon` cameras, `UBOX_*` for enabled `ubox` cameras, both for mixed configurations, with no environment fallback).

```sh
PYTHONPATH="$PWD/src" "$INSTALL/.venv/bin/python" -B deploy/config_compatibility.py \
  --config "$INSTALL/config/config.toml" --secrets "$INSTALL/config/.env"
```

Full and partial backups check the complete version-3 catalog (including canonical `{provider}:{uid}` route bindings and `CHECK` constraints), foreign keys, saved plans, mailbox bindings, group membership, receipts, timestamps, aggregate state and deletion journal. Both require intact source originals under the queue lock during creation. A partial backup omits media and cannot restore originals. Unresolved automatic groups and size holds require their originals. An unresolved historical group prevents verification because the private export is external. Finish interrupted cleanup before backup. After verified cleanup and receipt retirement, `partial` and `expired` can have no download row. A binding can outlive every event that referred to it.

## Update and software rollback

Use a matching trusted source checkout and a maintenance interpreter outside `INSTALL`. Stop all writers and concurrent maintenance. Save and verify an appropriate backup before starting.

| Operation | CLI | Effect |
| --- | --- | --- |
| Prepare | `bash update.sh --directory "$INSTALL" --bundle "$BUNDLE" --commit "$COMMIT" --sha256 "$SHA256" --destination "$GROUP"` | Creates a fresh `backups/update-NAME` group with a program and state backup and a staged candidate. Verifies config and schema. Add `--without-media` for the explicitly partial state format. |
| Apply | `bash update.sh --apply --directory "$INSTALL" --prepared "$GROUP"` | Rechecks input, locks the queue and takes a fresh state backup. Rebuilds the program at its permanent path and verifies activation prerequisites. |
| Rollback | `bash update.sh --rollback --directory "$INSTALL" --source "$GROUP" --destination "$NEW_GROUP"` | Rebuilds the previous verified program from the currently applied update group. Uses a new `update-NAME` group and rechecks the older code against current state. Optional `--without-media` controls the new backup. |
| Recover | `bash update.sh --recover --directory "$INSTALL" --prepared "$GROUP"` | Verifies the interrupted exchange, reinstates its saved previous program and checks the current SQLite and originals before allowing subsequent starts. For interrupted rollback, use the rollback's newly prepared group. |

`--apply`, `--rollback` and `--recover` select the wrapper mode and must come first. Program rollback retains the latest database, configuration, media and automatic/historical SMTP receipts. Restoring an older queue can lose acceptance evidence and risk repeat messages.

Preparation and apply both check the selected program against a fresh snapshot before the first active program path changes. The same guard applies to rollback. The candidate must support the saved schema, the current configuration and existing recipient bindings. The update test rejects the final schema-3 program (`ff188a57c96d`) against schema-4 state before activation. Keep the queue for diagnosis and select a compatible, verified program for recovery. [Compatibility test](../docs/development/TEST_EVIDENCE.md#phase-a-offline-remediation)

### Before first start

Verify a completed, unused installation with `python3 -m deploy.program_backup inspect-fresh --directory "$INSTALL"`. Its marker and retained bundle must agree and its data, media, log and backup directories must be empty. A lone queue lock or missing completion marker requires inspection. Install the new reviewed bundle into a fresh sibling directory using `install.sh`, then verify that new target the same way. Review any intended configuration separately and retain the original installation while reviewing the new one. Use the normal verified backup and update workflow for initialized installations.

After successful apply or rollback, rotation keeps the current verified completed group and two further most recent verified groups. Manual, unverified, incomplete or altered groups are outside the automatic limit and are preserved. Rotation failure can leave extra groups and does not revert a successful update. Independently retained program bundles still depend on compatible runtime dependencies when rebuilt.

## Interrupted maintenance and recovery

Apply and rollback publish a startup interlock under the installation root before moving any program path. Rendered User systemd and system units check it independently of the venv. The foreground worker checks it before opening the queue, then rechecks under the queue lock. Replace previously rendered units with ones that include the maintenance conditions before the first guarded update. Use a foreground entry point that includes the guard for this workflow.

For handled exceptions, apply attempts to restore original program paths. If the interlock remains, identify the `update-NAME` group from `.maintenance-in-progress` and run the recovery command with all workers stopped and an interpreter outside the installation. Recovery verifies the saved previous bundle, current SQLite and media, and the reinstated venv. It clears the interlock after checks succeed and retains the current configuration, database and SMTP receipts. It can be repeated after a recoverable interruption. A power loss can still damage or lose files in the venv or the underlying filesystem. Keep an installation with a failed recovery inactive and retain its update group for inspection. [Open release conditions](../docs/RELEASE_ROADMAP.md#phase-a-findings)

## Uninstall

Stop all writers, disable any installed unit and run outside the target with an external maintenance interpreter. Verify a usable external backup when retaining access to state is required. The CLI previews by default.

| Operation | CLI | Effect |
| --- | --- | --- |
| Preview | `bash uninstall.sh --directory "$INSTALL"` | Lists the keep-data plan. Append `--purge` to inspect complete removal. |
| Keep-data uninstall | `bash uninstall.sh --directory "$INSTALL" --execute` | Removes the venv and archives installation metadata. Retains config, credentials, queue, media, logs, backups and program artifacts. |
| Purge | `bash uninstall.sh --directory "$INSTALL" --purge --execute --confirm-directory "$INSTALL"` | Requires exact canonical absolute target confirmation and deletes the dedicated installation, including internal backups and credentials. |

Purge checks the eligible tree and moves it through a sibling quarantine before recursive deletion. It can also follow a completed keep-data uninstall. Existing external units, other files and their administrative cleanup remain separate. Keep an interrupted removal or quarantine for inspection and verify the relevant evidence before further maintenance. [Historical lifecycle checks](../docs/development/TEST_EVIDENCE.md#technical-acceptance-s1-s55)
