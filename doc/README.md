# Dokumentation / Documentation

Die vollständige Anleitung für diesen Fork (Funktionen, Ablauf eines Handelszyklus, Windows-Schnellstart mit PowerShell, Konfiguration, Betrieb und Fehlersuche) steht in der [README im Hauptverzeichnis](../README.md), auf Englisch in der [English README](../README.en.md). Die Änderungen gegenüber dem Original stehen im [CHANGELOG](../CHANGELOG.md) (Deutsch).

The full guide for this fork (features, trading cycle, Windows quick start with PowerShell, configuration, operation, troubleshooting) is in the [English README](../README.en.md); the German version is in the [README](../README.md).

Das frühere Runbook an dieser Stelle beschrieb einen Stand, in dem `GridHODL_DynamicTrailing` für echte Orders gesperrt war. Das ist überholt: Der Live-Betrieb wird jetzt über `command: ["live"]` in `docker-compose.yaml` freigeschaltet (siehe README, Schritt 7).

Weitere Dokumente / More documents:

- [Schreibgeschützter Kraken-Verbindungstest / read-only Kraken preflight](trailing-live-preflight.md)
- <a href="https&#58;//infinity-grid.readthedocs.io/en/stable/">Dokumentation des Originalprojekts / documentation of the original project</a>
