"""Immutable, strict W3C version-00 traceparent metadata; no ID generation."""
from dataclasses import dataclass, field
import re

_PATTERN = re.compile(r"00-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})", re.ASCII)


@dataclass(frozen=True, slots=True)
class TraceParent:
    """Validate a 55-byte canonical header and retain every trace flag bit.

    Construct from an existing header and read ``value`` for wire propagation.
    This metadata does not create a root, child span, or completed span record.
    """
    value: str = field(repr=False)

    def __post_init__(self):
        if type(self.value) is not str or len(self.value) != 55:
            raise ValueError("invalid traceparent")
        match = _PATTERN.fullmatch(self.value)
        if match is None or match[1] == "0" * 32 or match[2] == "0" * 16:
            raise ValueError("invalid traceparent")
