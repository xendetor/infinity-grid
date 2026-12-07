# Infinity Grid development guardrails

This repository is a fork of btschwertfeger/infinity-grid. Development for GridHODL_DynamicTrailing takes place exclusively on `development/dynamic-trailing`.

- Never edit `master`, the upstream repository, or production deployment settings.
- Never send real Kraken orders, expose credentials, or enable live trading as part of automated tests.
- Keep CoreBot and the existing GridHODL, GridSell, Swing, and C-DCA behavior intact.
- All user-facing strategy configuration must come from Docker Compose/environment variables, not additional config files.
- Preserve the original GridHODL trading cycle after a fully confirmed trailing sell.
- Treat partial fills, uncertain exchange submissions, restarts, and duplicate sell prevention as safety-critical.
- Use mocked Kraken adapters for tests and do not claim a successful integration until full regression and lifecycle tests pass.
- Small, isolated fixes are welcome, but do not merge automatically. Record failures and request review for consequential order-management changes.

GitHub Actions failure issues are diagnostic tasks, not authorization to trade or deploy. These instructions do not give an agent access to Microsoft 365 Copilot conversations.
