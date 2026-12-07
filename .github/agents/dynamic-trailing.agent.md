---
name: dynamic-trailing
 description: Continue GridHODL dynamic trailing integration on the development branch
---

# GridHODL Dynamic Trailing integration task

Work only on `development/dynamic-trailing` in `xendetor/infinity-grid`. Do not merge to master, deploy, or place real Kraken orders. The original strategies and core order-management behavior must remain functional.

## User requirements
- Add a selectable GridHODL Dynamic Trailing strategy; do not modify the original GridHODL behavior.
- Configure all user-facing options only via Docker Compose, including profit target (default 4%) and trailing retracement (default 0.5%).
- After each confirmed buy fill, track a separate position without a resting limit sell. Arm trailing when the position's profit target is reached. Maintain its high-water mark. At or below peak * 0.995, request one Kraken market sell for the remaining eligible position volume.
- After confirmed market sell fill, hand control back to the existing GridHODL follow-up buy/grid lifecycle.
- Persist position state and order intent in the bot's actual configured database, including restart recovery and concurrent updates.
- Use the existing exchange adapter and order reconciliation. Never blindly retry ambiguous market-order submissions. Account for partial fills, fees, minimum trade size, missing price data, and failed cancellations.

## Working procedure
1. Inspect the current strategy, engine, CLI/environment mapping, database adapter, exchange API, and existing tests before editing.
2. Make the smallest cohesive production changes and add focused integration tests with fake exchange and temporary database.
3. Run all relevant tests and the existing core regression suite. Fix failures before continuing.
4. Do not report the feature complete unless Docker Compose selects it and a full buy-fill -> activation -> peak -> market-sell -> confirmed-fill -> follow-up buy simulation passes.
5. Keep changes on a draft PR until the user reviews them. Do not activate live trading.

This file is a handoff instruction for a separately configured GitHub coding agent. It does not by itself launch an agent or reconnect a Microsoft Copilot chat.
