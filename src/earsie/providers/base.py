"""What every tracker adapter offers, and the errors it raises.

Adapters are optional: earsie imports one only when a command needs that
tracker, and nothing else in earsie uses the network.
"""

from __future__ import annotations

from typing import Protocol

from ..core.model import Ticket

# Capabilities an adapter may lack; commands check before relying on them.
PARENTS = "parents"
CREATE = "create"
UPDATE_DESCRIPTION = "update-description"


class ProviderError(Exception):
    """A tracker could not do what was asked. The CLI exits with 3."""


class AuthError(ProviderError):
    pass


class NotFound(ProviderError):
    pass


class RateLimited(ProviderError):
    pass


class Conflict(ProviderError):
    """Refused because the ticket is not in the state the command expects. Exit 1."""


class Invalid(ProviderError):
    """The request itself is wrong (a bad key, a missing local ticket). Exit 2."""


class Unavailable(ProviderError):
    pass


class Unsupported(ProviderError):
    pass


class Provider(Protocol):
    name: str

    def capabilities(self) -> frozenset[str]: ...

    def check_access(self) -> None: ...

    def get(self, key: str) -> Ticket: ...

    def list_projects(self) -> list[dict]: ...

    def create(
        self,
        scope: str | None,
        title: str,
        description: str,
        parent: str | None = None,
        labels: list[str] | None = None,
    ) -> Ticket: ...

    def set_parent(self, key: str, parent: str, replace: bool = False) -> None: ...

    def update_description(self, key: str, description: str) -> Ticket: ...
