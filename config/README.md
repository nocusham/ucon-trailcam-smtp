# Public configuration templates

| Template | Installed private path | Usual checkout path |
| --- | --- | --- |
| [config.example.toml](config.example.toml) | `config/config.toml` | `config.local.toml` |
| [.env.example](.env.example) | `config/.env` | `.env` |

The development installer creates the installed pair for a fresh target. Edit private copies as the application owner. Replace example UIDs, addresses and password references before use. Keep existing private files when updating, and protect the secret file according to the [credential rules](../docs/CREDENTIALS.md).

The template keeps clean, uncommented TOML blocks at the top above a `# Reference: Configuration Options` appendix at the bottom. It contains compact global sections plus three camera examples: an enabled single-route Ucon starter (`ucon-camera-1`), a disabled dual-route Ucon example (`ucon-camera-2`, private STARTTLS archive plus Revierwelt footer), and a disabled dual-route UBox example (`ubox-camera-1`) with `[cameras.video_jpeg]` defaults. Edit private copies as the application owner, and keep `enabled = false` until placeholders are replaced. The example disables alert mail. Retention is enabled by default, and the normal worker can prune telemetry even without image sending. The [configuration reference](../docs/CONFIGURATION.md) describes parser behavior and how CLI options override the examples.
