"""Two-key gate for real native-trailing order writes.

Real Kraken orders are only possible when BOTH conditions hold:

1. the bot runs without ``--dry-run`` (``config.dry_run is False``), and
2. the process environment carries ``INFINITY_GRID_TRAILING_LIVE_ORDERS=enabled``.

The environment marker is set exclusively by the ``live`` branch of the Compose
entrypoint after it verified that real API keys are present. Everything else
(dry-run, tests, CI, direct CLI use) keeps broker writes locked.
"""
import os
from collections.abc import Mapping

LIVE_ORDERS_ENV = "INFINITY_GRID_TRAILING_LIVE_ORDERS"
LIVE_ORDERS_ENABLED_VALUE = "enabled"


def live_orders_enabled(config, environ: Mapping[str, str] | None = None) -> bool:
    """Return True only for a non-dry-run config plus the explicit live marker."""
    env = os.environ if environ is None else environ
    return (
        getattr(config, "dry_run", True) is False
        and env.get(LIVE_ORDERS_ENV) == LIVE_ORDERS_ENABLED_VALUE
    )
