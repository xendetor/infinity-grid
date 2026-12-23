"""Classification of temporary exchange problems (rate limit, timeout, connection).

A temporary problem is not a reason to shut the bot down, as long as nothing
ambiguous is left behind: every order write persists its intent before the
request is sent, so a clean durable state proves that nothing is in doubt.
"""

# Matched against the lower-cased class names of the exception (including its
# base classes), so SDK subclasses of the usual network errors are covered.
_NAME_HINTS = (
    "ratelimit",
    "limitexceeded",
    "timeout",
    "connectionerror",
    "connectionreset",
    "connectionclosed",
    "serviceunavailable",
    "temporarilyunavailable",
)

# Matched against the lower-cased message.
_MESSAGE_HINTS = (
    "rate limit exceeded",
    "eapi:rate limit",
    "eservice:unavailable",
    "eservice:busy",
    "eservice:timeout",
    "timed out",
    "connection reset",
    "connection aborted",
    "service unavailable",
    "temporarily unavailable",
    "bad gateway",
    "gateway time-out",
)

_MAX_CHAIN = 4


def is_transient_exchange_error(exc: BaseException | None) -> bool:
    """True for rate limits, timeouts and connection problems (also as a cause)."""
    seen: set[int] = set()
    for _ in range(_MAX_CHAIN):
        if exc is None or id(exc) in seen:
            return False
        seen.add(id(exc))
        names = [cls.__name__.lower() for cls in type(exc).__mro__]
        if any(hint in name for name in names for hint in _NAME_HINTS):
            return True
        text = str(exc).lower()
        if any(hint in text for hint in _MESSAGE_HINTS):
            return True
        exc = exc.__cause__ or exc.__context__
    return False
