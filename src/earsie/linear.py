"""Read issues from Linear's GraphQL API.

This is the only part of earsie that uses the network. It sends one read-only
query per issue and never writes to Linear. The API key comes from the
environment and is not stored anywhere.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

from .sources import ISSUE_RE, SourceError

API_URL = "https://api.linear.app/graphql"
KEY_VAR = "LINEAR_API_KEY"
TIMEOUT = 30

QUERY = """
query Issue($id: String!) {
  issue(id: $id) {
    identifier
    title
    description
    url
    updatedAt
    state { name }
    labels { nodes { name } }
  }
}
""".strip()


def _post(body: bytes, key: str) -> tuple[int, bytes]:
    # Personal API keys go in the header as they are; OAuth tokens need "Bearer".
    auth = key if key.startswith("lin_api_") else f"Bearer {key}"
    request = urllib.request.Request(
        API_URL,
        data=body,
        headers={"Authorization": auth, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except (urllib.error.URLError, TimeoutError) as e:
        raise SourceError(f"could not reach Linear: {getattr(e, 'reason', e)}") from e


def _errors(payload: object) -> str:
    errors = payload.get("errors") if isinstance(payload, dict) else None
    if not isinstance(errors, list):
        return ""
    return "; ".join(str(e.get("message", e)) if isinstance(e, dict) else str(e) for e in errors)


def fetch(identifier: str, key: str) -> dict:
    """The issue as returned by Linear, in the shape `sources.normalize` accepts."""
    if not ISSUE_RE.match(identifier):
        raise SourceError(f"'{identifier}' is not an issue identifier such as ENG-123")
    body = json.dumps({"query": QUERY, "variables": {"id": identifier}}).encode()
    status, raw = _post(body, key)
    try:
        payload = json.loads(raw)
    except ValueError:
        payload = None
    message = _errors(payload)
    if status in (401, 403):
        raise SourceError(
            f"Linear rejected the API key (HTTP {status}){': ' + message if message else ''}; "
            f"check {KEY_VAR} and that the key can read this team"
        )
    if message:
        raise SourceError(f"{identifier}: {message}")
    if status != 200 or not isinstance(payload, dict):
        raise SourceError(f"{identifier}: unexpected answer from Linear (HTTP {status})")
    issue = (payload.get("data") or {}).get("issue")
    if not isinstance(issue, dict):
        raise SourceError(f"{identifier}: not found in Linear")
    return issue
