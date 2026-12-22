# Public configuration templates

| Template | Installed private path | Usual checkout path |
| --- | --- | --- |
| [config.example.toml](config.example.toml) | `config/config.toml` | `config.local.toml` |
| [.env.example](.env.example) | `config/.env` | `.env` |

The development installer creates the installed pair for a fresh target. Edit private copies as the application owner. Replace example UIDs, addresses and password references before use. Keep existing private files when updating, and protect the secret file according to the [credential rules](../docs/CREDENTIALS.md).

The template enables one named archive route. A commented second block shows an optional Revierwelt footer. Configure only private copies. The example disables alert mail. Retention is enabled by default, and the normal worker can prune telemetry even without image sending. The [configuration reference](../docs/CONFIGURATION.md) describes parser behavior and how CLI options override the examples.
