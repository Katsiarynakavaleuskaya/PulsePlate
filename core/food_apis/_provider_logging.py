"""Keep HTTP transport diagnostics private during food provider requests."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
import logging

_ACTIVE: ContextVar[bool] = ContextVar("food_provider_request_active", default=False)


class _ProviderLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return not _ACTIVE.get()


_FILTER = _ProviderLogFilter()
# HTTPX logs request URLs at INFO. HTTP Core also logs headers and response
# extensions at DEBUG. Logger filters do not apply to descendant loggers.
for _name in (
    "httpx",
    "httpcore.connection",
    "httpcore.http11",
    "httpcore.http2",
    "httpcore.proxy",
    "httpcore.socks",
):
    logging.getLogger(_name).addFilter(_FILTER)


@contextmanager
def private_provider_request() -> Iterator[None]:
    """Suppress transport logging only in this request and inherited contexts."""
    token = _ACTIVE.set(True)
    try:
        yield
    finally:
        _ACTIVE.reset(token)
