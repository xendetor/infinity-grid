<p align="center">
  <a href="README.md"><img src="doc/_static/images/flag_de.svg" alt="🇩🇪" height="16"> Deutsch</a>
  &nbsp;|&nbsp;
  <a href="README.en.md"><img src="doc/_static/images/flag_gb.svg" alt="🇬🇧" height="16"> <b>English</b></a>
</p>

# Infinity Grid with native Kraken trailing stop (`GridHODL_DynamicTrailing`)

This repository is a fork of <a href="https&#58;//github.com/btschwertfeger/infinity-grid">btschwertfeger/infinity-grid</a>, a grid trading bot for Kraken Spot. The fork adds one more strategy, **`GridHODL_DynamicTrailing`**. The **buy side** works like `GridHODL`: staggered limit buys as the price falls. The **sell side** is different: the strategy places **no fixed sell order**. Instead it waits until a position reaches a profit target (default: +4 %) and then hands the sale over to a **native Kraken trailing stop** (default: 0.5 % distance). This lets a rally continue beyond the profit target.

**Important: the sell volume.** The strategy sells **the complete bought (executed) volume** of each position. In this respect it behaves like `GridSell` and **not** like `GridHODL`: no base currency (for example BTC or ETH) is accumulated, and after the sale the proceeds are entirely in the quote currency (for example EUR).

The core features of the original bot (GridHODL, GridSell, SWING, cDCA, database, Telegram, metrics endpoint) are preserved. The new strategy is an addition and does not replace any existing one.

> ⚠️ **Disclaimer:** This software trades with real money as soon as you start live mode. It is a private project, not affiliated with Kraken (Payward Ltd.), and comes without any warranty. There is no stop-loss: if the price falls after a purchase, the position is held. Only use amounts you can afford to lose. By using this software you release the authors from any liability.

**Contents**

- [Core idea: grid trading](#core-idea-grid-trading)
- [Features of the new strategy](#features-of-the-new-strategy)
- [How one cycle works](#how-one-cycle-works)
- [Quick start on Windows (PowerShell)](#quick-start-on-windows-powershell)
- [Configuration](#configuration)
- [Operation and monitoring](#operation-and-monitoring)
- [Safety mechanisms](#safety-mechanisms)
- [Troubleshooting](#troubleshooting)
- [Other strategies](#other-strategies)
- [Tests and CI](#tests-and-ci)
- [Known limitations](#known-limitations)
- [Origin and license](#origin-and-license)

## Core idea: grid trading

Grid trading takes advantage of price swings: the bot places a series of buy and sell orders at fixed intervals (the "grid"), buying when the price falls and selling when it rises. The intervals shift with the price, so the bot keeps working without manual intervention. Every trade uses the same amount in the quote currency (for example 10 € per order), which spreads the risk across several price levels.

<div align="center">
  <img src="doc/_static/images/grid_trading_visualized.png?raw=true" alt="Buying low and selling high in volatile markets" width="800">
  <br>
  <em>Figure 1: Buying low and selling high in volatile markets (figure from the original project; the currency pairs are for illustration only)</em>
</div>

The new strategy in this fork only changes the **sell side**: instead of a fixed markup it uses a native Kraken trailing stop and sells the **complete bought volume**. This is how it differs from the two original strategies it follows on the buy side:

| | `GridHODL` | `GridSell` | `GridHODL_DynamicTrailing` |
| --- | --- | --- | --- |
| Buy | staggered limit buys | staggered limit buys | staggered limit buys (GridHODL logic) |
| Type of sale | limit order with a fixed markup | limit order with a fixed markup | native trailing stop from the profit target |
| Sell volume | calculated from the amount per order and the sell price, so smaller than the bought volume | complete bought volume | complete bought volume |
| Base currency accumulates | yes, the remainder stays | no | no |
| Proceeds | quote currency plus accumulated base currency | quote currency | quote currency |

## Features of the new strategy

| Feature | Short explanation |
| --- | --- |
| Staggered buy orders | Up to `N_OPEN_BUY_ORDERS` limit buys (post-only), each one grid interval lower. Every buy uses the same amount in the quote currency. |
| One position per buy | Every confirmed buy is stored as its own position with its own entry price and its own target. |
| No sell before the target | Until the profit target is reached there is no sell order at Kraken. The bot only watches the price. |
| Native trailing stop | At the profit target (default +4 % over the entry price) the bot places a Kraken `trailing-stop` order with offset `+0.5%` for the volume of that position. |
| Sell volume | Each position sells **exactly the bought (executed) volume**, like `GridSell`. Unlike `GridHODL`, no base currency is left over and none is accumulated. |
| Reconciliation with Kraken | Partial fills, duplicate events, expiry and cancellation are reconciled with the order state at Kraken. Filled volume is never counted twice. |
| Exactly one follow-up buy | Only after a fully confirmed sale does the existing GridHODL logic place exactly one new buy. If there is no free slot in the grid or the investment limit is reached, it is deferred. |
| Restart-safe | Positions and order intents are stored in the database (PostgreSQL or SQLite). After a restart the bot reconciles instead of re-sending. |
| Stable order reference | Sells and follow-up buys carry a client order ID derived from the position, so a lost response does not lead to duplicate orders. |
| Investment limit | `MAX_INVESTMENT` counts open buy orders plus unsold positions at cost. |
| Start-up check | In live mode the bot aborts if the amount per order is below Kraken's minimum volume (`ordermin`, plus a 5 % margin). |
| Telegram status | A status message shortly after start, then hourly (configurable): price, orders, positions, exposure, next target, warnings. The messages are currently in German. |
| One switch for the mode | `docker-compose.yaml` contains `command: ["dry-run"]` (default) or `["live"]`. All values live in this one file. |

## How one cycle works

Example values: price 50,000 €, interval 2 %, target 4 %, distance 0.5 %.

1. **Buy:** The bot places a limit buy order at about 49,020 € (2 % below the price). More buys follow, each 2 % lower, until `N_OPEN_BUY_ORDERS` is reached.
2. **Fill:** When a buy is completely filled, the bot stores the position with entry price and the executed volume. **No** sell order is placed.
3. **Activation:** When the price reaches 4 % above the entry (here about 50,980 €), the bot places a native trailing-stop sell order for exactly that position. The trigger follows the highest price after the order was accepted, minus 0.5 %.
4. **Sale:** When the price falls by the distance from its high, Kraken sells **the complete bought volume** at market price. No base currency is kept back (unlike `GridHODL`). If the price turns around right after the target, the sale can end below +4 % (around +3.5 %). Fees come on top.
5. **Follow-up buy:** After a fully confirmed sale the bot places exactly one new buy through the GridHODL logic.

With several positions each one runs independently: its own target, its own trailing order.

## Quick start on Windows (PowerShell)

This section takes you from a fresh computer to a running bot. Copy only the commands in the code blocks, not the explanations next to them. Lines starting with `#` are comments.

### 0. Prerequisites

- Windows 10 or 11 and a computer that stays on (disable sleep and standby).
- **PowerShell:** press the Windows key, type `PowerShell` and press Enter. All commands in this guide are meant for **PowerShell**, not for the classic Command Prompt (`cmd`). You can tell by the `PS C:\...>` prefix in front of the cursor.
- A Kraken account with free balance in the quote currency. Plan for at least the amount of `MAX_INVESTMENT` plus fees.
- Optionally a Telegram account for status messages.

### 1. Install Git and Docker Desktop

Open PowerShell as administrator (right-click PowerShell, "Run as administrator"):

```powershell
winget install --id Git.Git -e
winget install --id Docker.DockerDesktop -e
```

Restart the computer, open Docker Desktop, accept the license and wait until the engine is running. Then open a **new**, normal PowerShell and check:

```powershell
git --version
docker version
docker compose version
```

All three commands must show a version. `docker version` must not report an error under `Server`. If WSL2 is missing, Docker Desktop offers to install it.

### 2. Create the Kraken API key

In Kraken go to **Settings → API → Create key** and create a **dedicated** key for this bot (Kraken's guide: <a href="https&#58;//support.kraken.com/hc/en-us/articles/360000919966-How-to-create-an-API-key">How to create an API key</a>).

| Purpose | Permissions to enable |
| --- | --- |
| Dry run (no orders) | `Query Funds`, `Query Open Orders & Trades`, `Query Closed Orders & Trades`, `Access WebSocket API` |
| Live trading | additionally `Create & Modify Orders` and `Cancel/Close Orders` |

<div align="center">
  <img src="doc/_static/images/kraken_api_key_permissions.png?raw=true" alt="Required API key permissions" width="700">
  <br>
  <em>Figure 2: API key permissions (figure from the original project; the table above is authoritative)</em>
</div>

**Withdrawal permissions (`Withdraw Funds`) always stay off.** Restricting the key to your IP address is recommended. Use one key per bot and never put keys into files, Git or chats.

### 3. Set up Telegram (optional)

1. In Telegram, send `/newbot` to `@BotFather` and store the token privately.
2. **Send `/start` to your new bot once**, otherwise it is not allowed to write to you.
3. Set token and chat ID in PowerShell and test them (the values only apply to this window):

```powershell
$s = Read-Host 'Telegram Bot Token' -AsSecureString
$t = [System.Net.NetworkCredential]::new('', $s).Password.Trim().Trim('"').Trim("'")
if ($t -like 'bot*') { $t = $t.Substring(3) }
$env:INFINITY_GRID_RUN_TELEGRAM_TOKEN = $t

# Telegram address including the token (do not print or share it)
$tg = 'https:' + '//api.telegram.org/bot' + $t

try { (Invoke-RestMethod "$tg/getMe").result | Select-Object id, username } catch { 'Invalid token: ' + $_.ErrorDetails.Message }

# Show the chat ID (after sending /start to the bot)
(Invoke-RestMethod "$tg/getUpdates").result | ForEach-Object { $_.message.chat.id } | Select-Object -Unique

$env:INFINITY_GRID_RUN_TELEGRAM_CHAT_ID = (Read-Host 'Chat ID (number only)').Trim()
try { Invoke-RestMethod -Method Post -Uri "$tg/sendMessage" -Body @{ chat_id = $env:INFINITY_GRID_RUN_TELEGRAM_CHAT_ID; text = 'Test from the bot' } | Out-Null; 'Telegram OK' } catch { 'Telegram error: ' + $_.ErrorDetails.Message }
```

The error `404 Not Found` means the token is wrong. `chat not found` means the chat ID is wrong or you never wrote to the bot.

### 4. Download the code

```powershell
$repo = 'https:' + '//github.com/xendetor/infinity-grid.git'
$dir  = Join-Path $env:USERPROFILE 'infinity-grid'
git clone $repo $dir
cd $dir
git log -1 --format='%h %s'
```

`$env:USERPROFILE` is your Windows user folder. For the user `Max` the bot ends up in `C:\Users\Max\infinity-grid`. `git clone` creates the folder itself, so it must not exist yet. If you want a different location, replace the second line, for example with `$dir = 'D:\Bots\infinity-grid'`.

You run all following steps **in this folder**. If you open a new PowerShell window later, change back with `cd (Join-Path $env:USERPROFILE 'infinity-grid')` (or with `cd $dir` if you chose your own path, which you then have to set again).

For reproducible runs you can additionally check out a tested commit (`git checkout <SHA>`). The default branch contains the new strategy.

### 5. Check the trading values

All values are in `docker-compose.yaml` under `services.infinity-grid.environment`. The shipped values are an example, not a recommendation:

| Value | Example |
| --- | --- |
| Pair | BTC / EUR |
| Amount per order | 10 |
| Open buy orders | 5 |
| Investment limit | 70 |
| Grid interval | 0.02 (2 %) |
| Profit target / trailing distance | 4.0 % / 0.5 % |

Edit the file with `notepad .\docker-compose.yaml` if you want to change something. Before real trading, check the pair's minimum volume (`ordermin`), minimum cost (`costmin`) and fees at Kraken.

### 6. Test in dry run first (no orders)

The default is `command: ["dry-run"]`. Set the Kraken key (step 2, read permissions plus WebSocket only) and start:

```powershell
$env:INFINITY_GRID_API_PUBLIC_KEY = (Read-Host 'Kraken API Key').Trim()
$k = Read-Host 'Kraken API Secret' -AsSecureString
$env:INFINITY_GRID_API_SECRET_KEY = [System.Net.NetworkCredential]::new('', $k).Password.Trim()

docker compose -p ig-dry up -d --build
docker compose -p ig-dry logs -f infinity-grid
```

The log should show the ticker subscription and `Algorithm is ready to trade!`. The dry run places no orders and does not simulate fills. Stop the log view with `Ctrl+C` (this only stops the display), then:

```powershell
docker compose -p ig-dry down
```

### 7. Start live trading

Live trading places **real orders**. Use a separate Compose project (fresh database) and the key with trading permissions.

```powershell
# Switch the mode in the Compose file to live and check it
(Get-Content docker-compose.yaml -Raw) -replace 'command: \["dry-run"\]','command: ["live"]' | Set-Content docker-compose.yaml -Encoding ascii -NoNewline
Select-String -Path docker-compose.yaml -Pattern 'command:'

# Set the credentials for this session only (key with trading permissions)
$env:INFINITY_GRID_API_PUBLIC_KEY = (Read-Host 'Kraken API Key').Trim()
$k = Read-Host 'Kraken API Secret' -AsSecureString
$env:INFINITY_GRID_API_SECRET_KEY = [System.Net.NetworkCredential]::new('', $k).Password.Trim()
# (the Telegram variables from step 3 must be set in the same window)

# Start and watch the log
docker compose -p ig-live-btc-eur up -d --build
docker compose -p ig-live-btc-eur logs -f infinity-grid
```

`Select-String` must show `command: ["live"]`. Expected in the log: `LIVE native trailing enabled ...` and `Algorithm is ready to trade!`. At Kraken the staggered limit buys appear under **Open Orders**, but no sell order yet. Telegram sends the first status message marked `LIVE`.

### 8. Automatic restart (optional)

By default the container only restarts after a crash (up to 5 times). To also start after a Docker or computer restart:

```powershell
docker ps -a --format '{{.Names}}  {{.Status}}'
docker update --restart unless-stopped ig-live-btc-eur-infinity-grid-1
docker inspect -f '{{.HostConfig.RestartPolicy.Name}}' ig-live-btc-eur-infinity-grid-1
```

Additionally enable **Start Docker Desktop when you sign in** in Docker Desktop. To undo:

```powershell
docker update --restart no ig-live-btc-eur-infinity-grid-1
```

Note: the credentials are stored in the container and are readable by users with Docker access. A later `docker compose up` in a session without the variables set re-creates the container with placeholders, and the bot aborts with exit code 78. To start an existing container again use `docker start <name>`.

## Configuration

All options are passed as environment variables (`docker-compose.yaml`). The full list is available via `infinity-grid run --help`.

**New in this fork**

| Variable | Meaning | Default |
| --- | --- | --- |
| `INFINITY_GRID_RUN_STRATEGY` | `GridHODL_DynamicTrailing` selects the new strategy | – |
| `INFINITY_GRID_RUN_PROFIT_TARGET_PERCENT` | Profit target in percent at which the trailing stop is placed | `4.0` |
| `INFINITY_GRID_RUN_TRAILING_DISTANCE_PERCENT` | Distance of the trailing stop from the high in percent (between 0 and 100) | `0.5` |
| `INFINITY_GRID_TRAILING_STATUS_INTERVAL_SECONDS` | Seconds between Telegram status messages, `0` disables them (minimum 60) | `3600` |
| `INFINITY_GRID_TRAILING_LIVE_ORDERS` | Set **only** by the live branch of the Compose entrypoint. Do not set manually. | – |

**Important options of the original bot**

| Variable | Meaning |
| --- | --- |
| `INFINITY_GRID_API_PUBLIC_KEY` / `INFINITY_GRID_API_SECRET_KEY` | Kraken API keys (from the shell, do not write them into the file) |
| `INFINITY_GRID_RUN_EXCHANGE` | Exchange, currently `Kraken` |
| `INFINITY_GRID_RUN_NAME` | Name of the instance |
| `INFINITY_GRID_RUN_USERREF` | Positive integer that labels the orders. Unique per bot. |
| `INFINITY_GRID_RUN_BASE_CURRENCY` / `INFINITY_GRID_RUN_QUOTE_CURRENCY` | Trading pair, e.g. `BTC` / `EUR` |
| `INFINITY_GRID_RUN_AMOUNT_PER_GRID` | Amount per buy in the quote currency |
| `INFINITY_GRID_RUN_INTERVAL` | Distance between orders, `0.02` means 2 % |
| `INFINITY_GRID_RUN_N_OPEN_BUY_ORDERS` | Number of concurrently open buy orders |
| `INFINITY_GRID_RUN_MAX_INVESTMENT` | Upper limit of the managed investment |
| `INFINITY_GRID_RUN_FEE` | Custom fee (fraction, e.g. `0.0026`) used for volume calculation |
| `INFINITY_GRID_RUN_TELEGRAM_TOKEN` / `..._CHAT_ID` / `..._THREAD_ID` | Telegram notifications (in Compose passed through from the shell without a value) |
| `INFINITY_GRID_RUN_DB_*` / `INFINITY_GRID_RUN_SQLITE_FILE` | Database (PostgreSQL or SQLite) |
| `INFINITY_GRID_RUN_SKIP_PRICE_TIMEOUT` | Do not exit when no price update arrives for a long time (for rarely traded assets) |

Background: `MAX_INVESTMENT` is neither a loss limit nor an account-wide limit. The bot only buys while exposure plus one more order including fee stays below the value. With 10 € per order and `MAX_INVESTMENT: 70` this means in practice up to 6 units tied up at the same time.

## Operation and monitoring

```powershell
docker compose -p ig-live-btc-eur ps                              # status
docker compose -p ig-live-btc-eur logs --tail 100 infinity-grid   # last log lines
docker compose -p ig-live-btc-eur stop infinity-grid              # stop the bot
```

- **Stopping does not cancel anything at Kraken.** Open buy orders and running trailing sells stay active there. You cancel individual orders in Kraken.
- **Never** run `docker compose ... down --volumes`. It deletes the position database.
- A Telegram status message confirms after every start that the bot is running.
- The bot only manages orders it placed itself. It recognizes sells and follow-up buys by their client order ID.
- The metrics endpoint `127.0.0.1:8080/status` reports the state `RUNNING` and is used by the container health check.

### Monitoring at Kraken

You can also see and manage orders and positions in the Kraken interface. You can cancel orders there, but the bot only manages orders it placed itself.

<div align="center">
  <img src="doc/_static/images/kraken_dashboard.png?raw=true" alt="Orders in Kraken's web interface" width="800">
  <br>
  <em>Figure 3: Orders in Kraken's web interface (figure from the original project)</em>
</div>

### Monitoring via Telegram

The original bot sends notifications via Telegram:

<div align="center">
  <img src="doc/_static/images/telegram_update.png?raw=true" alt="Telegram notifications" height="500">
  <br>
  <em>Figure 4: Telegram notifications of the original bot (figure from the original project)</em>
</div>

In addition, this strategy sends the hourly status message. It is structured like this (example values, the text is in German):

```text
📊 Dynamic Trailing BTC/EUR (BTC/EUR), LIVE
├ Kurs: 41600.00 EUR
├ Offene Kauforders: 4
├ Positionen: 2 (open: 1, watching: 1), gehalten 0.00050000 BTC
├ Engagement: 59.80 / 70.00 EUR
├ Nächstes Ziel (Trailing-Start): 41600.00 EUR (+4.00 %)
└ Aktive Trailing-Verkäufe bei Kraken: 1
```

"gehalten" (held) is the volume of the positions that are not sold yet, not accumulated base currency.

If a sale confirmation is unclear or a sale ended with a remainder, an additional warning line with ⚠️ appears.

## Safety mechanisms

- **Two keys for real orders:** Orders are only sent when the bot runs without `--dry-run` **and** `INFINITY_GRID_TRAILING_LIVE_ORDERS=enabled` is set. Only the `live` branch of the Compose entrypoint sets this variable, after it found real API keys.
- **Dry run is the default.** Empty, unknown or additional arguments make the entrypoint exit with code 64. Missing keys in live mode make it exit with code 78.
- **No blind retries:** A lost response or an order that cannot be found is not treated as never accepted. The bot then stays in state `UNKNOWN`, sends no replacement order and reconciles with Kraken. The grid pauses meanwhile.
- **No double counting:** Repeated or late events count filled volume only once.
- **A partial fill is not a sale:** Follow-up buys only happen after a fully confirmed execution. A sale that ended with a remainder is reported and not replaced automatically.
- **No local market sell:** Native sell events never go through the normal GridHODL sell path.
- **Start-up check of the minimum volume** (see features).
- **No secrets in files:** Keys and Telegram token are only passed through from the shell.

## Troubleshooting

| Message / symptom | Cause and solution |
| --- | --- |
| `Live mode requires a real Kraken API ...` (exit 78) | The keys are missing in the same PowerShell window. Repeat step 7. |
| `Live start refused ... ordermin` | Amount per order too small. The message names the required minimum amount. |
| Permission errors | Enable the missing permission in Kraken (see step 2). |
| Docker connection error | Docker Desktop is not running or the engine is not ready yet. |
| `git clone` reports "already exists" | The target folder already exists. Choose a different folder name in `$dir` or use the existing folder. |
| Commands like `$env:...` do not work | You are in the Command Prompt (`cmd`). Open PowerShell (see step 0). |
| Telegram: `404 Not Found` | Wrong token (spaces, quotation marks or a `bot` prefix). |
| Telegram: `chat not found` | Wrong chat ID or you never sent `/start` to the bot. |
| No status message after start | Set the Telegram variables in the same window and re-create the container. The log shows whether Telegram rejected the message. |
| `Could not find order ... Retry 3/3` | Kraken is responding slowly. Restart the container; the reconciliation then finds the order. |
| Several bots with the same key | Error `Invalid nonce`. Use one API key and one `USERREF` per bot. |

## Other strategies

The original strategies remain selectable and unchanged. Detailed explanations are in the <a href="https&#58;//infinity-grid.readthedocs.io/en/stable/">documentation of the original project</a>.

| `INFINITY_GRID_RUN_STRATEGY` | Short description |
| --- | --- |
| `GridHODL` | Buys below the price. After every buy a sell follows with a fixed markup, accumulating part of the base currency. |
| `GridSell` | Like GridHODL, but sells the complete bought volume in each cycle. |
| `SWING` | GridHODL variant that can also sell existing holdings when prices rise. Use with care. |
| `cDCA` | Staggered buys at fixed price intervals, no sells. |
| `GridHODL_DynamicTrailing` | New: buys like GridHODL, but sells the complete bought volume (like GridSell) through a native Kraken trailing stop once the profit target is reached. Does not accumulate base currency. |

## Tests and CI

On every push to the development branch, GitHub Actions checks run without access to Kraken:

- **Full regression** and **trailing regression**: the complete test suite plus targeted trailing tests.
- **Compose smoke test**: builds the image and checks the entrypoint offline (dry run, live lock, exit codes 64 and 78, live marker).
- **PostgreSQL restart cycle**: real strategy and real PostgreSQL, Kraken simulated. Covers activation at +4 %, trailing offset `+0.5%`, partial and duplicate fills, lost confirmations, restarts, exactly one follow-up buy, and a scenario with five positions and a 70 € limit.

In addition there is a read-only Kraken connection test in `scripts/kraken_readonly_preflight.py` (see `doc/trailing-live-preflight.md`). It calls neither `AddOrder` nor `CancelOrder`.

## Known limitations

- There is **no automated test against the real Kraken API**. The Kraken side is simulated in the tests.
- **No stop-loss.** Positions are held until the profit target.
- **No accumulation of base currency.** Unlike `GridHODL`, this strategy sells the complete position. The profit is in the quote currency, so your amount of BTC or ETH does not grow.
- A trailing stop is executed at market price. The proceeds can be below the target, and fees apply.
- If a buy order is cancelled after a partial fill, the remainder is not sold via trailing. The bot only logs a warning.
- The bot manages one trading pair per process. For more pairs use a separate Compose project, its own `USERREF` and its own API key.
- Stopping a container does not cancel orders that are already at Kraken.

## Origin and license

The bot and the original strategies come from <a href="https&#58;//github.com/btschwertfeger/infinity-grid">Benjamin T. Schwertfeger</a>. The strategy `GridHODL_DynamicTrailing`, the Compose operating modes, the Telegram status message and the related tests were added in this fork. The changes compared to the state of the fork before the extension are listed in the [CHANGELOG](CHANGELOG.md) (German). The license terms are in the file `LICENSE`.
