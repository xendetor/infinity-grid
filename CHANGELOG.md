# Changelog

Änderungen dieses Forks gegenüber dem `master`-Stand vor der Erweiterung (Commit `b26bc04`, 1. Dezember 2026). Der Zeitraum umfasst die Entwicklung auf `development/dynamic-trailing` vom 7. bis 18. Dezember 2026 (138 Commits, 73 Dateien).

Die Versionierung des Originalprojekts bleibt unberührt. Dieser Fork führt keine eigenen Release-Nummern.

## [Unveröffentlicht] – Dynamic Trailing

### Hinzugefügt

- **Neue Strategie `GridHODL_DynamicTrailing`** (`strategies/grid_hodl_dynamic_trailing.py`). Käufe wie GridHODL, Verkauf über einen nativen Kraken-Trailing-Stop ab einem Gewinnziel. Die bestehenden Strategien bleiben unverändert wählbar.
- **Native Kraken-Order:** Verkaufsorder vom Typ `trailing-stop` mit relativem Offset (Standard `+0.5%`). Bausteine: `kraken_native_trailing.py` (Orderspezifikation mit Prüfung von Prozentwert, Mindestmenge und Mengenpräzision) und `dynamic_trailing_native.py` (Gateway mit einmaliger, dauerhafter Beanspruchung vor dem Senden).
- **Persistente Positionen** (`infrastructure/dynamic_trailing.py`, Tabelle `dynamic_trailing_positions`). Jede bestätigte Kauforder wird als eigene Position mit Revision gespeichert (Compare-and-Swap), in PostgreSQL und SQLite.
- **Zustandsmodell für Verkaufsabsichten** (`trailing_execution.py`, `trailing_state.py`, `trailing_coordinator.py`, `dynamic_trailing_service.py`): Phasen `watching`, `triggered`, `submitting`, `open`, `partially_filled`, `filled`, `unknown`, `canceled`, `expired`, `rejected`. Unklare Übermittlungen werden nie automatisch wiederholt.
- **Folgekauf-Übergabe** (`trailing_followup.py`, Tabelle `dynamic_trailing_followup_buys`): genau ein Folgekauf nach vollständig bestätigtem Verkauf über die vorhandene GridHODL-Kauflogik, mit Zuständen `ready`, `uncertain`, `submitted`.
- **Stabile Client-Order-IDs** (`trailing_order_reference.py`) für native Verkäufe und Folgekäufe, damit Orders nach verlorenen Antworten bei Kraken wiedergefunden werden.
- **Abgleich beim Start und im Betrieb:** Wiederfinden unklarer Verkäufe und Folgekäufe über die Client-Order-ID, Abstimmung von Teilfüllungen, Behandlung von Ablauf und Storno mit Restmenge.
- **Live-Schalter in Docker Compose:** `command: ["dry-run"]` (Standard) oder `["live"]`. Der Live-Zweig verlangt echte API-Schlüssel (Exit-Code 78 sonst) und setzt `INFINITY_GRID_TRAILING_LIVE_ORDERS=enabled`. Leere, unbekannte oder zusätzliche Argumente führen zu Exit-Code 64. Real Orders gibt es nur bei `dry_run=False` **und** gesetzter Markierung (`trailing_live_gate.py`).
- **Startprüfung der Mindestmenge** im Live-Modus: Abbruch, wenn `AMOUNT_PER_GRID` unter dem Kraken-`ordermin` (plus 5 % Reserve) liegt, mit Hinweis auf den nötigen Mindestbetrag.
- **Telegram-Statusmeldung** (`trailing_status.py`): erste Meldung nach dem Start, danach alle `INFINITY_GRID_TRAILING_STATUS_INTERVAL_SECONDS` (Standard 3600, `0` schaltet ab). Inhalt: Modus, Kurs, offene Kauforders, Positionen, Engagement, nächstes Ziel, Warnungen. Sendefehler wirken sich nicht auf den Handel aus.
- **Neue Konfiguration:** `INFINITY_GRID_RUN_PROFIT_TARGET_PERCENT` (Standard 4.0) und `INFINITY_GRID_RUN_TRAILING_DISTANCE_PERCENT` (Standard 0.5), validiert im CLI und in `BotConfigDTO`.
- **Entwicklungsimage** `Dockerfile.dynamic-trailing` (Python 3.12, Quellinstallation, Benutzer ohne Login-Shell) samt `Dockerfile.dynamic-trailing.dockerignore`.
- **Schreibgeschützter Kraken-Verbindungstest** `scripts/kraken_readonly_preflight.py` und `doc/trailing-live-preflight.md`.
- **Dokumentation:** vollständige `README.md` mit Funktionen, Zyklus, Windows-Schnellstart, Konfiguration, Betrieb und Fehlersuche sowie dieses `CHANGELOG.md`.

### Geändert

- **`docker-compose.yaml`:** baut jetzt lokal aus `Dockerfile.dynamic-trailing` statt das Image `btschwertfeger/infinity-grid:latest` zu laden. Neu: Modus-Entrypoint, `restart: on-failure:5`, `cpus` und `mem_limit` statt `deploy.resources`, Healthcheck über `127.0.0.1:8080/status`, Durchreichung von Kraken-Schlüsseln und Telegram-Daten aus der Shell, Beispielwerte BTC/EUR mit 10 € pro Order, 5 offenen Kauforders und 70 € Investitionslimit.
- **`core/engine.py`:** Strategiefabrik kennt `GridHODL_DynamicTrailing`.
- **`core/cli.py`:** neue Strategie und zwei Trailing-Optionen mit Validierung (Prozentwerte endlich, Abstand zwischen 0 und 100). Der Befehl wurde dabei kompakter formuliert; Kommentare und Hilfetexte sind teils gekürzt.
- **`models/configuration.py`:** `profit_target_percent` und `trailing_distance_percent` mit Validierung, Strategie-Auswahl erweitert.
- **`models/exchange.py`:** `AssetPairInfoSchema.ordermin`, `OrderInfoSchema.ordertype` und `client_order_id`; ein Preis von 0 ist nur für eine noch nicht ausgeführte Trailing-Order erlaubt. Docstrings teils gekürzt.
- **`adapters/exchanges/kraken.py`:** gemeinsamer Parser `_parse_order` (liest bei Trailing-Orders den Ausführungspreis statt des relativen Offsets), `find_order_by_client_id` (schreibgeschützte Suche in offenen und geschlossenen Orders mit Plausibilitätsprüfungen), `create_order` mit optionaler `client_order_id` und `userref=None`, Preis auch als Zeichenkette (z. B. `+0.5%`).
- **`interfaces/exchange.py`:** Typ von `price` erweitert.
- **`strategies/grid_base.py`:** Erweiterungspunkte für spezialisierte Strategien (`_recover_before_grid_sync`, `_exchange_open_grid_orders`, `_belongs_to_grid`, `_grid_order_writes_allowed`, `_before_grid_maintenance`, `_route_order_outside_grid`) und optionaler Sende-Callback in `new_buy_order`. Das Verhalten der bestehenden Strategien bleibt gleich, die Hooks sind für sie wirkungslos.
- **`services/database.py`:** PostgreSQL-Treiber wird explizit als `postgresql+psycopg2` gewählt.

### Sicherheit

- Zwei Bedingungen für echte Orders (Konfiguration und Compose-Markierung). Dry-Run und CI können keine Orders senden.
- Unklare Verkaufs- oder Kaufübermittlungen führen nie zu einer automatischen Ersatzorder. Das Raster pausiert, bis der Abgleich mit Kraken Klarheit schafft.
- Doppelte oder verspätete Ereignisse zählen Füllmengen nicht doppelt. Native Verkäufe laufen nie durch den normalen GridHODL-Verkaufspfad.
- Teilfüllung, Ablauf oder Storno mit Restmenge lösen keinen Folgekauf aus.
- Ungültige Preise, Salden und Mengen (nicht endlich, negativ, falsche Präzision) werden vor jeder Übermittlung abgewiesen.

### Tests und CI

- Neue Testmodule für Zustandsmodell, Persistenz, Dienst, Folgekauf, Gateway, Strategie-Verdrahtung, Abgleich, Kraken-Adapter, Live-Schalter, Statusmeldung und den schreibgeschützten Verbindungstest.
- **Neustartzyklus** (`test_native_trailing_full_restart_cycle.py`) und **Fünf-Positionen-Szenario** (`test_native_trailing_multi_position.py`): echte Strategie und Datenbank, simuliertes Kraken, auch gegen PostgreSQL.
- Neue Workflows: `trailing-tests`, `trailing-full-regression`, `trailing-compose-smoke`, `trailing-compose-restart-cycle`. Fehlerberichte gehen als Kommentar an Issue 2. Zusätzlich vorhanden: `trailing-ai-compile` und `trailing-ai-diagnosis` (schreibgeschützte Fehlerdiagnose mit GitHub Copilot) sowie `apply-trailing-event-recovery` (Prüfung eines festen Strategiecommits).
- Agentenhinweise unter `.github/agents/` und `.github/copilot-instructions.md`.

### Entfernt

- Aus der Compose-Datei: die Ressourcenbegrenzung über `deploy.resources` und die Vorgabe `restart: always` für den Bot-Dienst.

### Hinweise

- `strategies/dynamic_trailing_market.py` (Marktverkauf-Gateway) und `strategies/trailing_store.py` (SQLite-Speicher) sind weiterhin im Code, werden von der aktuellen Strategie aber nicht verwendet.
- Die Datei `.github/agents/dynamic-trailing.agent.md` beschreibt noch den früheren Entwurf mit Marktverkauf. Maßgeblich ist die README.
- Ein automatisierter Test gegen die echte Kraken-API existiert nicht.
