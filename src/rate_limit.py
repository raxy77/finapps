"""
Small helpers to keep every Yahoo Finance / NSE call polite.

yfinance wraps Yahoo Finance's *undocumented* backend, so there is no
published rate limit to "obey" the way you would with a real API -- but
Yahoo does throttle or temporarily block IPs that hammer it with
rapid-fire requests. These helpers add retry-with-backoff and forced
pacing so the screener behaves like a careful human clicking around
rather than a script blasting hundreds of requests at once.
"""
from __future__ import annotations

import logging
import random
import time
from typing import Any, Callable, TypeVar

logger = logging.getLogger("screener.rate_limit")
T = TypeVar("T")


def polite_sleep(seconds: float) -> None:
    """Sleep with a touch of jitter so requests don't land in lockstep."""
    time.sleep(max(0.0, seconds) + random.uniform(0, 0.25))


def with_retry(
    fn: Callable[..., T],
    *args: Any,
    max_retries: int = 3,
    base_delay: float = 2.0,
    on_failure_return: T | None = None,
    **kwargs: Any,
) -> T:
    """
    Call fn(*args, **kwargs) with exponential backoff + jitter on failure.

    Returns `on_failure_return` (default None) if every attempt fails,
    rather than raising -- a single bad/delisted ticker or a transient
    network blip should never crash a 500-stock run.
    """
    last_exc: Exception | None = None
    for attempt in range(max_retries):
        try:
            return fn(*args, **kwargs)
        except Exception as exc:  # yfinance/requests raise plain Exceptions
            last_exc = exc
            wait = base_delay * (2**attempt) + random.uniform(0, 1.0)
            logger.warning(
                "Call %s failed on attempt %d/%d (%s); retrying in %.1fs",
                getattr(fn, "__name__", "call"),
                attempt + 1,
                max_retries,
                exc,
                wait,
            )
            time.sleep(wait)
    logger.error("Giving up after %d retries (%s)", max_retries, last_exc)
    return on_failure_return
