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
    Conflict,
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

    def check_access(self) -> None:
        self._call("query { viewer { id } }", {})

    def list_projects(self) -> list[dict]:
        out = []
        for kind, query, fields in (
            ("team", "teams", "id key name"),
            ("project", "projects", "id name"),
        ):
            cursor = None
            while True:
                data = self._call(
                    f"query($after: String) {{ {query}(first: 100, after: $after) "
                    f"{{ nodes {{ {fields} }} pageInfo {{ hasNextPage endCursor }} }} }}",
                    {"after": cursor},
                )[query]
                out += [
                    {"kind": kind, "key": n.get("key"), "name": n["name"], "id": n["id"]}
                    for n in data["nodes"]
                ]
                if not data["pageInfo"]["hasNextPage"]:
                    break
                cursor = data["pageInfo"]["endCursor"]
        return out

    def _team_id(self, team: str) -> str:
        data = self._call(
            "query($key: String!) { teams(filter: { key: { eq: $key } }) { nodes { id } } }",
            {"key": team},
        )
        nodes = data["teams"]["nodes"]
        if not nodes:
            raise NotFound(f"no Linear team with the key {team}")
        return nodes[0]["id"]

    def _label_ids(self, team: str, names: list[str]) -> list[str]:
        data = self._call(
            "query($names: [String!]) { issueLabels(first: 250, filter: { name: { in: $names } }) "
            "{ nodes { id name team { key } } } }",
            {"names": names},
        )
        found: dict[str, str] = {}
        for n in data["issueLabels"]["nodes"]:
            owner = (n.get("team") or {}).get("key")
            if owner in (None, team):
                found.setdefault(n["name"].lower(), n["id"])
        missing = [name for name in names if name.lower() not in found]
        if missing:
            raise NotFound(f"Linear has no label {', '.join(missing)} for team {team}")
        return [found[name.lower()] for name in names]

    def create(
        self,
        scope: str | None,
        title: str,
        description: str,
        parent: str | None = None,
        labels: list[str] | None = None,
    ) -> Ticket:
        if not scope:
            raise ProviderError("Linear needs a team: pass --team, e.g. --team ENG")
        issue_input: dict = {
            "teamId": self._team_id(scope),
            "title": title,
            "description": description,
        }
        if parent:
            issue_input["parentId"] = self._issue(parent)["id"]
        if labels:
            issue_input["labelIds"] = self._label_ids(scope, labels)
        data = self._call(
            "mutation($input: IssueCreateInput!) { issueCreate(input: $input) "
            f"{{ success issue {{ {ISSUE_FIELDS} }} }} }}",
            {"input": issue_input},
            read=False,
        )["issueCreate"]
        if not data.get("success") or not isinstance(data.get("issue"), dict):
            raise ProviderError("Linear did not create the issue")
        return normalize(data["issue"], "linear")

    def _update(self, uuid: str, changes: dict) -> Ticket:
        data = self._call(
            "mutation($id: String!, $input: IssueUpdateInput!) "
            "{ issueUpdate(id: $id, input: $input) "
            f"{{ success issue {{ {ISSUE_FIELDS} }} }} }}",
            {"id": uuid, "input": changes},
            read=False,
        )["issueUpdate"]
        if not data.get("success") or not isinstance(data.get("issue"), dict):
            raise ProviderError("Linear did not update the issue")
        return normalize(data["issue"], "linear")

    def set_parent(self, key: str, parent: str, replace: bool = False) -> None:
        if key == parent:
            raise ProviderError(f"{key} cannot be its own parent")
        child = self._issue(key)
        current = (child.get("parent") or {}).get("identifier")
        if current == parent:
            return
        if current and not replace:
            raise Conflict(f"{key} already has the parent {current}; use --replace")
        self._update(child["id"], {"parentId": self._issue(parent)["id"]})

    def update_description(self, key: str, description: str) -> Ticket:
        return self._update(self._issue(key)["id"], {"description": description})
