"""Infinity Grid command-line entry point and environment configuration."""
import os
import sys
from logging import DEBUG, INFO, WARNING, basicConfig, getLogger
from typing import Any

from click import FLOAT, INT, STRING, Context, echo, pass_context
from cloup import Choice, HelpFormatter, HelpTheme, Style, group, option, option_group
from cloup.constraints import Equal, If, IsSet, accept_none, require_all
from infinity_grid.models.configuration import BotConfigDTO, DBConfigDTO, MetricsConfigDTO, NotificationConfigDTO, TelegramConfigDTO

LOG = getLogger(__name__)


def print_version(ctx: Context, param: Any, value: Any) -> None:
    if not value or ctx.resilient_parsing:
        return
    from importlib.metadata import version
    echo(version("infinity-grid"))
    ctx.exit()


def ensure_larger_than_zero(ctx: Context, param: Any, value: Any) -> Any:
    if value <= 0:
        ctx.fail(f"Value for option '{param.name}' must be larger than 0!")
    return value


def ensure_larger_equal_zero(ctx: Context, param: Any, value: Any) -> Any:
    if value is not None and value < 0:
        ctx.fail(f"Value for option '{param.name}' must be larger than or equal to 0!")
    return value


def ensure_percent(ctx: Context, param: Any, value: float) -> float:
    from math import isfinite
    if not isfinite(value) or value < 0 or (param.name == "trailing_distance_percent" and not 0 < value < 100):
        ctx.fail(f"Invalid percentage for option '{param.name}'")
    return value


@group(context_settings={"auto_envvar_prefix": "INFINITY_GRID", "help_option_names": ["-h", "--help"]}, no_args_is_help=True)
@option("--version", is_flag=True, callback=print_version, expose_value=False, is_eager=True)
@option("--api-public-key", required=True, help="The Spot API key", type=STRING)
@option("--api-secret-key", required=True, help="The Spot API secret key", type=STRING)
@option("-v", "--verbose", count=True, help="Increase verbosity")
@pass_context
def cli(ctx: Context, **kwargs: dict) -> None:
    ctx.ensure_object(dict)
    ctx.obj |= kwargs
    ctx.obj["verbosity"] = ctx.obj.pop("verbose", 0)
    basicConfig(format="%(asctime)s %(levelname)8s | %(message)s", datefmt="%Y/%m/%d %H:%M:%S", level=INFO if ctx.obj["verbosity"] == 0 else DEBUG)
    for name in ("requests", "urllib3", "websockets", "kraken"):
        getLogger(name).setLevel(DEBUG if ctx.obj["verbosity"] > 1 else WARNING)
    if sys.platform == "win32":
        LOG.warning("The infinity-grid does not fully support Windows.")
    flags = [(key, value) for key, value in os.environ.items() if key.startswith("INFINITY_GRID_FF")]
    if flags:
        LOG.info("Using the following feature flags:")
        for key, value in flags:
            LOG.info(" - %s: %s", key, value)


@cli.command(context_settings={"auto_envvar_prefix": "INFINITY_GRID_RUN", "help_option_names": ["-h", "--help"]})
@option_group("Strategy Configuration",
    option("--strategy", type=Choice(choices=("cDCA", "GridHODL", "GridHODL_DynamicTrailing", "GridSell", "SWING"), case_sensitive=True), required=True, help="Strategy to run"),
    option("--name", required=True, type=STRING, help="Instance name"),
    option("--exchange", type=Choice(choices=("Kraken",), case_sensitive=True), required=True, help="Exchange"),
    option("--max-investment", type=FLOAT, default=10e10, show_default=True, callback=ensure_larger_than_zero, help="Maximum managed investment"),
    option("--userref", required=True, type=INT, callback=ensure_larger_than_zero, help="Unique bot order reference"),
    option("--fee", type=FLOAT, callback=ensure_larger_equal_zero, help="Estimated fee fraction"),
    option("--profit-target-percent", type=FLOAT, default=4.0, show_default=True, callback=ensure_percent, help="Dynamic trailing activation profit in percent"),
    option("--trailing-distance-percent", type=FLOAT, default=0.5, show_default=True, callback=ensure_percent, help="Dynamic trailing drop from high in percent"),
)
@option_group("Trading Pair Configuration",
    option("--base-currency", required=True, type=STRING, help="Base currency"),
    option("--quote-currency", required=True, type=STRING, help="Quote currency"),
)
@option_group("Grid Strategy Options",
    option("--amount-per-grid", type=FLOAT, help="Quote amount per grid"),
    option("--interval", type=FLOAT, default=0.02, show_default=True, callback=ensure_larger_than_zero, help="Grid spacing fraction"),
    option("--n-open-buy-orders", type=INT, default=3, show_default=True, callback=ensure_larger_than_zero, help="Concurrent open buy orders"),
    constraint=If(Equal("strategy", "cDCA") | Equal("strategy", "GridHODL") | Equal("strategy", "GridHODL_DynamicTrailing") | Equal("strategy", "GridSell") | Equal("strategy", "SWING"), then=require_all, else_=accept_none),
)
@option_group("Additional options",
    option("--dry-run", is_flag=True, default=False, help="Do not execute trades"),
    option("--skip-permission-check", is_flag=True, default=False, help="Skip API permission check for testing"),
    option("--skip-price-timeout", is_flag=True, default=False, help="Skip stale price timeout"),
)
@option_group("General Database Configuration",
    option("--db-name", type=STRING, default="infinity_grid", show_default=True, help="Database name"),
    option("--sqlite-file", type=STRING, help="SQLite file"),
    option("--in-memory", is_flag=True, default=False, show_default=True, help="In-memory database"),
)
@option_group("PostgreSQL Database Options",
    option("--db-user", type=STRING, help="PostgreSQL user"),
    option("--db-password", type=STRING, help="PostgreSQL password"),
    option("--db-host", type=STRING, help="PostgreSQL host"),
    option("--db-port", type=STRING, help="PostgreSQL port"),
    constraint=If(~IsSet("sqlite_file") & ~IsSet("in_memory"), then=require_all, else_=accept_none),
)
@option_group("Notification Options",
    option("--telegram-token", type=STRING, help="Telegram token"),
    option("--telegram-chat-id", type=STRING, help="Telegram chat ID"),
    option("--telegram-thread-id", type=STRING, help="Telegram thread ID"),
)
@option_group("Metrics Server Options",
    option("--metrics-enabled/--no-metrics-enabled", default=True, show_default=True, help="Enable metrics HTTP server"),
    option("--metrics-host", type=STRING, default="127.0.0.1", show_default=True, help="Metrics host"),
    option("--metrics-port", type=INT, default=8080, show_default=True, help="Metrics port"),
)
@pass_context
def run(ctx: Context, **kwargs: dict[str, Any]) -> None:
    import asyncio
    from infinity_grid.core.engine import BotEngine
    if kwargs.pop("in_memory", False):
        kwargs["sqlite_file"] = ":memory:"
    db_config = DBConfigDTO(sqlite_file=kwargs.pop("sqlite_file", None), db_user=kwargs.pop("db_user", None), db_password=kwargs.pop("db_password", None), db_host=kwargs.pop("db_host", None), db_port=kwargs.pop("db_port", None), db_name=kwargs.pop("db_name", "infinity_grid"))
    notification_config = NotificationConfigDTO(telegram=TelegramConfigDTO(token=kwargs.pop("telegram_token", None), chat_id=kwargs.pop("telegram_chat_id", None), thread_id=kwargs.pop("telegram_thread_id", None)))
    metrics_config = MetricsConfigDTO(enabled=kwargs.pop("metrics_enabled"), host=kwargs.pop("metrics_host"), port=kwargs.pop("metrics_port"))
    ctx.obj |= kwargs
    asyncio.run(BotEngine(bot_config=BotConfigDTO(**ctx.obj), db_config=db_config, notification_config=notification_config, metrics_config=metrics_config).run())
