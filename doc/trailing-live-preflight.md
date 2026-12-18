# Kraken Spot read-only preflight

This is a one-shot check against Kraken's real Spot API. It does not start the bot, start PostgreSQL, mount the order book, create or change an order, or call AddOrder (not even with validate=true). It is optional: the Compose live mode (see the project README) does not require it. A successful preflight is not a trading release and does not prove that orders can be placed.

1. Use a separate local checkout. Create a dedicated Kraken API key with Query Funds, Query Open Orders & Trades and Query Closed Orders & Trades only. Do not select create/modify, cancellation, funding or any other scope. Keep credentials out of Git, CI and console output.
2. Supply the key through the local process environment (`INFINITY_GRID_API_PUBLIC_KEY`, `INFINITY_GRID_API_SECRET_KEY`). The pair is taken from `INFINITY_GRID_RUN_BASE_CURRENCY` and `INFINITY_GRID_RUN_QUOTE_CURRENCY`, which the Compose file sets to BTC/EUR. Never run `docker compose config` without `--quiet` while credentials are set.
3. Run from the checkout (PowerShell):

   ```powershell
   docker compose -p infinity-grid-preflight build infinity-grid
   docker compose -p infinity-grid-preflight run --rm --no-deps -T --entrypoint python -v "${PWD}/scripts/kraken_readonly_preflight.py:/tmp/kraken_readonly_preflight.py:ro" infinity-grid /tmp/kraken_readonly_preflight.py
   ```

   Do not substitute `docker compose up`. Check `$LASTEXITCODE` immediately after the second command. Do not save raw account data or credentials in a test record.
4. `READ-ONLY PASS` confirms the read-only key scope, HTTP connectivity, online pair, ticker, balance access, and an empty response for a random client ID through both order lookup endpoints. `NO-GO` or any nonzero exit means stop.
5. Positive order recovery and order execution are not verified by this check.
