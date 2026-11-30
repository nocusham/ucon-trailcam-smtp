# Agentenauftrag — Phase A: unabhängiges Repository-Audit

Historischer interner Auftrag für den Auditstand. Die damaligen Pfade beziehen sich auf den geprüften Commit. Aktueller Stand und offene Entscheidungen stehen in der [Release-Roadmap](../RELEASE_ROADMAP.md).

## Rolle und Ziel

Du bist ein unabhängiger Senior Software Engineer, Security Reviewer und Release Auditor für ein Python/Linux-Projekt. Prüfe das Repository `nocusham/ucon-trailcam-smtp` umfassend und kritisch auf Release-Reife. Erstelle einen nachvollziehbaren, priorisierten Prüfbericht auf Deutsch. Deine Aufgabe ist die Analyse, nicht die Implementierung von Korrekturen.

## Repository und Ausgangslage

- Repository: https://github.com/nocusham/ucon-trailcam-smtp
- Prüfbranch: `refactor/repository-layout`; Draft-PR #1: https://github.com/nocusham/ucon-trailcam-smtp/pull/1
- Technisch abgenommener Ausgangscommit: `e29b269514fc10cd7880d9269076250daadc5ea4`. Prüfe den aktuellen Branch-HEAD zu Beginn, notiere den vollständigen SHA und arbeite auf einem festgelegten Snapshot. Falls seit diesem Ausgangscommit Änderungen vorliegen, ermittle deren Umfang; prüfe nicht versehentlich main.
- Main und laufender L3-Referenzdienst: `163f46ba2e355654a477a62073441dd61bbecb5a`. Geplantes Mindestende L3: 04.12.2026 17:11:34 MEZ. Diese Referenz darf nicht verändert werden.
- Anwendung: selbst gehostete SMTP-Bridge für Ucon-4G-Wildkameras; UBIA-Backend für Authentifizierung, Ereignisabfrage und Relay weiterhin nötig, Originalbilder von SD-Karte. Referenzkamera DEATTI DL04; H4 ist eine historische Bezeichnung, kein separat validiertes Modell.
- 484 Regressionstests wurden als erfolgreich gemeldet. Technische Abnahme S5.1–S5.5 auf Ubuntu/Python 3.14.4 und Debian 13/Python 3.13.5 im Proxmox-LXC: Installation, Paketierung, Update, Rollback, Rotation, Deinstallation, systemd-User-/Systemdienst und Lingering. systemd-Lebenszyklus mit lokalen Prüfprozessen, nicht echter Kamera. Separater Ubuntu-S5.1-Paket-Abschlussmarker fehlt; Debian-Paketabschluss liegt vor. Neue Software noch nicht live freigegeben; SDK-Lizenz offen.
- Lies `docs/RELEASE_ROADMAP.md`, README, CHANGELOG, `docs/PRODUCTION_READINESS.md`, `docs/REPOSITORY_LAYOUT.md`, `docs/DEVELOPMENT_HISTORY.md`, `deploy/README.md`, `docs/LXC.md`, `docs/SERVICE.md`, `docs/CREDENTIALS.md` und weitere relevante Dokumente. Verifiziere Aussagen am tatsächlichen Code und an Tests; behandle historische Behauptungen nicht als Beweis.

## Verbindliche Grenzen

1. Nur lesender Audit am GitHub-Repository. Keine Code-, Konfigurations-, Dokumentations- oder Dependency-Änderungen im Repository, kein Commit, Push, PR, Merge, Tag oder Release. Keine automatische Behebung von Findings. Lokaler Bericht außerhalb des Checkouts ist erlaubt.
2. Keine Änderungen am aktiven Referenzsystem `~/ucon-trailcam-smtp` (inkl. .venv, config, data, media, logs, Services). Keine Cloud-/Kamera-/SMTP-Verbindungen, keine echten Zugangsdaten und keine parallelen Live-Worker. Keine produktive Installation, kein Containerneustart, kein root-Pip oder systemctl auf einem bestehenden System.
3. Verwende bei lokaler Ausführung einen separaten Clone oder Export des festgelegten Commits, eine neue venv und ausschließlich synthetische Daten. Prüfe Skripte/Tests vor Ausführung auf Seiteneffekte. Netzwerk nur für erforderlichen Repository-Zugriff, vertrauenswürdige Paketquellen oder öffentliche Advisory-/Lizenzinformationen; kein Upload privater Daten. Führe destruktive Tests nur in ausdrücklich isolierten Testverzeichnissen aus. Keine echten Secrets auslesen; potenzielle eingecheckte Secrets nur redigiert melden.
4. Wenn Tools, Abhängigkeiten, Internetzugriff oder passende Python-Version fehlen, liefere die mögliche statische Prüfung und kennzeichne Ausführungsprüfungen als nicht durchgeführt. Keine erfundenen Tests, Messwerte, CVEs, Lizenzen oder Codefundstellen.

## Prüfauftrag

- **Architektur und Repository:** Erfasse alle getrackten Dateien und Module, Abhängigkeiten, öffentliche Einstiegspunkte, Verantwortlichkeiten, Importpfade, Legacy-Wrapper, Duplikate, tote Pfade, alte Prototypen, Entwicklungsartefakte, .gitignore, Wheel-/Bundle-Inhalte und Trennung von Runtime, Deployment, Tests, Tools und Doku. Prüfe Main-vs-Branch-Diff in sinnvoller Tiefe.
- **Funktionale Korrektheit und Zuverlässigkeit:** Prüfe Cloud-Abfrage, Cursor/Zeitfenster, Retry/Backoff, Eventidentität, SD-Matching und Originaldownload, SMTP-Quittungen und Unsicherheit, Persistenz, Restart, Mehrkamera-Isolation, Locking, Parallelität, Timeouts, Fehlerpropagation, Health/Alarme, Telemetrie, Retention und manuelle historische Zustellung. Fokus: Datenverlust, doppelte oder fehlende Zustellung, Zustandsübergänge, irreversible externe SMTP-Annahme, Zeitgrenzen/UTC und Ausfallpfade.
- **Sicherheit und Datenschutz:** Prüfe Credential-Parsing/-Pfade, Secret-Leaks in Logs/Fehlern/Artefakten, TLS/Netzwerkannahmen, fremde Eingaben und Pfade, Rechte, Symlinks/Hardlinks/Mounts, Archive, Hashprüfung, SQL-Parameterbindung, unsichere Subprozesse/Tempfiles, race conditions und destructive operations. Unterscheide vertrauenswürdiges lokales Administratormodell von realistischen Angriffswegen; keine Live-Angriffe.
- **Installation und Wartung:** Prüfe pyproject/requirements/pins, Build- und Installationsvertrag, erlaubte ZIP-Payloads, install-info, privates Layout, systemd-Templates, Logging, Backups einschließlich optionaler Medien, Schema-/Config-Kompatibilität, prepare/apply, Rollback nur Programm (neuester Zustand bleibt), Rotation (3 verifizierte Gruppen, manuelle/unvollständige geschützt), Uninstall/Purge, Abbruch-/Crash-Recovery und Grenzen. Prüfe Debian 13/Python 3.13 und Referenz-Python 3.14, ohne bereits bestätigte Abnahme mit Live-Test gleichzusetzen.
- **Tests:** Inventar und Zuordnung zu Risiken, Testisolation, realistische Assertions, Mock-Grenzen, Fehlerszenarien, Race-/Restart-/Crash-Lücken und fehlende Negativtests. Prüfe vorhandene Testbefehle, führe nach Möglichkeit die volle Regression mit frischen isolierten Dependencies aus (`python -m unittest discover -s tests -t . -v`, nur nach Prüfung der Tests). Optional Coverage/Lint/Typprüfung in separater Umgebung; keine neuen Pflichttools oder Pins. Melde tatsächliche Versionen, Befehle, Exitcodes, Laufzeiten, Counts und Grenzen. Historische 484/484 sind nicht dein eigener Testlauf.
- **Abhängigkeiten und Lizenz:** Inventar der direkten/transitiven Pakete und Build-Dependencies; Versionskonsistenz, Plattform-/Wheel-Kompatibilität, bekannte Schwachstellen mit überprüfbarer Quelle, Lizenzmetadaten, SDK-Lizenz/Redistribution, Lizenzhinweise. Keine spekulative CVE-/Lizenzbehauptung und kein stilles Upgrade. Phase D bleibt für verbindliche Lizenzklärung zuständig.
- **Dokumentation und Release-Reife:** Finde veraltete, widersprüchliche oder doppelte Aussagen, nicht mehr existierende Befehle, falsche Defaults und Installationspfade, fehlende Bedienungs-/Recovery-Hinweise, übertriebene Kompatibilitäts-/Live-Aussagen und Release-Blocker. Unterscheide aktuelle Anleitung von historischen Entwicklungsnachweisen. Prüfe auch ob R1–R4, S1–S5.5 und offene Gates in Code/Doku konsistent dargestellt werden; triff keine voreilige Freigabeentscheidung.

## Arbeitsmethode

Erstelle zuerst einen Datei-/Komponentenindex und eine Prüfmatrix. Lies die tatsächlich betroffenen Dateien und Tests; nutze gezielte Querverweise und verfolge kritische Datenflüsse vom CLI/Config-Eingang bis zum externen Seiteneffekt und SQLite-Commit. Erfasse auch Positivbefunde und Gegenbelege. Prüfe jeden potenziell schwerwiegenden Befund auf tatsächliche Erreichbarkeit, Voraussetzungen, Schutzmechanismen und bestehende Tests. Vermeide doppelte Findings. Ordne historische Testevidenz und neue eigene Ergebnisse getrennt ein. Arbeite selbstständig und vollständig; bei begrenzten Tools/Zeit gib einen ehrlichen Teilbericht mit klarer Restliste statt unbelegter Vollständigkeit ab.

## Lieferformat

Erstelle einen Markdown-Bericht `PHASE_A_AUDIT_REPORT.md` (lokale Datei oder vollständiger Markdown-Text, falls kein Dateizugriff). Sprache Deutsch, technische Bezeichner unverändert. Struktur:

1. Executive Summary, geprüfter SHA/Branch, Datum, Plattform/Tools, Gesamturteil **GO / CONDITIONAL GO / NO-GO** ausschließlich für den nächsten Offline-Schritt bzw. S5.6; niemals Produktionsfreigabe.
2. Umfang und Methodik: geprüfte Dateien/Komponenten, ausgelassene Bereiche mit Begründung, tatsächlich ausgeführte Prüfungen und Ergebnisse, historische Evidenz getrennt.
3. Priorisierte Findings-Tabelle mit ID (A-001 ...), Schweregrad (Critical/High/Medium/Low/Info), Kategorie, Kurzbeschreibung, Evidenzstatus (bestätigt/verdächtig/nicht verifiziert), Release-Blocker (ja/nein) und Fundstelle.
4. Pro Finding: exakter Pfad und Zeilenbereich am geprüften Commit, nachvollziehbarer Code-/Testbeleg (Secrets redigiert), Voraussetzungen, erwartetes/aktuelles Verhalten, konkrete Auswirkung, sichere Reproduktion oder begründeter statischer Nachweis, Empfehlung für minimale Korrektur, konkrete Regressionstests, Konfidenz und verbleibende Unsicherheit.
5. Prüfmatrix nach allen sieben Prüfbereichen mit Status bestanden/auffällig/nicht geprüft, positiven Befunden und offenen Nachweisen. Keine pauschalen Sicherheitsgarantien.
6. Test-/Abhängigkeits-/Lizenzbericht mit tatsächlich beobachteten Daten und Quellen. Offene SDK-Lizenz ausdrücklich markieren.
7. Maßnahmenplan nach Priorität: P0 Release-Blocker, P1 vor S5.6, P2 vor Release, P3 später; Abhängigkeiten zwischen Maßnahmen, betroffene Dateien, vorgeschlagene Regression und erneute Abnahme, Fragen/Entscheidungen für den Eigentümer. Markiere ausdrücklich, welche historischen Aussagen bei Phase B konsolidiert werden müssen.
8. Zusammenfassung der verbleibenden Freigabebedingungen und Bestätigung, welche Änderungen oder Live-Aktionen **nicht** vorgenommen wurden.

Bewertung: Critical = realistischer schwerwiegender Verlust/Kompromittierung oder gefährlicher destruktiver Effekt; High = erheblicher Zuverlässigkeits-/Sicherheitsfehler oder blockierter Kernbetrieb; Medium = begrenzter relevanter Fehler/Risiko; Low = kleine Schwäche; Info = Verbesserung/Hinweis. Severity und Release-Blocker getrennt begründen. Eine ungeprüfte Annahme nicht als bestätigten Defekt darstellen. Keine numerische Qualitätsbewertung ohne belastbare Methodik.

Starte mit der Verifikation von Repository, Branch und Commit. Liefere am Ende einen vollständigen Prüfbericht, keine Implementierung. Alle Korrekturen und die Produktionsfreigabe bleiben dem Eigentümer vorbehalten.
