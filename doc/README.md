# Infinity Grid: Kraken Spot mit Docker Compose (Windows / PowerShell)

Diese Anleitung gilt für den Fork `xendetor/infinity-grid`, Branch `development/dynamic-trailing`. Starte mit dem **Kraken-Verbindungstest ohne Orders**. Danach kannst du den Bot im Dry Run starten. **`GridHODL_DynamicTrailing` ist in diesem Branchstand für echte Orders gesperrt.** Das Entfernen der Dry-Run-Option hebt die im Code gesetzte Live-Sperre nicht auf. Die Anleitung schaltet sie nicht frei.

## 1. Code herunterladen und Konfiguration bearbeiten

Git und Docker Desktop mit Linux-Containern installieren. Docker Desktop starten. Eine neue Entwicklungskopie verwenden, nicht das bestehende Produktionsverzeichnis.

```powershell
Set-Location $HOME
if (Test-Path .\infinity-grid-kraken-test) { throw 'Zielordner existiert bereits.' }
git clone --branch development/dynamic-trailing --single-branch https://<scrubbed-url-domain>/xendetor/infinity-grid.git infinity-grid-kraken-test
if ($LASTEXITCODE -ne 0) { throw 'Git clone fehlgeschlagen.' }
Set-Location .\infinity-grid-kraken-test
git branch --show-current
git rev-parse --short HEAD
docker compose version
notepad .\docker-compose.yaml
```

Bearbeite die Datei `docker-compose.yaml` im Repository-Hauptordner. Unter `services → infinity-grid → environment` die folgenden vorhandenen Zeilen **ersetzen**, nicht duplizieren. `build`, `depends_on`, die DB-Variablen, den Dienst `postgresql`, das Netzwerk und das Volume aus der Vorlage behalten.

```yaml
      INFINITY_GRID_API_PUBLIC_KEY: "${INFINITY_GRID_API_PUBLIC_KEY:?Kraken API-Key fehlt}"
      INFINITY_GRID_API_SECRET_KEY: "${INFINITY_GRID_API_SECRET_KEY:?Kraken API-Secret fehlt}"
      INFINITY_GRID_RUN_EXCHANGE: "Kraken"
      INFINITY_GRID_RUN_STRATEGY: "GridHODL_DynamicTrailing"
      INFINITY_GRID_RUN_NAME: "Dynamic Trailing ETH/EUR Dry"
      INFINITY_GRID_RUN_USERREF: "1760010101"
      INFINITY_GRID_RUN_BASE_CURRENCY: "ETH"
      INFINITY_GRID_RUN_QUOTE_CURRENCY: "EUR"
      INFINITY_GRID_RUN_AMOUNT_PER_GRID: "20"
      INFINITY_GRID_RUN_INTERVAL: "0.02"
      INFINITY_GRID_RUN_N_OPEN_BUY_ORDERS: "1"
      INFINITY_GRID_RUN_MAX_INVESTMENT: "100"
      INFINITY_GRID_RUN_PROFIT_TARGET_PERCENT: "4.0"
      INFINITY_GRID_RUN_TRAILING_DISTANCE_PERCENT: "0.5"
```

Unter `services → infinity-grid`, **auf gleicher Einrückungsebene wie `environment`**, `command` ergänzen und das vorhandene `restart: always` ersetzen:

```yaml
    command: ["--dry-run", "--skip-permission-check"]
    restart: "no"
```

Das Entwicklungsimage enthält bereits `infinity-grid run` als Entrypoint. Die Beispieleinstellungen sind keine Handelsempfehlung: `0.02` bedeutet 2 % Grid-Abstand; `4.0` und `0.5` sind bei Dynamic Trailing direkt Prozentwerte. Beträge sind in der Kurswährung (hier EUR). Für SOL/EUR `ETH` durch `SOL` ersetzen; für BTC/USD `BTC` und `USD` setzen. Vor echtem Handel bei [Kraken AssetPairs](https://<scrubbed-url-domain>/api-reference/market-data/get-tradable-asset-pairs) Handelsstatus, `ordermin` und `costmin` prüfen und Rundung sowie Gebühren berücksichtigen. Ein Prozess verwaltet ein Paar. Pro Paar, Strategie und Betriebsmodus einen eigenen Compose-Projektnamen, eine neue unbenutzte positive `USERREF`, einen separaten Schlüssel und ein separates DB-Volume verwenden. Beim Neustart derselben Instanz diese Identität beibehalten.

## 2. Kraken-Schlüssel: Berechtigungen je Modus

In Kraken unter **Settings → API → Add key** einen eigenen Spot-Schlüssel pro Zweck anlegen. Die offiziellen [Kraken-API-Berechtigungen](https://<scrubbed-url-domain>/exchange/guides/rest/api-keys) erklären die einzelnen Rechte.

| Modus | Aktivieren | Deaktiviert lassen |
| --- | --- | --- |
| Verbindungstest ohne Orders | `Query Funds`, `Query Open Orders & Trades`, `Query Closed Orders & Trades` | Alle übrigen Rechte, auch `Access WebSocket API`. Das Skript verlangt genau die drei Leserechte. |
| Bot-Dry-Run | Dieselben drei Leserechte **plus** `Access WebSocket API` für den privaten Executions-Kanal | `Create & Modify Orders`, `Cancel/Close Orders`, Ein-/Auszahlungen und alle nicht benötigten Rechte. |
| Späterer freigegebener Live-Handel | Die vier Dry-Run-Rechte **plus** `Create & Modify Orders` und `Cancel/Close Orders` | Ein-/Auszahlungen und alle nicht benötigten Rechte. Nicht für den Verbindungstest verwenden. |

Die Schlüssel nicht in Git, CI, Screenshots oder den Chat kopieren und nicht den Schlüssel des bestehenden Bots wiederverwenden. Den Dry-Run-Schlüssel **nicht** um Handelsrechte erweitern, wenn der Start fehlschlägt. Der normale Berechtigungscheck des Bots enthält einen `AddOrder`-Validierungsaufruf und einen `CancelOrder`-Prüfaufruf. `--skip-permission-check` überspringt diesen Check, nicht den WebSocket-Login. Im Dry Run schützen zusätzlich die fehlenden Handelsrechte.

## 3. Zuerst: Echte Kraken-Verbindung testen, ohne Orders

1. Den **Verbindungstest-Schlüssel** mit genau den drei Leserechten erstellen.
2. In derselben PowerShell aus dem Repository-Hauptordner den API-Key und den privaten Schlüssel eingeben:

   ```powershell
   $env:INFINITY_GRID_API_PUBLIC_KEY = Read-Host 'Kraken API-Key'
   $secret = Read-Host 'Kraken Private Key / API-Secret' -AsSecureString
   $env:INFINITY_GRID_API_SECRET_KEY = [pscredential]::new('kraken', $secret).GetNetworkCredential().Password
   Remove-Variable secret
   ```

3. Den folgenden Block ausführen. **Nicht `docker compose up` verwenden.** Der Python-Entrypoint startet nur das Prüfsystem, `--no-deps` startet keinen PostgreSQL-Dienst:

   ```powershell
   docker compose -p ig-kraken-preflight config --quiet
   if ($LASTEXITCODE -ne 0) { throw 'Compose-Konfiguration ungueltig.' }
   docker compose -p ig-kraken-preflight build infinity-grid
   if ($LASTEXITCODE -ne 0) { throw 'Build fehlgeschlagen.' }
   $script = (Resolve-Path .\scripts\kraken_readonly_preflight.py).Path
   docker compose -p ig-kraken-preflight run --rm --no-deps -T --entrypoint python --volume "${script}:/tmp/kraken_readonly_preflight.py:ro" infinity-grid /tmp/kraken_readonly_preflight.py
   if ($LASTEXITCODE -ne 0) { throw 'Kraken-Verbindungstest nicht bestanden.' }
   ```

4. `READ-ONLY PASS` bestätigt die API-Berechtigungen, Marktstatus, das gewählte Paar, Ticker, Guthabenabfrage und die erwartete leere Antwort auf eine zufällige Orderreferenz. Es bestätigt weder WebSocket-Start noch die positive Wiederzuordnung einer existierenden Order noch die Orderausführung. Bei `NO-GO`: Berechtigungen, Paar, Netzwerk und Uhrzeit prüfen; keine Handelsrechte ergänzen. Ein Fehler bei den gefilterten Orderabfragen ist ein offener Integrationsbefund.
5. Nach dem Test die Shell-Variablen entfernen oder die Sitzung schließen:

   ```powershell
   Remove-Item Env:INFINITY_GRID_API_PUBLIC_KEY, Env:INFINITY_GRID_API_SECRET_KEY -ErrorAction SilentlyContinue
   ```

Der Test ruft weder `AddOrder` noch `CancelOrder` auf. Siehe auch [technischen Preflight-Ablauf](trailing-live-preflight.md), [Kraken Get API Key Info](https://<scrubbed-url-domain>/api-reference/account-data/get-api-key-info) und [Docker Compose run](https://<scrubbed-url-domain>/reference/cli/docker/compose/run/). Verwende `config --quiet`, damit Compose die interpolierten Geheimnisse nicht ausgibt. Container-Umgebungsvariablen sind für Benutzer mit Docker-Zugriff einsehbar.

## 4. Dry Run: Den Bot mit echten Marktdaten starten

1. Einen **separaten Dry-Run-Schlüssel** mit Leserechten plus WebSocket-Recht in derselben PowerShell setzen (Eingabeblock aus Abschnitt 3 erneut ausführen, diesmal mit dem anderen Schlüssel).
2. Kontrollieren, dass `command: ["--dry-run", "--skip-permission-check"]` weiterhin unter `services.infinity-grid` steht. Den eingerichteten Projektnamen beim Stoppen wiederverwenden.

   ```powershell
   docker compose -p ig-dry-eth-eur config --quiet
   if ($LASTEXITCODE -ne 0) { throw 'Compose-Konfiguration ungueltig.' }
   docker compose -p ig-dry-eth-eur up -d --build
   if ($LASTEXITCODE -ne 0) { throw 'Dry-Run-Start fehlgeschlagen.' }
   docker compose -p ig-dry-eth-eur logs -f infinity-grid
   ```

3. Auf erfolgreiche Ticker- und Executions-Abonnements und die Orderbuch-Initialisierung achten. Ein leeres Orderbuch ist bei einer frischen Instanz erwartbar. Der Dry Run testet Start, Anbindung und Konfiguration, simuliert aber **keine Fills**. Das macht der separate Offline-Neustarttest mit gemocktem Kraken und PostgreSQL.
4. `Strg+C` beendet nur die Loganzeige. Solange die Zugangsdaten in der Shell verfügbar sind, mit `docker compose -p ig-dry-eth-eur down` stoppen. Kein `-v` verwenden, damit die DB erhalten bleibt. Danach die Schlüssel aus der Shell entfernen.

## 5. Strategie auswählen

Nur die exakt geschriebenen Werte für `INFINITY_GRID_RUN_STRATEGY` benutzen. Für einen Strategiewechsel einen frischen Stack anlegen, statt ein bestehendes Orderbuch mit anderer Strategie zu übernehmen.

| Wert | Funktion | Echtbetrieb mit dieser Anleitung |
| --- | --- | --- |
| `GridHODL_DynamicTrailing` | Kauf pro Grid; bei erreichtem Kursziel nativen Kraken-Trailing-Stop für die bestätigte Position vorsehen; nach komplettem Verkauf Folgekauf. | **Gesperrt.** |
| `GridHODL` | Klassisches Grid; zielt auf Ansammlung der Basiswährung. | Kann echte Orders platzieren. |
| `GridSell` | Klassisches Grid; verkauft die gekaufte Menge je Zyklus wieder. | Kann echte Orders platzieren. |
| `cDCA` | Gestaffelte Käufe, keine regulären Verkäufe aus der Strategie. | Kann echte Kauforders platzieren. |
| `SWING` | GridHODL-Variante; kann bei steigenden Kursen vorhandene Basisbestände verkaufen. | Nicht als bloßen Verbindungstest verwenden. |

Die Trailing-Parameter gelten nur für `GridHODL_DynamicTrailing`. Details zu den ursprünglichen Strategien stehen in der [Projekt-README](../README.md).

## 6. Live-Betrieb: getrennt vom Test

### Dynamic Trailing: derzeit kein Live-Start

`GridHODL_DynamicTrailing` setzt `allow_live_orders=False` im Code. Weder das Weglassen von `--dry-run` noch ein Handels-API-Key entsperrt die Strategie. Keine erfundene Compose-Variable und keinen manuellen Code-Bypass verwenden. Vor einem echten Test fehlt ein separat freigegebener, standardmäßig deaktivierter Live-Schalter samt Prüfung im Testbetrieb. Ein erfolgreicher Verbindungstest ist keine Freigabe.

### Bestehende Strategien: nur wenn echte Orders ausdrücklich beabsichtigt sind

Für produktiven Handel eine separat geprüfte Version bevorzugen; der Entwicklungsbranch ist keine Produktionsfreigabe. Die folgenden Schritte dokumentieren die Konfiguration, **nicht** den Kraken-Verbindungstest.

1. Neuen Checkout und neuen Compose-Projektnamen (Beispiel `ig-live-eth-eur`) verwenden. Test-DB, Test-`USERREF` und Testschlüssel nicht übernehmen. `restart: "no"` für den beaufsichtigten ersten Start beibehalten.
2. In `docker-compose.yaml` unter `services.infinity-grid.environment` die beabsichtigte klassische Strategie setzen, z. B. `INFINITY_GRID_RUN_STRATEGY: "GridHODL"`, sowie einen neuen Namen und eine neue `USERREF`. Paar, Betrag pro Grid, Grid-Abstand, Anzahl offener Kauforders und Investitionslimit bewusst festlegen; die Dry-Beispielzahlen sind keine freigegebenen Handelswerte. Mindestwerte, Gebühren, verfügbares Guthaben und offene Orders im Konto kontrollieren. Für `SWING` insbesondere vorhandene Basisbestände berücksichtigen.
3. Erst für den freigegebenen Start die ganze Zeile `command: ["--dry-run", "--skip-permission-check"]` entfernen. Keine `INFINITY_GRID_RUN_DRY_RUN`- oder `INFINITY_GRID_RUN_SKIP_PERMISSION_CHECK`-Overrides setzen. Den separaten Handelsschlüssel aus Abschnitt 2 über den Eingabeblock setzen. Die normale Startprüfung bleibt aktiv.
4. `docker compose -p ig-live-eth-eur config --quiet` ausführen und nur bei Exitcode 0 fortfahren. **Der folgende Aufruf kann echte Orders platzieren:** `docker compose -p ig-live-eth-eur up -d --build`. Logs mit `docker compose -p ig-live-eth-eur logs -f infinity-grid` beobachten und Bestätigungen in Kraken separat kontrollieren.
5. Bei unklarer Orderantwort, unerwartetem Bestand oder Positionsabweichung den Bot-Stack stoppen (`docker compose -p ig-live-eth-eur down`, ohne `-v`) und direkt bei Kraken abgleichen. Ein Container-Stopp storniert keine bereits bei Kraken liegenden Orders. Nicht blind neu starten oder eine unklare Order erneut senden.

## 7. Telegram optional einrichten

1. In Telegram bei [@BotFather](https://<scrubbed-url-domain>/BotFather) `/newbot` ausführen. Token privat speichern. Ein Bot genügt für den in diesem Branch konfigurierten Benachrichtigungskanal.
2. Den neuen Bot im gewünschten privaten Chat öffnen und `/start` senden. Für eine Gruppe den Bot hinzufügen und einen an ihn adressierten Befehl senden. Für einen neuen Bot ohne Webhook liefert [Telegram getUpdates](https://<scrubbed-url-domain>/bots/api#getupdates) die `message.chat.id`. Den Token nicht in Browser-Verlauf, URLs in Tickets oder in Befehle mit ausgeschriebenem Token kopieren. Lokal in PowerShell:

   ```powershell
   $tgSecret = Read-Host 'Telegram Bot-Token' -AsSecureString
   $env:INFINITY_GRID_RUN_TELEGRAM_TOKEN = [pscredential]::new('telegram', $tgSecret).GetNetworkCredential().Password
   Remove-Variable tgSecret
   try {
       $updates = Invoke-RestMethod -ErrorAction Stop -Uri ('https://<scrubbed-url-domain>/bot' + $env:INFINITY_GRID_RUN_TELEGRAM_TOKEN + '/getUpdates')
   } catch { throw 'Telegram-Abruf fehlgeschlagen. Keine Fehlermeldung mit Token weitergeben.' }
   $updates.result | ForEach-Object { if ($_.message.chat) { $_.message.chat.id } } | Sort-Object -Unique
   $env:INFINITY_GRID_RUN_TELEGRAM_CHAT_ID = Read-Host 'Gewuenschte Chat-ID (inklusive eines eventuellen Minuszeichens)'
   Remove-Variable updates
   ```

3. Unter `services.infinity-grid.environment` die auskommentierten Telegram-Zeilen durch diese ersetzen. `THREAD_ID` nur bei einem Foren-Thema mit dessen ID ergänzen:

   ```yaml
      INFINITY_GRID_RUN_TELEGRAM_TOKEN: "${INFINITY_GRID_RUN_TELEGRAM_TOKEN:?Telegram-Token fehlt}"
      INFINITY_GRID_RUN_TELEGRAM_CHAT_ID: "${INFINITY_GRID_RUN_TELEGRAM_CHAT_ID:?Telegram-Chat-ID fehlt}"
      # INFINITY_GRID_RUN_TELEGRAM_THREAD_ID: "123"
   ```

4. Beim nächsten geplanten Dry-Run-Start dieselbe Shell verwenden und auf die Startnachricht achten. Telegram für den ersten Kraken-Verbindungstest auskommentiert lassen. Telegram erhält gegebenenfalls Konto- und Orderstatus: einen privaten Chat bzw. eine dafür vorgesehene Gruppe verwenden.
