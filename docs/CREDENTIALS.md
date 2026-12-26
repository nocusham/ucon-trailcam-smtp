# Local credentials

Use private files owned by the application account. The credential loader opens a regular UTF-8 file of at most 64 KiB with file mode `0600` or `0400`. It rejects a symbolic link at the secret file itself, invalid keys, duplicate keys and malformed lines. Format each value as literal `NAME=value`. Comments occupy separate lines. The reader does not perform shell expansion, quoting or interpolation. [Public template](../config/.env.example)

| Context | Credential source |
| --- | --- |
| Installed service | The generator sets `UCON_SECRETS_FILE` to the absolute path of `config/.env`. An installed wheel has no implicit lookup path. For a manual invocation, select the private file explicitly (for example via `UCON_SECRETS_FILE` or `ucon-trailcam-smtp devices --secrets-file PATH`) or provide the required keys in the process environment. |
| Source checkout | The fallback file is the checkout-root `.env`. An explicit `UCON_SECRETS_FILE` or `--secrets-file` overrides that path. |
| Offline installed compatibility check | The selected private file is passed explicitly, with an empty environment fallback. Update preparation checks cloud credentials strictly for enabled providers and expects them in the file. |

File values override same-named environment values even when the file value is empty. Absent keys fall back to the environment where the caller permits it. A missing explicit file is an error. Use the file directly and keep it out of shell arguments, source control and shared output. The generated unit sets a path through `Environment=`. Do not use `EnvironmentFile=` for this format.

| Key | Purpose |
| --- | --- |
| `UCON_ACCOUNT` and `UCON_PASSWORD` | Required only when at least one enabled `provider = "ucon"` camera is configured (or for Ucon `history` and non-interactive `devices --provider ucon`). Checkout probes and interactive `devices` runs prompt on a terminal for missing values (`devices` writes `Ucon account:`/`Ucon password:` prompts to `stderr`). Never sent to UBox portals and never required for UBox-only configurations. |
| `UBOX_ACCOUNT` and `UBOX_PASSWORD` | Required only when at least one enabled `provider = "ubox"` camera is configured (or for non-interactive `devices --provider ubox`). Mixed configurations require both `UCON_*` and `UBOX_*`. Interactive `devices --provider ubox` runs prompt on `stderr` (`UBox account:`/`UBox password:`) when missing or empty. Never sent to Ucon portals and never used as a fallback for `UCON_*`. |
| Configured `password_env` keys | Reference a password in the selected source for camera and alert SMTP. Common template names are `SMTP_PASSWORD` and `ALERT_SMTP_PASSWORD`. |
| Legacy `SMTP_HOST`, `SMTP_FROM`, `SMTP_TO`, `SMTP_SECURITY`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD` | Settings for the standalone SMTP probe and legacy queue sender. HOST, FROM and TO are required for that sender. TLS mode defaults to STARTTLS and controls the default port. Auth pairs username and password. `SMTP_MODE` is a process-environment default for the legacy queue sender. |

The [configuration reference](CONFIGURATION.md#camera-smtp) describes the narrow public Revierwelt literal-password exception. Private SMTP passwords belong in referenced keys. Choose TLS or STARTTLS for private mail. Private backups include the credential file and can include personal device information and images. Keep backup destinations restricted and treat any exported evidence as confidential. [Backup and restore limits](../deploy/README.md#backups-and-restore)
