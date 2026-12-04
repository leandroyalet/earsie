"""GitHub Issues, through the REST and GraphQL APIs.

The token comes from GITHUB_TOKEN or GH_TOKEN, or from a signed-in GitHub CLI
(`gh auth token`). It is never stored. Each repo has a short key in
earsie.toml, so issue acme/billing#7 is BGH-7 and its requirements BGH-7.1.

Differences from Linear handled here: pull requests share issue numbers (they
are rejected), the state is only open or closed, issue types exist only on
organisation repos, and sub-issues may be missing on older GitHub Enterprise
servers (then parent and children are left empty).
"""

from __future__ import annotations

import os
import shutil
import subprocess

from ..core.model import Ticket
from ..storage.config import Config
from . import http
from .base import (
    CREATE,
    PARENTS,
    UPDATE_DESCRIPTION,
    AuthError,
    Conflict,
    Invalid,
    NotFound,
    ProviderError,
    RateLimited,
    Unavailable,
)

API_URL = "https://api.github.com"
TOKEN_VARS = ("GITHUB_TOKEN", "GH_TOKEN")

_RELATIONS = """
      issueType { name }
      parent { id number repository { nameWithOwner } }
      subIssues(first: 100) { nodes { number repository { nameWithOwner } } }
"""
_ISSUE_QUERY = """
query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) {
    issue(number: $number) {
      id number title body url updatedAt state
      labels(first: 100) { nodes { name } }
      RELATIONS
    }
  }
}
"""


def token() -> str:
    for var in TOKEN_VARS:
        if value := os.environ.get(var, "").strip():
            return value
    gh = shutil.which("gh")
    if gh:
        try:
            out = subprocess.run(
                [gh, "auth", "token"], capture_output=True, text=True, timeout=10, check=False
            )
            if out.returncode == 0 and out.stdout.strip():
                return out.stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            pass
    raise AuthError(
        "no GitHub token: set GITHUB_TOKEN (a fine-grained token with Issues read access, "
        "and write access to create or publish), or sign in with 'gh auth login'"
    )


class GitHub:
    name = "github"

    def __init__(self, cfg: Config, token_value: str | None = None):
        self.cfg = cfg
        self._token = token_value or token()
        self._relations = True  # sub-issues and issue types available

    def capabilities(self) -> frozenset[str]:
        caps = {CREATE, UPDATE_DESCRIPTION}
        return frozenset(caps | {PARENTS} if self._relations else caps)

    # ------------------------------------------------------------ transport

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "earsie",
        }

    def _rest(self, method: str, path: str, payload: object = None) -> http.Response:
        r = http.request(
            method, f"{API_URL}{path}", self._headers(), payload, retry=method == "GET"
        )
        message = r.data.get("message", "") if isinstance(r.data, dict) else ""
        if r.status == 401:
            raise AuthError("GitHub rejected the token; check GITHUB_TOKEN or 'gh auth status'")
        if r.status == 429 or (r.status == 403 and r.headers.get("x-ratelimit-remaining") == "0"):
            raise RateLimited("GitHub rate limit reached; try again later")
        if r.status == 403:
            raise AuthError(f"GitHub refused: {message or 'the token lacks permission'}")
        if r.status in (404, 410):
            raise NotFound(f"GitHub: {message or 'not found'} ({path})")
        if r.status == 422:
            raise ProviderError(f"GitHub: {message or 'request rejected'}")
        if r.status >= 500:
            raise Unavailable(f"GitHub is not answering (HTTP {r.status})")
        if not 200 <= r.status < 300:
            detail = f": {message}" if message else ""
            raise ProviderError(f"GitHub answered HTTP {r.status} to {method} {path}{detail}")
        return r

    def _graphql(self, query: str, variables: dict, read: bool = True) -> dict:
        r = http.request(
            "POST",
            f"{API_URL}/graphql",
            self._headers(),
            {"query": query, "variables": variables},
            retry=read,
        )
        if r.status == 401:
            raise AuthError("GitHub rejected the token; check GITHUB_TOKEN or 'gh auth status'")
        if r.status == 429 or (r.status == 403 and r.headers.get("x-ratelimit-remaining") == "0"):
            raise RateLimited("GitHub rate limit reached; try again later")
        if r.status >= 500:
            raise Unavailable(f"GitHub is not answering (HTTP {r.status})")
        if 300 <= r.status < 400:
            raise ProviderError(f"GitHub answered HTTP {r.status} to a GraphQL request")
        payload = r.data if isinstance(r.data, dict) else {}
        errors = payload.get("errors") or []
        if errors:
            kinds = {e.get("type") for e in errors if isinstance(e, dict)}
            message = "; ".join(str(e.get("message", e)) for e in errors if isinstance(e, dict))
            if "NOT_FOUND" in kinds:
                raise NotFound(f"GitHub: {message}")
            if "FORBIDDEN" in kinds or r.status == 403:
                raise AuthError(f"GitHub refused: {message}")
            if "RATE_LIMITED" in kinds:
                raise RateLimited("GitHub rate limit reached; try again later")
            raise ProviderError(f"GitHub: {message}")
        if not isinstance(payload.get("data"), dict):
            raise Unavailable(f"unexpected answer from GitHub (HTTP {r.status})")
        return payload["data"]

    # ------------------------------------------------------------ keys

    def _locate(self, key: str) -> tuple[str, int]:
        team, _, number = key.partition("-")
        repo = self.cfg.github_repos.get(team)
        if repo is None or not number.isdigit():
            raise Invalid(f"{key} is not an issue of a repo listed in earsie.toml")
        return repo, int(number)

    def _key_for(self, repo: str, number: int) -> str:
        key = self.cfg.github_key(repo)
        return f"{key}-{number}" if key else f"{repo}#{number}"

    # ------------------------------------------------------------ reads

    def _issue(self, key: str) -> dict:
        repo, number = self._locate(key)
        owner, name = repo.split("/", 1)
        variables = {"owner": owner, "name": name, "number": number}
        query = _ISSUE_QUERY.replace("RELATIONS", _RELATIONS if self._relations else "")
        try:
            data = self._graphql(query, variables)
        except ProviderError as e:
            if not self._relations or "doesn't exist on type" not in str(e):
                if "Could not resolve to an Issue" in str(e):
                    raise NotFound(
                        f"{key}: no issue {repo}#{number} (is it a pull request?)"
                    ) from e
                raise
            self._relations = False  # an older server: no sub-issues or issue types
            data = self._graphql(_ISSUE_QUERY.replace("RELATIONS", ""), variables)
        issue = (data.get("repository") or {}).get("issue")
        if not isinstance(issue, dict):
            raise NotFound(f"{key}: no issue {repo}#{number}")
        return issue | {"_repo": repo}

    def _ticket(self, issue: dict) -> Ticket:
        repo = issue["_repo"]
        parent = issue.get("parent")
        children = (issue.get("subIssues") or {}).get("nodes") or []
        return Ticket.build(
            self._key_for(repo, issue["number"]),
            issue["title"],
            issue.get("body") or "",
            state=(issue.get("state") or "").lower() or None,
            labels=[n["name"] for n in (issue.get("labels") or {}).get("nodes") or []],
            url=issue.get("url"),
            updated_at=issue.get("updatedAt"),
            provider="github",
            external_id=f"{repo}#{issue['number']}",
            parent=self._key_for(parent["repository"]["nameWithOwner"], parent["number"])
            if parent
            else None,
            children=[
                self._key_for(c["repository"]["nameWithOwner"], c["number"]) for c in children
            ],
            kind=(issue.get("issueType") or {}).get("name"),
        )

    def get(self, key: str) -> Ticket:
        return self._ticket(self._issue(key))

    def check_access(self) -> None:
        self._rest("GET", "/user")

    def list_projects(self) -> list[dict]:
        out, page = [], 1
        while True:
            r = self._rest("GET", f"/user/repos?per_page=100&page={page}&sort=full_name")
            items = r.data if isinstance(r.data, list) else []
            out += [
                {
                    "kind": "repo",
                    "key": self.cfg.github_key(item["full_name"]),
                    "name": item["full_name"],
                    "id": item.get("node_id"),
                }
                for item in items
            ]
            if len(items) < 100 or 'rel="next"' not in r.headers.get("link", ""):
                return out
            page += 1

    # ------------------------------------------------------------ writes

    def create(
        self,
        scope: str | None,
        title: str,
        description: str,
        parent: str | None = None,
        labels: list[str] | None = None,
    ) -> Ticket:
        if not scope:
            raise Invalid("GitHub needs a repo: pass --repo owner/name")
        # Everything that can be checked is checked before the issue exists, so a
        # failure does not leave an issue behind that a second run would duplicate.
        parent_id = None
        if parent:
            parent_id = self._issue(parent)["id"]
            if not self._relations:
                raise ProviderError(
                    "this GitHub server has no sub-issues; create it without --parent"
                )
        payload: dict = {"title": title, "body": description}
        if labels:
            payload["labels"] = labels
        r = self._rest("POST", f"/repos/{scope}/issues", payload)
        data = r.data if isinstance(r.data, dict) else {}
        if not isinstance(data.get("number"), int) or not isinstance(data.get("node_id"), str):
            raise ProviderError(
                f"GitHub answered HTTP {r.status} without the new issue; check {scope} "
                "on GitHub before trying again, an issue may have been created"
            )
        key = self._key_for(scope, data["number"])
        try:
            if parent_id:
                self._add_sub_issue(parent_id, data["node_id"], replace=False)
            return self.get(key)
        except ProviderError as e:
            raise ProviderError(f"created {key} ({scope}#{data['number']}), then: {e}") from e

    def _add_sub_issue(self, parent_id: str, child_id: str, replace: bool) -> None:
        if not self._relations:
            raise ProviderError("this GitHub server has no sub-issues")
        self._graphql(
            "mutation($parent: ID!, $child: ID!, $replace: Boolean) { addSubIssue(input: "
            "{ issueId: $parent, subIssueId: $child, replaceParent: $replace }) "
            "{ issue { number } } }",
            {"parent": parent_id, "child": child_id, "replace": replace},
            read=False,
        )

    def set_parent(self, key: str, parent: str, replace: bool = False) -> None:
        if key == parent:
            raise Invalid(f"{key} cannot be its own parent")
        child = self._issue(key)
        current = child.get("parent")
        current_key = (
            self._key_for(current["repository"]["nameWithOwner"], current["number"])
            if current
            else None
        )
        if current_key == parent:
            return
        if current_key and not replace:
            raise Conflict(f"{key} already has the parent {current_key}; use --replace")
        self._add_sub_issue(self._issue(parent)["id"], child["id"], replace=bool(current_key))

    def update_description(self, key: str, description: str) -> Ticket:
        repo, number = self._locate(key)
        self._rest("PATCH", f"/repos/{repo}/issues/{number}", {"body": description})
        try:
            return self.get(key)
        except ProviderError as e:
            raise ProviderError(f"{key} was updated, but reading it back failed: {e}") from e
