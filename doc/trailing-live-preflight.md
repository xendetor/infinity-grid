# Kraken Spot live preflight (read-only)

This is a one-shot check against Kraken's real Spot API. It does not start the bot, start PostgreSQL, mount the order book, create or change an order, or call AddOrder (not even with validate=true). Keep the existing live lock and draft PR unchanged. The PostgreSQL restart test is offline with a fake Kraken boundary; a successful preflight is not a trading release.

1. Use a separate local checkout of `development/dynamic-trailing`, not the production checkout. Create a dedicated Kraken API key with Query Funds, Query Open Orders & Trades and Query Closed Orders & Trades only. Do not select create/modify, cancellation, funding or any other scope. Do not reuse the production key. Keep credentials out of Git, CI and console output.
2. In the local, uncommitted `docker-compose.yaml`, replace the two API placeholder values with Compose interpolation (`${INFINITY_GRID_API_PUBLIC_KEY}` and `${INFINITY_GRID_API_SECRET_KEY}`) and supply the dedicated key through the local process environment. Never commit that local change or run `docker compose config` without `--quiet` with credentials set. Check the desired pair: the branch defaults to BTC/USD, not BTC/EUR.
3. Run from the development checkout (PowerShell):

   ```powershell
   docker compose -p infinity-grid-preflight build infinity-grid
   docker compose -p infinity-grid-preflight run --rm --no-deps -T --entrypoint python -v "${PWD}/scripts/kraken_readonly_preflight.py:/tmp/kraken_readonly_preflight.py:ro" infinity-grid /tmp/kraken_readonly_preflight.py
   ```

   Do not substitute `docker compose up`. Check `$LASTEXITCODE` immediately after the second command. Do not save raw account data or credentials in a test record.
4. `READ-ONLY PASS` confirms the read-only key scope, HTTP connectivity, online pair, ticker, balance access, and an empty response for a random client ID through both order lookup endpoints. `NO-GO` or any nonzero exit means stop. If positive recovery still needs verification, use a previously existing order with a known client ID, or a separately authorized Spot UAT test. Do not create a real order to obtain a sample during this preflight.
5. Before any separately approved live-order test, agree the isolated account, pair, max amount, stop conditions, and how to inspect and manually handle orders that remain active at Kraken after stopping the bot. This preflight does not approve any of those actions.
