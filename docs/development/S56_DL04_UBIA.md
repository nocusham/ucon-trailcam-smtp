# S5.6 · UBIA-Ereignisprüfung der DEATTI DL04

Diese Prüfung gehört zu A-005 in Phase F. Die Beobachtungsfrist endet für jedes unabhängig bestätigte Foto bei `T + 15 min`. Der Intake berechnet sein Fenster getrennt davon aus Queue-Start, Cursor, 15 Minuten Überlapp, Altersgrenze und maximalem Cursor-Schritt. Für ein fehlendes Foto zählt eine erfolgreiche Ereignislistenabfrage, die ab seiner Frist beginnt und das gesamte Zuordnungsintervall `[T − Toleranz, T + Toleranz]` einschließt. Ein Befund gilt für das jeweilige Referenzfoto im beobachteten Testfenster. [Roadmap](../RELEASE_ROADMAP.md#phase-a-findings) · [Intake](../../src/ucon_trailcam_smtp/cloud_intake.py)

## Vorbereitung

Vor einem Live-Lauf müssen Testsystem, DL04, Konto und UTC-Zeitraum separat freigegeben sein. Die Cloud-Stufe kontaktiert UBIA, einschließlich der Anmeldung und Geräteauswahl bei der Baseline. `cloud_intake.py` begrenzt diese Stufe auf Anmeldung, Gerätesuche, Ereignisse und lokale Telemetrie. Der Cloud-Aufruf verwendet eine neue private Queue und genau ein aktiviertes DL04-Profil mit neutralem Namen. Alle Stufen laufen nacheinander mit derselben Queue und demselben Stream. Prüfe vorab den vollständigen SHA des separaten Checkouts, die freigegebene Konfiguration und den Zustand des Testsystems. Ein Worker oder eine Diagnose desselben Streams muss vor Beginn beendet sein. [Freigaberahmen](../RELEASE_ROADMAP.md#l3-and-s56-evidence) · [Worker-Schnittstelle](../SERVICE.md#worker-interface)

Lege für E1–E4 vorab neutrale Aliasnamen und einen unabhängigen Fotobeleg fest, etwa das zugehörige JPEG auf der lokalen SD-Karte mit eindeutiger Markierung. Vergleiche die UTC-Uhr des Testsystems mit seiner Zeitquelle. Prüfe die Kamerazeit über ihren dokumentierten Zeitzonenbezug und einen unabhängigen Zeitvergleich. Halte den gemessenen Versatz, die Auflösung und den verbleibenden Fehler fest. Erfasse pro tatsächlicher Auslösung `T` in UTC, die daraus begründete Zuordnungstoleranz und den neutralen Verweis auf den unabhängigen Fotobeleg. Ein Auslöseversuch allein bildet noch keine Fotoreferenz. Bewahre Konfiguration, Zuordnung der echten IDs und Fotobelege privat auf.

## Zeitplan und Budget

`B` ist der freigegebene Baseline-Termin. Die UTC-Spalte dient als durchgerechnetes Beispiel. Vorgesehen sind Auslösungen höchstens zehn Sekunden vor oder nach dem Ziel und eine gemessene Zuordnungstoleranz von höchstens fünf Sekunden. Miss tatsächliche Zeiten und prüfe vor der Schlussabfrage die individuellen Fristen und die Abdeckung neu, wenn eine Annahme abweicht. Die Baseline muss spätestens vor der unteren Zuordnungsgrenze von E1 abgeschlossen sein.

| Slot | Abstand zu B | Beispiel in UTC bei B = 09:00 | Frist oder Bedingung | Cloud-Zyklen |
| --- | ---: | --- | --- | ---: |
| Baseline | 00:00 | 09:00:00Z | Neue Queue vor E1 initialisieren | 1 |
| E1 · P1 | 02:00 · 03:00 | 09:02:00Z · 09:03:00Z | E1-Frist 09:17:00Z | 1 |
| E2 · P2 | 04:00 · 05:00 | 09:04:00Z · 09:05:00Z | E2-Frist 09:19:00Z | 1 |
| E3 · P3 | 06:00 · 07:00 | 09:06:00Z · 09:07:00Z | E3-Frist 09:21:00Z | 1 |
| E4 · P4 | 08:00 · 09:00 | 09:08:00Z · 09:09:00Z | E4-Frist 09:23:00Z | 1 |
| P5 | 13:00 | 09:13:00Z | Letzter regulärer Poll vor der Schlussabfrage | 1 |
| C | 23:30 | 09:23:30Z | Gemeinsame Schlussabfrage für noch fehlende Fotos | 0–1 |
| R | 32:00 | 09:32:00Z | Reserve für noch offene Schlussbelege, wenn `next_due` erreicht und das Fenster passend ist | 0–1 |
| D123 | 34:00 | 09:34:00Z | E1–E3 als Originale herunterladen | 0–1 |
| S123a | 36:30 | 09:36:30Z | Erster gruppierter Sendelauf | 0–1 |
| S123b | 38:40 | 09:38:40Z | Nur für den erwarteten offenen Rest nach Prüfung der Receipts und Fälligkeit | 0–1 |
| D4 | 40:30 | 09:40:30Z | Neuer Worker-Prozess für das noch offene Original E4 | 0–1 |
| S4 | 42:20 | 09:42:20Z | Separater Sendelauf für E4 | 0–1 |
| W | 43:40 | 09:43:40Z | Erneuter Worker-Start zur Prüfung auf Wiederholung | 0–1 |
| Ende | 45:00 | 09:45:00Z | Verbindliches Ende des Fensters | 0 |

Die Baseline, fünf reguläre Polls und beide Schlussmöglichkeiten ergeben höchstens acht Cloud-Zyklen. Die späteren Worker-Aufrufe ergeben höchstens sechs weitere. Damit belegt der Plan höchstens **14 von 20 Zyklen in 45 Minuten**, inklusive zurückgestellter oder fehlgeschlagener Aufrufe. Jeder Worker-Aufruf zählt einmal, auch wenn er keine Ereignisliste erhält. Mehrere HTTP-Anfragen pro Zyklus und mehrere SMTP-Versuche pro Worker-Zyklus sind möglich. Plane an der Stelle der Tabelle keine zusätzlichen `history`- oder Probe-Aufrufe ein.

Der P5-Prozess startet bis `B + 13:10` und ist auf 65 Sekunden plus fünf Sekunden Nachlauf begrenzt. Selbst `last_end = B + 14:20` lässt `last_end − 15 min` vor der frühesten möglichen unteren Fotogrenze (`B + 01:45`). Der Baseline-Start begrenzt das Fenster von unten. Die späteste Frist liegt bei `B + 23:10`. Bei `--interval 30` beträgt der Cloud-Backoff höchstens acht Minuten ab dem protokollierten Zykluszeitpunkt. Ein bei C bis `B + 23:40` gestarteter fehlgeschlagener Zyklus kann damit bis `B + 31:40` zurückgestellt sein. Prüfe `next_due` tatsächlich. Der Cursor bleibt bei einem Intake-Fehler unter den dafür vorgesehenen Bedingungen stehen, sodass R das Fenster weiterhin abdecken kann. Ein erfolgreiches C kann das Fenster für R bereits weiterschieben. Verwende dann den vorhandenen Beleg für C und prüfe R nur für weiterhin offene, noch abdeckbare Referenzen.

Wenn ein Abbruch, eine Anmeldungssperre, ein Retry, fehlende Originale, SMTP-Ungewissheit oder unzureichende Zeit die späteren Schritte verhindert, beende den Ablauf innerhalb der Grenzen. Als Aufteilung zur gesonderten Freigabe bietet sich ein Cloud-Fenster für Baseline bis R und ein zweites Fenster für die noch ausstehenden Download-, Versand- und Wiederanlauf-Schritte mit derselben isolierten Queue an. Ein verlorener Schlussbeleg benötigt gegebenenfalls einen neuen Foto-Durchgang mit neuer Queue und eigener Freigabe.

## Kopierbare Befehle

Vorbereitung im Repository-Checkout mit Bash, GNU `date`, GNU `timeout`, `flock` und Python 3.12 oder neuer. Setze `B_UTC` und `CONF` auf die freigegebenen Werte. `date` und ein verfügbarer Zeitstatus des Testsystems helfen beim Uhrvergleich. Der private Zielpfad wird lokal erzeugt. Die folgenden Funktionsdefinitionen starten keinen Worker.

```bash
git rev-parse HEAD
git status --short
date -u +%FT%TZ
timedatectl show -p NTPSynchronized --value

umask 077
PYTHON=python3
B_UTC='YYYY-MM-DDTHH:MM:SSZ'
CONF='/absoluter/pfad/zur/freigegebenen-testkonfiguration.toml'
B=$(date -u -d "$B_UTC" +%s)
RUN=$(mktemp -d)
DB="$RUN/events.sqlite3"
MEDIA="$RUN/media"

utc_at() { date -u -d "@$((B + $1))" +%FT%TZ; }
run_slot() (
    label=$1 offset=$2 max_seconds=$3
    shift 3
    target=$((B + offset))
    latest=$((target + 10))
    exec 9> "$RUN/operator.lock"
    flock -n 9 || exit 1
    if (( offset == 0 )); then
        [[ ! -e "$DB" ]] || exit 1
    else
        due=$("$PYTHON" - "$DB" <<'PY'
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

with closing(sqlite3.connect(Path(sys.argv[1]).resolve().as_uri() + '?mode=ro', uri=True)) as db:
    if db.execute("SELECT 1 FROM health_incidents WHERE category='login' AND scope='ucon' "
                  "AND blocked=1 AND recovered_at IS NULL").fetchone():
        sys.exit('Cloud-Login blockiert')
    print(db.execute('SELECT next_due FROM cloud_runtime WHERE id=1').fetchone()[0])
PY
        ) || exit 1
        if (( due > target )); then target=$due; fi
    fi
    if (( target > latest )); then
        echo 'Cloud-Backoff reicht über den Slot hinaus' >&2
        exit 1
    fi
    now=$(date -u +%s)
    if (( now < target )); then sleep "$((target - now))" || exit 1; fi
    now=$(date -u +%s)
    if (( now < target || now > latest )); then
        echo 'Außerhalb des vorgesehenen Zeitfensters' >&2
        exit 1
    fi
    remaining=$((B + 2700 - now - 5))
    (( remaining > 0 )) || exit 1
    if (( max_seconds > remaining )); then max_seconds=$remaining; fi
    set -o noclobber
    timeout --signal=INT --kill-after=5s "${max_seconds}s" "$@" > "$RUN/$label.log" 2>&1
)
cloud() {
    run_slot "$1.cloud" "$2" "$3" "$PYTHON" cloud_intake.py \
        --config "$CONF" --queue-db "$DB" --cycles 1 --interval 30 --evidence
}
worker() {
    local label=$1 offset=$2 max_seconds=$3
    shift 3
    run_slot "$label.worker" "$offset" "$max_seconds" "$PYTHON" trailcam_service.py \
        --config "$CONF" --queue-db "$DB" --output-dir "$MEDIA" --cycles 1 --interval 30 "$@"
}
for seconds in 0 120 180 240 300 360 420 480 540 780 1410 1920 2040 2190 2320 2430 2540 2620 2700; do
    utc_at "$seconds"
done
```

Führe jede Live-Zeile einzeln nach Freigabe und Prüfung der Bedingung der Tabelle aus. Starte die Baseline am Slot und kontrolliere das Queue-Startdatum vor E1. `baseline` kennzeichnet einen Zyklus ohne verstrichene Zeit. Falls beim Start bereits eine Sekunde vergangen ist, weist der Beleg eine echte Ereignislistenabfrage aus. Für C/R prüfe die fehlenden Referenzen, deren Fristen und `begin = max(start_utc, last_end − 900, Altersgrenze)`. Übernimm `last_end` und `next_due` aus der laufenden Testqueue. Bei einer Abweichung kann der Cursor ausschließlich durch den regulären Intake fortschreiten.

```bash
cloud 00-Baseline 0 45
# E1 in UTC markieren und bestätigen
cloud 01-P1 180 45
# E2 in UTC markieren und bestätigen
cloud 02-P2 300 45
# E3 in UTC markieren und bestätigen
cloud 03-P3 420 45
# E4 in UTC markieren und bestätigen
cloud 04-P4 540 45
cloud 05-P5 780 65
# C bei fehlendem Treffer und erreichter Frist
cloud 06-C 1410 75
# R nur bei noch offenem und zeitlich abdeckbarem Schlussbeleg
cloud 07-R 1920 75
```

Lege `$RUN/references.json` als JSON-Array an. Verwende pro Alias die tatsächliche Aufnahmezeit, die geprüfte Toleranz und einen neutralen Verweis auf den lokalen Beleg, beispielsweise `"beleg-e1"`. Mit `"confirmation": null` bleibt ein Versuch ohne unabhängigen Nachweis offen. Bei unbekannter Aufnahmezeit verwende `"taken_utc": null`. Die Zeitwerte im folgenden Schema stammen aus dem Beispielplan.

```json
[
  {"alias":"E1","taken_utc":"2026-12-10T09:02:00Z","tolerance_seconds":5,"confirmation":null},
  {"alias":"E2","taken_utc":"2026-12-10T09:04:00Z","tolerance_seconds":5,"confirmation":null},
  {"alias":"E3","taken_utc":"2026-12-10T09:06:00Z","tolerance_seconds":5,"confirmation":null},
  {"alias":"E4","taken_utc":"2026-12-10T09:08:00Z","tolerance_seconds":5,"confirmation":null}
]
```

```bash
"$PYTHON" -m tools.s56_ubia --references "$RUN/references.json" "$RUN"/*.cloud.log > "$RUN/evaluation.json"
cat "$RUN/evaluation.json"
```

Die `Cloud evidence`-Zeilen enthalten Zyklus-, Request- und Abschlusszeit, effektives `begin/end`, Status, Intake-Zähler und Cursor- sowie Backoff-Zustand davor und danach. Sie verwenden Unix-Sekunden in UTC. `Q…` bezeichnet die Queue-Zeile der passenden Cloud-Ereignis-ID und bleibt in dieser Queue über alle Polls stabil. Die echte ID verbleibt in der privaten SQLite-Datei. Der Evaluator meldet `observed` mit erster beobachteter Sichtbarkeit beim Abschluss des erfolgreichen Polls. Der Veröffentlichungszeitpunkt bleibt unbekannt. `not_observed` erfordert einen erfolgreichen abdeckenden Request nach der individuellen Frist. `open` enthält den Grund und bei vorhandener Schlussabfrage deren Status oder Grenzen. Mehrere IDs im selben Referenzintervall oder eine ID in mehreren Referenzintervallen bleiben offen. Wiederbeobachtung derselben ID wird über mehrere erfolgreiche Polls und genau eine zugehörige Zeile belegt. Fehlende oder unterbrochene Logs prüfst du vor einer Auswertung anhand der lokalen Zustandsbelege.

Die späteren Slots setzen eine separat freigegebene Ausführung, vier eindeutige Treffer und eine Queue mit genau den vorgesehenen Ereignissen voraus. Verwende den Größen- und Receipt-Check für E1–E3 aus dem Versandauftrag. Prüfe vor jedem weiteren Sendelauf die noch offenen Ereignisse, die Annahmebelege, SMTP-Pacing und Retry-Fälligkeit. D4 lädt erst nach abgeschlossener Gruppenprüfung E4. W vergleicht die Receipts vor und nach dem Neustart. Falls ein Worker an der Zeitgrenze unterbrochen wurde, sichere dessen Zustand und kläre eine mögliche SMTP-Ungewissheit über den regulären Resolver. [Versand und Retry](../SERVICE.md#delivery-and-retry)

```bash
worker 08-D123 2040 105 --download --batch-limit 3
worker 09-S123a 2190 90 --send
worker 10-S123b 2320 80 --send  # nur bei nachgewiesen offenem Rest, ohne Ungewissheit
worker 11-D4 2430 80 --download --batch-limit 1
worker 12-S4 2540 50 --send
worker 13-W 2620 60 --send
```

## Offline-Prüfung

```bash
PYTHONPATH=src python3 -m unittest tests.test_s56_ubia tests.test_cloud_intake tests.test_event_queue tests.test_service_cycle -v
```

Die Tests starten den Cloud-CLI-Einstieg mit einer UBIA-Attrappe und einer frischen SQLite-Datei pro Szenario. Die synthetische Uhr überprüft Baseline, frühe und späte Treffer, eine abdeckende Schlussabfrage ohne Treffer, API- und Metadatenfehler, Backoff, verspätete Fenster ohne Abdeckung, individuelle Fristen, Mehrdeutigkeit und Deduplizierung. A-005 bleibt für die DL04-Live-Messung offen.
