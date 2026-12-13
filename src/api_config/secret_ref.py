"""Resolve secret references without exposing resolved values in logs."""
from __future__ import annotations

import os
import re
from typing import Callable

from .schema import ConfigValidationError, validate_secret_ref

_REF_RE = re.compile(r"^(env:([A-Z][A-Z0-9_]*)|secretstore:([A-Za-z0-9._-]+))$")


class MissingSecretError(LookupError):
    """Raised when a syntactically valid reference cannot be resolved."""


SecretStoreGetter = Callable[[str], str | None]


def resolve_secret_ref(
    secret_ref: str,
    *,
    environ: dict[str, str] | None = None,
    secretstore_getter: SecretStoreGetter | None = None,
) -> str:
    validate_secret_ref(secret_ref)
    match = _REF_RE.fullmatch(secret_ref)
    assert match is not None
    env_name, alias = match.group(2), match.group(3)
    if env_name is not None:
        value = (os.environ if environ is None else environ).get(env_name)
    else:
        value = secretstore_getter(alias) if secretstore_getter is not None else None
    if not isinstance(value, str) or not value:
        raise MissingSecretError("Referenced secret is not available")
    return value


def secret_is_available(
    secret_ref: str,
    *,
    environ: dict[str, str] | None = None,
    secretstore_getter: SecretStoreGetter | None = None,
) -> bool:
    try:
        resolve_secret_ref(secret_ref, environ=environ, secretstore_getter=secretstore_getter)
        return True
    except MissingSecretError:
        return False
