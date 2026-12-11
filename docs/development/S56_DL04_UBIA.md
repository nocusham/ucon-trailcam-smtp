# S5.6 · DL04-Kurztest

Der Test verfolgt ein durch Bewegung ausgelöstes DL04-Original bis zum TLS-Testpostfach. Ein zweiter Start mit derselben Queue prüft, ob der Dienst das Bild erneut sendet.

## Vorbereitung

Installiere das geprüfte Entwicklungs-ZIP auf einem separaten Linux-Testsystem, vorzugsweise Ubuntu, und notiere Quell-SHA und ZIP-SHA-256. Verwende eine frische Installation mit leerer Queue. In `config/config.toml` ist genau eine DL04 im Fotomodus eingetragen. Stelle ihre SMTP-Route auf `mode = "single"`, `limit = 1`, `security = "tls"` und das freigegebene Testpostfach ein. Setze `[retention]` auf `enabled = false`. Hinterlege Ucon- und SMTP-Zugangsdaten in der privaten `config/.env`. Während des Tests läuft genau ein Worker für diese Kamera. [Installation](../../deploy/README.md#development-bundle) · [Konfiguration](../CONFIGURATION.md#camera-smtp) · [Zugangsdaten](../CREDENTIALS.md)

Lege in einer Bash-Sitzung den Installationspfad fest. `queue` zeigt Aufnahmezeit in UTC, Zustand und JPEG-Hash. `delivery` zeigt nach dem Versand Message-ID, Annahmezeit und den letzten SMTP-Versuch.

```sh
umask 077
cd /absoluter/pfad/zur/testinstallation || exit
db="$PWD/data/events.sqlite3"
worker() {
  env -i PATH=/usr/bin:/bin LANG=C.UTF-8 "UCON_SECRETS_FILE=$PWD/config/.env" \
    timeout --signal=INT --kill-after=30s 5m "$PWD/.venv/bin/ucon-trailcam-smtp" \
    --config "$PWD/config/config.toml" --queue-db "$db" \
    --output-dir "$PWD/media" --interval 30 "$@"
}
queue() {
  "$PWD/.venv/bin/python" -I -m sqlite3 "$db" "
    SELECT datetime(e.et_utc, 'unixepoch'), e.state, d.sha256
    FROM events e
    LEFT JOIN downloads d USING (camera_uid, itemid)
    ORDER BY e.et_utc;"
}
delivery() {
  "$PWD/.venv/bin/python" -I -m sqlite3 "$db" \
    'SELECT message_id, accepted_utc, (SELECT last_attempt_ns FROM smtp_pacing WHERE id = 1) FROM deliveries;'
}
```

## Ein Foto prüfen

1. Führe `worker --cycles 1` aus. Löse nach der erfolgreichen Baseline eine Aufnahme aus und halte ihre Aufnahmezeit fest.
2. Führe `worker --download --batch-limit 1 --cycles 6` aus und prüfe `queue`. Genau das ausgelöste Bild muss als `downloaded` mit JPEG-Hash vorliegen. Eine fehlende Tabelle `downloads` bedeutet, dass noch kein Download registriert wurde. Kläre einen fehlenden oder zusätzlichen Eintrag vor dem Versand.
3. Führe `worker --send --cycles 1` aus. `queue` muss dasselbe Bild als `sent` zeigen, und `delivery` muss genau einen angenommenen Versuch mit Message-ID zeigen. Speichere den JPEG-Anhang aus dem Testpostfach und vergleiche seinen SHA-256 (`sha256sum`) mit dem Download-Receipt.
4. Führe nach Ablauf des konfigurierten SMTP-Mindestabstands erneut `worker --send --cycles 1` aus. Die Ausgaben von `queue` und `delivery` müssen gleich bleiben. Im Testpostfach bleibt es bei der einen Nachricht.

Halte Kandidat, Aufnahmezeit, Ausgang der Postfachprüfung und Ergebnis des Wiederanlaufs fest. Kläre bei einem Fehler die betroffene Stufe anhand der Ausgabe und der Queue. Bei unklarer SMTP-Annahme nutze den [Resolver](../SERVICE.md#historical-delivery-and-resolution), bevor ein erneuter Versand erwogen wird.

## Offline-Nachweise

`tests/s56_installed_check.py` prüft diesen Ablauf mit einem synthetischen JPEG und simulierten UBIA-, Relay- und SMTP-Diensten in einer frischen Wegwerfinstallation. `tests.test_grouped_dispatch` prüft den Gruppenversand und die Aufteilung nach Nachrichtengröße. `tests.test_s56_ubia` prüft die Auswertung von Cloud-Antworten, einschließlich Fotoeinträgen mit fehlender oder ungültiger Aufnahmezeit.

Bei einer separaten UBIA-Diagnose erfasst `cloud_intake --evidence` je Abfrage das Zeitfenster und den Cursor. Eine Antwort mit zurückgewiesenen Metadaten kann gültige Treffer belegen. Ein Negativbefund für ein fehlendes Foto setzt eine erfolgreiche Abfrage nach dessen 15-Minuten-Frist voraus, deren Zeitfenster die Referenz samt Toleranz abdeckt.
