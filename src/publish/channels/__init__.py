"""Social channel validation and project-state persistence."""

from .manager import (
    ChannelValidationError,
    add_channel,
    atomic_write_project_state,
    validate_channel,
)

__all__ = [
    "ChannelValidationError",
    "add_channel",
    "atomic_write_project_state",
    "validate_channel",
]
