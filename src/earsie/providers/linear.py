"""Linear, through its GraphQL API.

The API key comes from LINEAR_API_KEY and is never stored. Reads need a key
with the Read permission; creating issues, setting a parent and publishing
need Write.
"""

from __future__ import annotations

import os

from ..core.model import TICKET_KEY_RE, Ticket
from ..storage.tickets import normalize
from . import http
from .base import (
    CREATE,
    PARENTS,
    UPDATE_DESCRIPTION,
    AuthError,
    NotFound,
    ProviderError,
    RateLimited,
    Unavailable,
)

API_URL = "https://api.linear.app/graphql"
KEY_VAR = "LINEAR_API_KEY"

ISSUE_FIELDS = """
    id identifier title description url updatedAt
    state { name }
    labels { nodes { name } }
    parent { identifier }
    children(first: 250) { nodes { identifier } }
    project { name }
"""


def api_key() -> str:
    key = os.environ.get(KEY_VAR, "").strip()
    if not key:
        raise AuthError(
            f"{KEY_VAR} is not set; create a personal API key in Linear "
            "(Settings > Account > Security & Access) and export it"
        )
    return key


def _check_key(key: str) -> None:
    if not TICKET_KEY_RE.match(key):
        raise ProviderError(f"'{key}' is not an issue identifier such as ENG-123")


class Linear:
    name = "linear"

    def __init__(self, key: str | None = None):
        self._key = key or api_key()

    def capabilities(self) -> frozenset[str]:
        return frozenset({PARENTS, CREATE, UPDATE_DESCRIPTION})

    def _call(self, query: str, variables: dict, read: bool = True) -> dict:
        # Personal API keys go in the header as they are; OAuth tokens need "Bearer".
        auth = self._key if self._key.startswith("lin_api_") else f"Bearer {self._key}"
        r = http.request(
            "POST",
            API_URL,
            {"Authorization": auth},
            {"query": query, "variables": variables},
            retry=read,
        )
        payload = r.data if isinstance(r.data, dict) else {}
        errors = payload.get("errors") if isinstance(payload.get("errors"), list) else []
        message = "; ".join(
            str(e.get("message", e)) if isinstance(e, dict) else str(e) for e in errors
        )
        codes = {
            str((e.get("extensions") or {}).get("code", "")).upper()
            for e in errors
            if isinstance(e, dict)
        }
        if r.status in (401, 403) or codes & {"AUTHENTICATION_ERROR", "FORBIDDEN"}:
            detail = f": {message}" if message else ""
            raise AuthError(
                f"Linear rejected the API key (HTTP {r.status}){detail}; "
                f"check {KEY_VAR} and that the key can read this team"
            )
        if r.status == 429 or "RATELIMITED" in codes:
            raise RateLimited("Linear rate limit reached; try again in a minute")
        if message:
            if "not found" in message.lower():
                raise NotFound(message)
            raise ProviderError(f"Linear: {message}")
        if r.status != 200 or not isinstance(payload.get("data"), dict):
            raise Unavailable(f"unexpected answer from Linear (HTTP {r.status})")
        return payload["data"]

    def _issue(self, key: str) -> dict:
        _check_key(key)
        data = self._call(
            f"query($id: String!) {{ issue(id: $id) {{ {ISSUE_FIELDS} }} }}", {"id": key}
        )
        issue = data.get("issue")
        if not isinstance(issue, dict):
            raise NotFound(f"{key}: not found in Linear")
        return issue

    def get(self, key: str) -> Ticket:
        return normalize(self._issue(key), "linear")
