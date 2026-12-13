"""Small provider invocation boundary normalizing safe retryable failures."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any, TypeVar

from .errors import ProviderError, normalize_provider_error

T = TypeVar("T")


def call_provider(operation: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    try:
        return operation(*args, **kwargs)
    except Exception as error:
        normalized = normalize_provider_error(error)
        if normalized is None:
            raise
        raise normalized from None


def safe_provider_error(error: BaseException) -> ProviderError | None:
    return normalize_provider_error(error)
