from __future__ import annotations

from ..storage.config import Config
from .base import Provider, ProviderError

NAMES = ("linear", "github", "local")


def get(cfg: Config, name: str) -> Provider:
    """The adapter for a tracker. Imported only when asked for."""
    if name == "linear":
        from .linear import Linear

        return Linear()
    if name == "github":
        from .github import GitHub

        return GitHub(cfg)
    if name == "local":
        from .local import Local

        return Local(cfg)
    raise ProviderError(f"unknown tracker '{name}'; use one of: {', '.join(NAMES)}")
