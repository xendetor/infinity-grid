<p align="center">
  <a href="README.md"><img src="doc/_static/images/flag_de.svg" alt="🇩🇪" height="16"> <b>Deutsch</b></a>
  &nbsp;|&nbsp;
  <a href="README.en.md"><img src="doc/_static/images/flag_gb.svg" alt="🇬🇧" height="16"> English</a>
</p>

# Infinity Grid mit nativem Kraken-Trailing-Stop (`GridHODL_DynamicTrailing`)

Dieses Repository ist ein Fork von <a href="https&#58;//github.com/btschwertfeger/infinity-grid">btschwertfeger/infinity-grid</a>, einem Grid-Trading-Bot für Kraken Spot. Der Fork ergänzt eine zusätzliche Strategie, **`GridHODL_DynamicTrailing`**. Der **Kauf** läuft wie bei `GridHODL`: gestaffelte Limit-Käufe auf Kursrückgänge. Beim **Verkauf** unterscheidet sich die Strategie: Sie legt **keine feste Verkaufsorder** an, sondern wartet, bis eine Position ein Gewinnziel erreicht (Standard: +4 %), und übergibt den Verkauf dann an einen **nativen Kraken-Trailing-Stop** (Standard: 0,5 % Abstand). So kann ein Anstieg über das Gewinnziel hinaus mitgenommen werden.

**Wichtig zur Verkaufsmenge:** Die Strategie verkauft je Position **die komplette gekaufte (ausgeführte) Menge**. Sie verhält sich in diesem Punkt wie `GridSell` und **nicht** wie `GridHODL`: Es wird keine Basiswährung (z. B. BTC oder ETH) angesammelt, und nach dem Verkauf liegt der Erlös vollständig in der Quotewährung (z. B. EUR).

Die Grundfunktionen des ursprünglichen Bots (GridHODL, GridSell, SWING, cDCA, Datenbank, Telegram, Metrik-Endpunkt) bleiben erhalten. Die neue Strategie ist zusätzlich wählbar und ersetzt keine bestehende.

> ⚠️ **Haftungsausschluss:** Diese Software handelt mit echtem Geld, sobald du den Live-Modus startest. Sie ist ein privates Projekt, steht in keiner Verbindung zu Kraken (Payward Ltd.) und kommt ohne jede Garantie. Es gibt keinen Stop-Loss: Fällt der Kurs nach einem Kauf, wird die Position gehalten. Setze nur Beträge ein, deren Verlust du tragen kannst. Mit der Nutzung entlässt du die Autoren aus jeder Haftung.

**Inhalt**

- [Grundidee: Grid-Trading](#grundidee-grid-trading)
- [Funktionen der neuen Strategie](#funktionen-der-neuen-strategie)
- [So funktioniert ein Zyklus](#so-funktioniert-ein-zyklus)
- [Schnellstart unter Windows (PowerShell)](#schnellstart-unter-windows-powershell)
- [Konfiguration](#konfiguration)
- [Betrieb und Überwachung](#betrieb-und-überwachung)
- [Sicherheitsmechanismen](#sicherheitsmechanismen)
- [Fehlersuche](#fehlersuche)
- [Weitere Strategien](#weitere-strategien)
- [Tests und CI](#tests-und-ci)
- [Bekannte Grenzen](#bekannte-grenzen)
- [Herkunft und Lizenz](#herkunft-und-lizenz)

## Grundidee: Grid-Trading

Grid-Trading nutzt Kursschwankungen: Der Bot setzt in festen Abständen eine Reihe von Kauf- und Verkaufsorders (das „Grid“), kauft bei fallenden Kursen und verkauft bei steigenden. Der Abstand verschiebt sich mit dem Kurs, sodass der Bot ohne manuelles Eingreifen weiterarbeitet. Jeder Handel nutzt denselben Betrag in der Quotewährung (z. B. 10 € pro Order), was das Risiko über mehrere Preisstufen verteilt.

<div align="center">
  <img src="doc/_static/images/grid_trading_visualized.png?raw=true" alt="Günstig kaufen und teuer verkaufen in volatilen Märkten" width="800">
  <br>
  <em>Abbildung 1: Günstig kaufen, teuer verkaufen in volatilen Märkten (Abbildung aus dem Originalprojekt, die Währungspaare dienen nur der Illustration)</em>
</div>

Die neue Strategie dieses Forks ändert nur die **Verkaufsseite**: Statt eines festen Aufschlags nutzt sie einen nativen Kraken-Trailing-Stop und verkauft dabei die **komplette gekaufte Menge**. So unterscheidet sie sich von den beiden Original-Strategien, an denen sie sich beim Kauf orientiert:

| | `GridHODL` | `GridSell` | `GridHODL_DynamicTrailing` |
| --- | --- | --- | --- |
| Kauf | gestaffelte Limit-Käufe | gestaffelte Limit-Käufe | gestaffelte Limit-Käufe (GridHODL-Logik) |
| Verkaufsart | Limit-Order mit festem Aufschlag | Limit-Order mit festem Aufschlag | nativer Trailing-Stop ab Gewinnziel |
| Verkaufsmenge | aus Betrag pro Order und Verkaufspreis berechnet, also kleiner als die gekaufte Menge | komplette gekaufte Menge | komplette gekaufte Menge |
| Basiswährung sammelt sich an | ja, der Rest bleibt liegen | nein | nein |
| Erlös | Quotewährung plus angesammelte Basiswährung | Quotewährung | Quotewährung |

## Funktionen der neuen Strategie

| Funktion | Kurzerklärung |
| --- | --- |
| Gestaffelte Kauforders | Bis zu `N_OPEN_BUY_ORDERS` Limit-Käufe (Post-Only), jeweils um das Grid-Intervall tiefer. Jeder Kauf hat denselben Betrag in der Quotewährung. |
| Positionen pro Kauf | Jeder bestätigte Kauf wird als eigene Position gespeichert, mit eigenem Einstiegskurs und eigenem Ziel. |
| Kein Verkauf vor dem Ziel | Bis zum Gewinnziel liegt bei Kraken keine Verkaufsorder. Der Bot beobachtet nur den Kurs. |
| Nativer Trailing-Stop | Beim Gewinnziel (Standard +4 % auf den Einstiegskurs) legt der Bot für die Menge dieser Position eine Kraken-Order `trailing-stop` mit Offset `+0.5%` an. |
| Verkaufsmenge | Pro Position wird die **exakt gekaufte (ausgeführte) Menge** verkauft, wie bei `GridSell`. Anders als bei `GridHODL` bleibt keine Basiswährung übrig, und es wird keine angesammelt. |
| Abstimmung mit Kraken | Teilfüllungen, doppelte Ereignisse, Ablauf und Storno werden mit dem Orderstand bei Kraken abgeglichen. Gefüllte Mengen werden nie doppelt gezählt. |
| Genau ein Folgekauf | Erst nach vollständig bestätigtem Verkauf entsteht über die vorhandene GridHODL-Logik genau ein neuer Kauf. Ist kein Platz im Raster oder das Investitionslimit erreicht, wird er aufgeschoben. |
| Neustartfest | Positionen und Orderabsichten liegen in der Datenbank (PostgreSQL oder SQLite). Nach einem Neustart wird abgeglichen statt neu gesendet. |
| Stabile Order-Referenz | Verkäufe und Folgekäufe tragen eine aus der Position abgeleitete Client-Order-ID. Verlorene Antworten führen so nicht zu Doppelorders. |
| Investitionslimit | `MAX_INVESTMENT` zählt offene Kauforders plus unverkaufte Positionen zum Einstandspreis. |
| Startprüfung | Im Live-Modus bricht der Bot ab, wenn der Betrag pro Order unter dem Kraken-Mindestvolumen (`ordermin`, plus 5 % Reserve) liegt. |
| Telegram-Status | Eine Statusmeldung kurz nach dem Start, danach stündlich (einstellbar): Kurs, Orders, Positionen, Engagement, nächstes Ziel, Warnungen. Die Meldungen sind auf Deutsch. |
| Ein Schalter für den Modus | In `docker-compose.yaml` steht `command: ["dry-run"]` (Standard) oder `["live"]`. Alle Werte stehen zentral in dieser Datei. |

## So funktioniert ein Zyklus

Beispielwerte: Kurs 50.000 €, Intervall 2 %, Ziel 4 %, Abstand 0,5 %.

1. **Kauf:** Der Bot setzt eine Limit-Kauforder bei etwa 49.020 € (2 % unter dem Kurs). Weitere Käufe folgen je 2 % tiefer, bis `N_OPEN_BUY_ORDERS` erreicht ist.
2. **Füllung:** Wird ein Kauf vollständig ausgeführt, speichert der Bot die Position mit Einstiegskurs und der ausgeführten Menge. Es wird **keine** Verkaufsorder angelegt.
3. **Aktivierung:** Erreicht der Kurs 4 % über dem Einstieg (hier etwa 50.980 €), legt der Bot für genau diese Position eine native Trailing-Stop-Verkaufsorder an. Der Trigger folgt dem höchsten Kurs nach Annahme der Order, abzüglich 0,5 %.
4. **Verkauf:** Fällt der Kurs um den Abstand vom Hoch, verkauft Kraken **die komplette gekaufte Menge** zum Marktpreis. Es bleibt keine Basiswährung zurück (anders als bei `GridHODL`). Dreht der Kurs direkt nach dem Ziel um, kann der Verkauf unter +4 % liegen (etwa bei +3,5 %). Gebühren kommen hinzu.
5. **Folgekauf:** Nach vollständig bestätigtem Verkauf platziert der Bot genau einen neuen Kauf über die GridHODL-Logik.

Bei mehreren Positionen läuft jede Position unabhängig: eigenes Ziel, eigene Trailing-Order.

## Schnellstart unter Windows (PowerShell)

Dieser Abschnitt führt dich von einem frischen Rechner bis zum laufenden Bot. Kopiere nur die Befehle in den Codeblöcken, nicht die Erklärungen daneben. Zeilen mit `#` sind Kommentare.

### 0. Voraussetzungen

- Windows 10 oder 11 und ein Rechner, der durchläuft (Energiesparmodus und Standby aus).
- **PowerShell:** Windows-Taste drücken, `PowerShell` eingeben und mit Enter öffnen. Alle Befehle dieser Anleitung sind für **PowerShell** gedacht, nicht für die klassische Eingabeaufforderung (`cmd`). Prüfe das an der Zeile `PS C:\...>` vor dem Cursor.
- Ein Kraken-Konto mit freiem Guthaben in der Quotewährung. Plane mindestens den Betrag von `MAX_INVESTMENT` plus Gebühren ein.
- Optional ein Telegram-Konto für Statusmeldungen.

### 1. Git und Docker Desktop installieren

PowerShell als Administrator öffnen (Rechtsklick auf PowerShell, „Als Administrator ausführen“):

```powershell
winget install --id Git.Git -e
winget install --id Docker.DockerDesktop -e
```

Rechner neu starten, Docker Desktop öffnen, Lizenz bestätigen und warten, bis die Engine läuft. Danach eine **neue**, normale PowerShell öffnen und prüfen:

```powershell
git --version
docker version
docker compose version
```

Alle drei Befehle müssen eine Version anzeigen. `docker version` darf bei `Server` keinen Fehler melden. Fehlt WSL2, bietet Docker Desktop die Installation an.

### 2. Kraken-API-Schlüssel anlegen

In Kraken unter **Einstellungen → API → Schlüssel erstellen** einen **eigenen** Schlüssel für diesen Bot anlegen (Anleitung von Kraken: <a href="https&#58;//support.kraken.com/hc/en-us/articles/360000919966-How-to-create-an-API-key">How to create an API key</a>).

| Zweck | Rechte aktivieren |
| --- | --- |
| Dry-Run (keine Orders) | `Query Funds`, `Query Open Orders & Trades`, `Query Closed Orders & Trades`, `Access WebSocket API` |
| Live-Betrieb | zusätzlich `Create & Modify Orders` und `Cancel/Close Orders` |

<div align="center">
  <img src="doc/_static/images/kraken_api_key_permissions.png?raw=true" alt="Rechte des API-Schlüssels" width="700">
  <br>
  <em>Abbildung 2: Rechte des API-Schlüssels (Abbildung aus dem Originalprojekt; maßgeblich ist die Tabelle oben)</em>
</div>

**Auszahlungsrechte (`Withdraw Funds`) bleiben immer aus.** Eine IP-Beschränkung des Schlüssels ist empfehlenswert. Verwende pro Bot einen eigenen Schlüssel und trage Schlüssel nie in Dateien, Git oder Chats ein.

### 3. Telegram einrichten (optional)

1. In Telegram bei `@BotFather` den Befehl `/newbot` ausführen und den Token privat speichern.
2. Deinem neuen Bot **einmal `/start` schreiben**, sonst darf er dir nicht antworten.
3. Token und Chat-ID in PowerShell setzen und testen (die Werte gelten nur in diesem Fenster):

```powershell
$s = Read-Host 'Telegram Bot Token' -AsSecureString
$t = [System.Net.NetworkCredential]::new('', $s).Password.Trim().Trim('"').Trim("'")
if ($t -like 'bot*') { $t = $t.Substring(3) }
$env:INFINITY_GRID_RUN_TELEGRAM_TOKEN = $t

# Telegram-Adresse mit Token (nicht ausgeben oder weitergeben)
$tg = 'https:' + '//api.telegram.org/bot' + $t

try { (Invoke-RestMethod "$tg/getMe").result | Select-Object id, username } catch { 'Token ungueltig: ' + $_.ErrorDetails.Message }

# Chat-ID anzeigen (nach /start an den Bot)
(Invoke-RestMethod "$tg/getUpdates").result | ForEach-Object { $_.message.chat.id } | Select-Object -Unique

$env:INFINITY_GRID_RUN_TELEGRAM_CHAT_ID = (Read-Host 'Chat-ID (nur die Zahl)').Trim()
try { Invoke-RestMethod -Method Post -Uri "$tg/sendMessage" -Body @{ chat_id = $env:INFINITY_GRID_RUN_TELEGRAM_CHAT_ID; text = 'Test vom Bot' } | Out-Null; 'Telegram OK' } catch { 'Telegram-Fehler: ' + $_.ErrorDetails.Message }
```

Fehlermeldung `404 Not Found` bedeutet: Der Token ist falsch. `chat not found` bedeutet: Chat-ID falsch oder dem Bot wurde noch nie geschrieben.

### 4. Code herunterladen

```powershell
$repo = 'https:' + '//github.com/xendetor/infinity-grid.git'
$dir  = Join-Path $env:USERPROFILE 'infinity-grid'
git clone $repo $dir
cd $dir
git log -1 --format='%h %s'
```

`$env:USERPROFILE` ist dein Windows-Benutzerordner. Für den Benutzer `Max` landet der Bot also in `C:\Users\Max\infinity-grid`. Den Ordner legt `git clone` selbst an, er darf noch nicht existieren. Willst du einen anderen Ort, ersetze die zweite Zeile, zum Beispiel durch `$dir = 'D:\Bots\infinity-grid'`.

Alle weiteren Schritte führst du **in diesem Ordner** aus. Hast du später ein neues PowerShell-Fenster geöffnet, wechselst du mit `cd (Join-Path $env:USERPROFILE 'infinity-grid')` dorthin zurück (oder mit `cd $dir`, falls du einen eigenen Pfad gewählt hast, den du dann neu setzen musst).

Für reproduzierbare Läufe kannst du zusätzlich einen getesteten Commit auschecken (`git checkout <SHA>`). Der Standardbranch enthält die neue Strategie.

### 5. Handelswerte prüfen

Alle Werte stehen in `docker-compose.yaml` unter `services.infinity-grid.environment`. Die mitgelieferten Werte sind ein Beispiel, keine Empfehlung:

| Wert | Beispiel |
| --- | --- |
| Paar | BTC / EUR |
| Betrag pro Order | 10 |
| Offene Kauforders | 5 |
| Investitionslimit | 70 |
| Grid-Intervall | 0,02 (2 %) |
| Gewinnziel / Trailing-Abstand | 4,0 % / 0,5 % |

Bearbeite die Datei mit `notepad .\docker-compose.yaml`, falls du etwas ändern willst. Prüfe vor echtem Handel Mindestmenge (`ordermin`), Mindestwert (`costmin`) und Gebühren des Paares bei Kraken.

### 6. Zuerst im Dry-Run testen (keine Orders)

Der Standard ist `command: ["dry-run"]`. Setze Kraken-Schlüssel (Schritt 2, nur Leserechte plus WebSocket) und starte:

```powershell
$env:INFINITY_GRID_API_PUBLIC_KEY = (Read-Host 'Kraken API Key').Trim()
$k = Read-Host 'Kraken API Secret' -AsSecureString
$env:INFINITY_GRID_API_SECRET_KEY = [System.Net.NetworkCredential]::new('', $k).Password.Trim()

docker compose -p ig-dry up -d --build
docker compose -p ig-dry logs -f infinity-grid
```

Im Log sollten Ticker-Abonnement und `Algorithm is ready to trade!` erscheinen. Der Dry-Run legt keine Orders an und simuliert keine Füllungen. Beenden mit `Strg+C` (nur die Loganzeige) und dann:

```powershell
docker compose -p ig-dry down
```

### 7. Live-Betrieb starten

Der Live-Betrieb legt **echte Orders** an. Nutze dafür ein eigenes Compose-Projekt (frische Datenbank) und den Schlüssel mit Handelsrechten.

```powershell
# Modus in der Compose-Datei auf live stellen und prüfen
(Get-Content docker-compose.yaml -Raw) -replace 'command: \["dry-run"\]','command: ["live"]' | Set-Content docker-compose.yaml -Encoding ascii -NoNewline
Select-String -Path docker-compose.yaml -Pattern 'command:'

# Zugangsdaten nur für diese Sitzung setzen (Schlüssel mit Handelsrechten)
$env:INFINITY_GRID_API_PUBLIC_KEY = (Read-Host 'Kraken API Key').Trim()
$k = Read-Host 'Kraken API Secret' -AsSecureString
$env:INFINITY_GRID_API_SECRET_KEY = [System.Net.NetworkCredential]::new('', $k).Password.Trim()
# (Telegram-Variablen aus Schritt 3 müssen im selben Fenster gesetzt sein)

# Starten und Log ansehen
docker compose -p ig-live-btc-eur up -d --build
docker compose -p ig-live-btc-eur logs -f infinity-grid
```

`Select-String` muss `command: ["live"]` zeigen. Erwartet im Log: `LIVE native trailing enabled ...` und `Algorithm is ready to trade!`. In Kraken erscheinen unter **Offene Orders** die gestaffelten Limit-Käufe, aber noch keine Verkaufsorder. In Telegram kommt die erste Statusmeldung mit `LIVE`.

### 8. Automatischer Neustart (optional)

Standardmäßig startet der Container nur nach einem Absturz neu (bis zu 5 Mal). Für einen Start auch nach Neustart von Docker oder Rechner:

```powershell
docker ps -a --format '{{.Names}}  {{.Status}}'
docker update --restart unless-stopped ig-live-btc-eur-infinity-grid-1
docker inspect -f '{{.HostConfig.RestartPolicy.Name}}' ig-live-btc-eur-infinity-grid-1
```

Zusätzlich in Docker Desktop **Start Docker Desktop when you sign in** aktivieren. Zurücknehmen:

```powershell
docker update --restart no ig-live-btc-eur-infinity-grid-1
```

Hinweis: Die Zugangsdaten sind im Container hinterlegt und für Benutzer mit Docker-Zugriff lesbar. Ein späteres `docker compose up` in einer Sitzung ohne gesetzte Variablen erzeugt den Container mit Platzhaltern neu und der Bot bricht mit Exit-Code 78 ab. Zum erneuten Starten eines vorhandenen Containers nutze `docker start <Name>`.

## Konfiguration

Alle Optionen kommen über Umgebungsvariablen (`docker-compose.yaml`). Die vollständige Liste liefert `infinity-grid run --help`.

**Neu in diesem Fork**

| Variable | Bedeutung | Standard |
| --- | --- | --- |
| `INFINITY_GRID_RUN_STRATEGY` | `GridHODL_DynamicTrailing` wählt die neue Strategie | – |
| `INFINITY_GRID_RUN_PROFIT_TARGET_PERCENT` | Gewinnziel in Prozent, ab dem der Trailing-Stop angelegt wird | `4.0` |
| `INFINITY_GRID_RUN_TRAILING_DISTANCE_PERCENT` | Abstand des Trailing-Stops vom Hoch in Prozent (zwischen 0 und 100) | `0.5` |
| `INFINITY_GRID_TRAILING_STATUS_INTERVAL_SECONDS` | Sekunden zwischen den Telegram-Statusmeldungen, `0` schaltet sie ab (Minimum 60) | `3600` |
| `INFINITY_GRID_TRAILING_LIVE_ORDERS` | Wird **nur** vom Live-Zweig des Compose-Entrypoints gesetzt. Nicht manuell setzen. | – |

**Wichtige Optionen des Original-Bots**

| Variable | Bedeutung |
| --- | --- |
| `INFINITY_GRID_API_PUBLIC_KEY` / `INFINITY_GRID_API_SECRET_KEY` | Kraken-API-Schlüssel (aus der Shell, nicht in die Datei schreiben) |
| `INFINITY_GRID_RUN_EXCHANGE` | Börse, aktuell `Kraken` |
| `INFINITY_GRID_RUN_NAME` | Name der Instanz |
| `INFINITY_GRID_RUN_USERREF` | Positive Ganzzahl zur Kennzeichnung der Orders. Pro Bot eindeutig. |
| `INFINITY_GRID_RUN_BASE_CURRENCY` / `INFINITY_GRID_RUN_QUOTE_CURRENCY` | Handelspaar, z. B. `BTC` / `EUR` |
| `INFINITY_GRID_RUN_AMOUNT_PER_GRID` | Betrag pro Kauf in der Quotewährung |
| `INFINITY_GRID_RUN_INTERVAL` | Abstand zwischen den Orders, `0.02` entspricht 2 % |
| `INFINITY_GRID_RUN_N_OPEN_BUY_ORDERS` | Anzahl gleichzeitig offener Kauforders |
| `INFINITY_GRID_RUN_MAX_INVESTMENT` | Obergrenze des verwalteten Investments |
| `INFINITY_GRID_RUN_FEE` | Eigene Gebühr (Bruchteil, z. B. `0.0026`) für die Mengenberechnung |
| `INFINITY_GRID_RUN_TELEGRAM_TOKEN` / `..._CHAT_ID` / `..._THREAD_ID` | Telegram-Benachrichtigungen (in Compose als Durchreichung aus der Shell ohne Wert) |
| `INFINITY_GRID_RUN_DB_*` / `INFINITY_GRID_RUN_SQLITE_FILE` | Datenbank (PostgreSQL oder SQLite) |
| `INFINITY_GRID_RUN_SKIP_PRICE_TIMEOUT` | Beendet den Bot nicht, wenn lange kein Preisupdate kommt (für selten gehandelte Werte) |

Zum Hintergrund: `MAX_INVESTMENT` ist kein Verlustlimit und kein kontoweites Limit. Der Bot kauft nur, solange Engagement plus eine weitere Order samt Gebühr unter dem Wert bleibt. Bei 10 € pro Order und `MAX_INVESTMENT: 70` bedeutet das in der Praxis bis zu 6 gleichzeitig gebundene Einheiten.

## Betrieb und Überwachung

```powershell
docker compose -p ig-live-btc-eur ps                              # Status
docker compose -p ig-live-btc-eur logs --tail 100 infinity-grid   # letzte Logzeilen
docker compose -p ig-live-btc-eur stop infinity-grid              # Bot anhalten
```

- **Anhalten storniert nichts bei Kraken.** Offene Kauforders und laufende Trailing-Verkäufe bleiben dort aktiv. Einzelne Orders storniert du in Kraken.
- **Nie** `docker compose ... down --volumes` ausführen. Das löscht die Positionsdatenbank.
- Eine Statusmeldung in Telegram bestätigt nach jedem Start, dass der Bot läuft.
- Der Bot verwaltet nur Orders, die er selbst angelegt hat. Verkäufe und Folgekäufe erkennt er an der Client-Order-ID.
- Der Metrik-Endpunkt `127.0.0.1:8080/status` meldet den Zustand `RUNNING` und dient dem Container-Healthcheck.

### Überwachung bei Kraken

Orders und Positionen siehst und verwaltest du auch in der Kraken-Oberfläche. Du kannst dort Orders stornieren, der Bot verwaltet aber nur Orders, die er selbst angelegt hat.

<div align="center">
  <img src="doc/_static/images/kraken_dashboard.png?raw=true" alt="Orders in der Kraken-Weboberfläche" width="800">
  <br>
  <em>Abbildung 3: Orders in der Kraken-Weboberfläche (Abbildung aus dem Originalprojekt)</em>
</div>

### Überwachung per Telegram

Der Originalbot sendet Benachrichtigungen über Telegram:

<div align="center">
  <img src="doc/_static/images/telegram_update.png?raw=true" alt="Telegram-Benachrichtigungen" height="500">
  <br>
  <em>Abbildung 4: Telegram-Benachrichtigungen des Originalbots (Abbildung aus dem Originalprojekt)</em>
</div>

Zusätzlich sendet diese Strategie die stündliche Statusmeldung. Sie ist so aufgebaut (Beispielwerte):

```text
📊 Dynamic Trailing BTC/EUR (BTC/EUR), LIVE
├ Kurs: 41600.00 EUR
├ Offene Kauforders: 4
├ Positionen: 2 (open: 1, watching: 1), gehalten 0.00050000 BTC
├ Engagement: 59.80 / 70.00 EUR
├ Nächstes Ziel (Trailing-Start): 41600.00 EUR (+4.00 %)
└ Aktive Trailing-Verkäufe bei Kraken: 1
```

„gehalten“ ist die Menge der noch nicht verkauften Positionen, keine angesammelte Basiswährung.

Bei unklarer Verkaufsbestätigung oder einem Verkauf mit Restmenge erscheint zusätzlich eine Warnzeile mit ⚠️.

## Sicherheitsmechanismen

- **Zwei Schlüssel für echte Orders:** Es werden nur dann Orders gesendet, wenn der Bot ohne `--dry-run` läuft **und** `INFINITY_GRID_TRAILING_LIVE_ORDERS=enabled` gesetzt ist. Diese Variable setzt ausschließlich der `live`-Zweig des Compose-Entrypoints, nachdem er echte API-Schlüssel gefunden hat.
- **Dry-Run ist Standard.** Leere, unbekannte oder zusätzliche Argumente beendet der Entrypoint mit Exit-Code 64. Fehlende Schlüssel im Live-Modus beenden ihn mit Exit-Code 78.
- **Keine blinde Wiederholung:** Eine verlorene Antwort oder nicht gefundene Order gilt nicht als nie angenommen. Der Bot bleibt dann im Zustand `UNKNOWN`, sendet keine Ersatzorder und gleicht mit Kraken ab. Das Raster pausiert währenddessen.
- **Keine Doppelzählung:** Wiederholte oder verspätete Ereignisse zählen gefüllte Mengen nur einmal.
- **Teilfüllung ist kein Verkauf:** Folgekäufe entstehen erst nach vollständig bestätigter Ausführung. Ein beendeter Verkauf mit Restmenge wird gemeldet und nicht automatisch ersetzt.
- **Kein lokaler Marktverkauf:** Native Verkaufsereignisse laufen nie durch den normalen GridHODL-Verkaufspfad.
- **Startprüfung der Mindestmenge** (siehe Funktionen).
- **Keine Geheimnisse in Dateien:** Schlüssel und Telegram-Token werden nur aus der Shell durchgereicht.

## Fehlersuche

| Meldung / Symptom | Ursache und Lösung |
| --- | --- |
| `Live mode requires a real Kraken API ...` (Exit 78) | Die Schlüssel fehlen im selben PowerShell-Fenster. Schritt 7 wiederholen. |
| `Live start refused ... ordermin` | Betrag pro Order zu klein. Die Meldung nennt den nötigen Mindestbetrag. |
| Fehler zu Berechtigungen | In Kraken das fehlende Recht aktivieren (siehe Schritt 2). |
| Docker-Verbindungsfehler | Docker Desktop läuft nicht oder die Engine ist noch nicht bereit. |
| `git clone` meldet „already exists“ | Der Zielordner existiert schon. Anderen Ordnernamen in `$dir` wählen oder den vorhandenen Ordner verwenden. |
| Befehle wie `$env:...` funktionieren nicht | Du bist in der Eingabeaufforderung (`cmd`). PowerShell öffnen (siehe Schritt 0). |
| Telegram: `404 Not Found` | Token falsch (Leerzeichen, Anführungszeichen oder Präfix `bot`). |
| Telegram: `chat not found` | Chat-ID falsch oder dem Bot nie `/start` geschrieben. |
| Keine Statusmeldung nach dem Start | Telegram-Variablen im selben Fenster setzen und den Container neu erstellen. Das Log zeigt, ob Telegram abgelehnt hat. |
| `Could not find order ... Retry 3/3` | Kraken antwortet langsam. Container neu starten, der Abgleich findet die Order danach. |
| Mehrere Bots mit demselben Schlüssel | Fehler `Invalid nonce`. Pro Bot einen eigenen API-Schlüssel und eine eigene `USERREF` verwenden. |

## Weitere Strategien

Die ursprünglichen Strategien bleiben unverändert wählbar. Ausführliche Erklärungen stehen in der <a href="https&#58;//infinity-grid.readthedocs.io/en/stable/">Dokumentation des Originalprojekts</a>.

| `INFINITY_GRID_RUN_STRATEGY` | Kurzbeschreibung |
| --- | --- |
| `GridHODL` | Käufe unter dem Kurs. Nach jedem Kauf folgt ein Verkauf mit festem Aufschlag, wobei ein Teil der Basiswährung angesammelt wird. |
| `GridSell` | Wie GridHODL, verkauft aber je Zyklus die komplette gekaufte Menge. |
| `SWING` | GridHODL-Variante, die bei steigenden Kursen auch vorhandene Bestände verkaufen kann. Mit Vorsicht verwenden. |
| `cDCA` | Gestaffelte Käufe bei festen Kursintervallen, keine Verkäufe. |
| `GridHODL_DynamicTrailing` | Neu: Käufe wie GridHODL, aber Verkauf der kompletten gekauften Menge (wie GridSell) über einen nativen Kraken-Trailing-Stop ab Gewinnziel. Sammelt keine Basiswährung an. |

## Tests und CI

Auf jedem Push in den Entwicklungsbranch laufen GitHub-Actions-Checks ohne Zugang zu Kraken:

- **Full Regression** und **Trailing Regression**: komplette Testsuite sowie gezielte Trailing-Tests.
- **Compose-Smoke-Test**: baut das Image und prüft den Entrypoint offline (Dry-Run, Live-Sperre, Exit-Codes 64 und 78, Live-Markierung).
- **PostgreSQL-Neustartzyklus**: echte Strategie und echte PostgreSQL, Kraken wird simuliert. Abgedeckt sind Aktivierung bei +4 %, Trailing-Offset `+0.5%`, Teil- und Doppelfüllungen, verlorene Bestätigungen, Neustarts, genau ein Folgekauf sowie ein Szenario mit fünf Positionen und 70-€-Limit.

Zusätzlich liegt ein schreibgeschützter Kraken-Verbindungstest in `scripts/kraken_readonly_preflight.py` (siehe `doc/trailing-live-preflight.md`). Er ruft weder `AddOrder` noch `CancelOrder` auf.

## Bekannte Grenzen

- Es gibt **keinen automatisierten Test gegen die echte Kraken-API**. Die Kraken-Seite ist in den Tests simuliert.
- **Kein Stop-Loss.** Positionen werden bis zum Gewinnziel gehalten.
- **Keine Ansammlung von Basiswährung.** Anders als `GridHODL` verkauft diese Strategie die komplette Position. Der Gewinn liegt in der Quotewährung, die Menge an BTC oder ETH wächst dadurch nicht.
- Ein Trailing-Stop wird zum Marktpreis ausgeführt. Der Erlös kann unter dem Ziel liegen, und es fallen Gebühren an.
- Wird eine Kauforder nach einer Teilfüllung storniert, wird die Restmenge nicht per Trailing verkauft. Der Bot meldet nur eine Warnung.
- Der Bot verwaltet ein Handelspaar pro Prozess. Für weitere Paare eigenes Compose-Projekt, eigene `USERREF` und eigenen API-Schlüssel verwenden.
- Ein Container-Stopp storniert keine bei Kraken liegenden Orders.

## Herkunft und Lizenz

Der Bot und die ursprünglichen Strategien stammen von <a href="https&#58;//github.com/btschwertfeger/infinity-grid">Benjamin T. Schwertfeger</a>. Die Strategie `GridHODL_DynamicTrailing`, die Compose-Betriebsmodi, die Telegram-Statusmeldung und die zugehörigen Tests wurden in diesem Fork ergänzt. Die Änderungen gegenüber dem Stand des Forks vor der Erweiterung stehen im [CHANGELOG](CHANGELOG.md). Die Lizenzbedingungen stehen in der Datei `LICENSE`.
