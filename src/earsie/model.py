from __future__ import annotations

from dataclasses import dataclass

ERROR = "error"
WARNING = "warning"
OFF = "off"


@dataclass(frozen=True)
class Finding:
    """One problem found in a requirement or in a requirements file."""

    rule: str
    severity: str
    message: str
    confidence: str = "high"

    def to_dict(self) -> dict[str, str]:
        return {
            "rule": self.rule,
            "severity": self.severity,
            "message": self.message,
            "confidence": self.confidence,
        }
