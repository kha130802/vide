"""Provider failures normalized without forwarding vendor response text."""
from __future__ import annotations


class ProviderError(Exception):
    reason_code = "network_error"

    def __init__(self, message: str = "Provider request failed") -> None:
        # Do not attach arbitrary provider exception text: it can contain credentials.
        super().__init__(message)


class RateLimitError(ProviderError):
    reason_code = "http_429"


class CreditExhaustedError(ProviderError):
    reason_code = "credit_exhausted"


class NetworkError(ProviderError):
    reason_code = "network_error"


def normalize_provider_error(error: BaseException) -> ProviderError | None:
    """Map known provider conditions; always discard the original exception detail."""
    if isinstance(error, ProviderError):
        return type(error)()
    status = getattr(error, "status_code", None)
    if status == 429:
        return RateLimitError()
    if getattr(error, "reason_code", None) == "credit_exhausted" or getattr(error, "code", None) == "credit_exhausted":
        return CreditExhaustedError()
    if isinstance(error, (TimeoutError, ConnectionError, OSError)):
        return NetworkError()
    return None
