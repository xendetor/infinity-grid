# Dokumentation

Die vollständige Anleitung für diesen Fork (Funktionen, Ablauf eines Handelszyklus, Windows-Schnellstart mit PowerShell, Konfiguration, Betrieb und Fehlersuche) steht in der [README im Hauptverzeichnis](../README.md). Die Änderungen gegenüber dem Original stehen im [CHANGELOG](../CHANGELOG.md).

Das frühere Runbook an dieser Stelle beschrieb einen Stand, in dem `GridHODL_DynamicTrailing` für echte Orders gesperrt war. Das ist überholt: Der Live-Betrieb wird jetzt über `command: ["live"]` in `docker-compose.yaml` freigeschaltet (siehe README, Schritt 7).

Weitere Dokumente:

- [Schreibgeschützter Kraken-Verbindungstest](trailing-live-preflight.md)
- [Dokumentation des Originalprojekts](https://<scrubbed-url-domain>/en/stable/)
