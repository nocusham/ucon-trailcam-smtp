# S5.6 · UBIA-Ereignisprüfung und Originalversand der DEATTI DL04

A-005 in Phase F prüft jedes unabhängig bestätigte Foto mit einer eigenen Frist von 15 Minuten ab Aufnahme. Für ein fehlendes Foto muss eine erfolgreiche Abfrage ab dieser Frist das vollständige Intervall aus Aufnahmezeit und Zuordnungstoleranz abdecken. Der 15-Minuten-Überlapp des Intake begrenzt das zurückreichende Abfragefenster. Er bestimmt die Beobachtungsfrist nicht. [Intake](../../src/ucon_trailcam_smtp/cloud_intake.py) · [Roadmap](../RELEASE_ROADMAP.md#phase-a-findings)

## Evidenz einer gemischten Antwort

Der Intake kann akzeptierte Ereignisse speichern und zugleich den Cursor wegen zurückgewiesener Metadaten halten. Mit `--evidence` zählen Fotoeinträge der Testkamera mit fehlendem oder ungültigem Aufnahmezeitstempel als zurückgewiesen. Der Beleg erfasst die gespeicherten Beobachtungen dieses Laufs als Queue-Aliasse. Der Auswerter verwertet diese als positive Treffer. Ein solcher Lauf eignet sich wegen seines Fehlerstatus nicht als Negativkontrolle. Fehlen in einem älteren Log laut Zählern gespeicherte Beobachtungen, bleibt die betroffene Referenz offen.

## Ein Kandidat und eine Queue

Baue und prüfe das Entwicklungs-ZIP des gewählten vollständigen Quell-SHA. Fixiere ZIP-, Wheel- und Auswerter-SHA-256 in der privaten Kandidatendatei. Verwende den installierten Python mit `-I -m ucon_trailcam_smtp.cloud_intake --evidence` für die Cloud-Stufe und den installierten Konsolenbefehl für Worker und Resolver. Die kopierten Prüfwerkzeuge laufen im selben installierten Python. Werkzeuge und Auswerter stammen aus dem verifizierten Stand. Die Shell-Funktionen übergeben ausschließlich die private `config/.env` der Testinstallation als Credential-Pfad. [Bundle](../../deploy/README.md#development-bundle) · [Zugangsdaten](../CREDENTIALS.md)

Die Befehle in [s56_ablauf.sh](../../tools/s56_ablauf.sh) verwenden die private Queue am Installationspfad. [s56_kontrolle.py](../../tools/s56_kontrolle.py) bindet das Protokoll jedes Cloud-Aufrufs an die Queue, die eingefrorene Cloud-Konfiguration und den Kandidaten. Der Auswerter prüft die Belege in Reihenfolge. Die Fotozuordnung verlangt genau vier zeitlich geordnete Ereignisse und übereinstimmende Queue-Aliasse. Die Queue selbst behält ihre IDs und Receipts.

| Stufe | Auswahl | Nachweis |
| --- | --- | --- |
| D1 und S1 | E1 als einziges heruntergeladenes Original senden | Einzel-Receipt und dekodierter JPEG-Hash aus dem Testpostfach |
| D234 und G1 | E2–E4 als einzige offene SMTP-Auswahl | M1 enthält E2 und E3. M2 enthält E4. |
| G2 | Genau E4 offen, M1 bestätigt und Pacing fällig | Bei bereits angenommener M2 entfällt G2 |
| W | Alle vier bestätigt. Einmal mit Versandoption neu starten. | Gleiche Receipts, unveränderter letzter SMTP-Versuch, keine weitere Übermittlung |

Der Einzel- und Gruppenmodus erhalten jeweils einen eigenen TLS-/EHLO-Nachweis für die freigegebene Route, das Zeitfenster und den geprüften Konfigurationsstand. Für G1 zuerst das MIME-Limit festlegen und danach die Gruppen-Vorprüfung durchführen. Die Nachprüfung erfolgt lesend anhand der Original- und SMTP-Receipts sowie der EML-Dateien. Bei unklarer Annahme wird der Versand angehalten. [Versand und Resolver](../SERVICE.md#delivery-and-retry)

## Zeit und Budgets

Verwende getrennt freizugebende Fenster für Cloud und anschließend für Download, Versand und Wiederanlauf. Das Cloud-Fenster beginnt mit der Baseline bei B. Die Fotos liegen bei B + 02:00, 04:00, 06:00 und 08:00. Die frühen Polls beginnen bei B + 03:00, 05:00, 07:00, 09:00 und 13:00. Für offene Referenzen folgen bei geeigneter Frist und Abdeckung C bei B + 23:30 und R bei B + 32:00. Der Startspielraum beträgt zehn Sekunden. P5 kann bei 65 Sekunden plus fünf Sekunden Nachlauf bis B + 14:20 dauern. R kann bei 75 Sekunden plus fünf Sekunden Nachlauf bis B + 33:30 dauern. Der Controller verwendet zusätzlich die tatsächlich ermittelten Fristen, die Cursorgrenze und den gespeicherten Backoff.

| Slot im zweiten Fenster | Relativ zum Start S | Veranschlagt |
| --- | ---: | --- |
| D1 | 00:00 | 110 + 10 Sekunden |
| TLS/EHLO einzeln | 02:30 | bis zu 70 Sekunden |
| S1 und EML-Abgleich | 04:00 | 210 + 30 Sekunden, danach Zeit bis D234 |
| D234 und MIME-Plan | 10:30 | 165 + 15 Sekunden, danach Zeit bis zur Vorprüfung |
| TLS/EHLO gruppiert | 16:00 | bis zu 70 Sekunden |
| G1 und EML-Abgleich | 18:00 | 210 + 30 Sekunden, danach Zeit bis G2 |
| G2 gegebenenfalls | 25:00 | 210 + 30 Sekunden und EML-Abgleich |
| W | 33:00 | 210 + 30 Sekunden |
| Ende | 45:00 | restliche Zeit für Abgleich |

Bei vollem Reservepfad bleiben nach R im ersten 45-Minuten-Fenster höchstens 11:30 Minuten. Allein vier Versandaufrufe einschließlich des Wiederanlaufs können zusammen 16 Minuten benötigen. Jede dieser Stufen prüft ihren verbleibenden Zeitrahmen vor dem Start. Die beiden Fenster nutzen dieselbe unveränderte Queue. Höchstens 8 Cloud-Aufrufe und 6 Worker-Aufrufe ergeben 14 von 20 Cloud-Zyklen. Geplant sind separat zwei SMTP-Vorabverbindungen und drei SMTP-Versandverbindungen. Zusätzlich verbrauchte Verbindungen, zum Beispiel bei einem geänderten SMTP-SIZE, werden anhand der Test-Relay-Protokolle erfasst.

## Offline-Abnahme

Die gezielten Fälle stehen in `tests.test_s56_ubia`. `tests/s56_installed_check.py` führt den gemeinsamen Prozessablauf in einer frischen Wegwerf-Installation aus dem verifizierten ZIP aus. Der Test verwendet nur synthetische JPEGs, UBIA- und Relay-Attrappen für die Kamera und eine SMTP-Attrappe. Der Einstieg nimmt den Pfad mit den kopierten Prüfskripten und den Kandidaten-Pins entgegen. Die Phase-F-Live-Nachweise brauchen eigene Freigaben.
