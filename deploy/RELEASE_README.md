# Ucon Trailcam SMTP development bundle

> **Development use.** The release roadmap records the tested S5.6 candidate and production approval status.

This private development ZIP was built locally for DL04 use on Linux x86-64. It contains the project wheel, public config and credential templates, selected offline check helpers, pinned reference versions, the project license and a payload manifest. Dependencies are installed separately. The internal DL04 reader needs no camera SDK. The dependency review covers private source builds. Public distribution and production activation require separate approval.

Before upgrading, confirm `reader = "native"` and the actual `camera_timezone` in each enabled `[cameras.download]` table. The previous implicit reader and explicit SDK profiles require manual migration. Follow the offline checks in `deploy/README.md` in the matching checkout. Roll back the program with the current database, receipts and media. Rebuilding the previous bundle can require its older dependencies.

Use the trusted source checkout matching the full `source_commit` in `manifest.json`. Use the digest printed by the trusted local build or an independently trusted copy of that digest, and verify the manifest with the matching checkout before extraction or installation. The manifest checks file integrity. It does not establish code provenance.

From the matching checkout, the installer accepts `bash install.sh --bundle "$BUNDLE" --commit "$COMMIT" --sha256 "$SHA256" --directory "$INSTALL"`. Use a new private target as an unprivileged owner. Installation and the remaining maintenance entry points reside in that source checkout. Successful installation leaves inert local state and creates private templates under `config/config.toml` and `config/.env`.

The historical technical acceptance covers Ubuntu/Python 3.14.4 and Debian 13/Python 3.13.5 within its recorded scopes. The matching checkout provides `inspect-fresh` for completed unused installations and `update.sh --recover` for an interrupted program exchange. The offline `resolve` command inspects automatic and historical SMTP attempts by Message-ID.

Open `deploy/README.md` and `docs/RELEASE_ROADMAP.md` in the matching trusted source checkout for commands and approval status. [Project repository](https://github.com/nocusham/ucon-trailcam-smtp)
