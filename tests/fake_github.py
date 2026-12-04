"""An in-memory stand-in for the parts of GitHub's REST and GraphQL APIs earsie uses."""

import json
import re
from urllib.parse import parse_qs, urlparse

from earsie.providers import http


class FakeGitHub:
    def __init__(self, monkeypatch, repos=("acme/billing",)):
        self.repos = list(repos)
        self.issues: dict[tuple[str, int], dict] = {}
        self.pulls: set[tuple[str, int]] = set()
        self.relations = True  # False: an old server with no sub-issues or issue types
        self.requests: list[tuple[str, str, object]] = []
        self.clock = 0
        self.all_repos = [f"acme/repo-{i:03d}" for i in range(150)]
        monkeypatch.setattr(http, "_send", self.send)
        monkeypatch.setattr(http, "sleep", lambda seconds: None)
        monkeypatch.setenv("GITHUB_TOKEN", "ghp_test")

    def add(self, repo, number, title="Title", body="", labels=(), parent=None, kind=None):
        self.clock += 1
        self.issues[(repo, number)] = {
            "id": f"node-{repo}-{number}",
            "number": number,
            "title": title,
            "body": body,
            "url": f"https://github.com/{repo}/issues/{number}",
            "updatedAt": f"2026-12-01T00:00:{self.clock:02d}Z",
            "state": "OPEN",
            "labels": list(labels),
            "parent": parent,  # (repo, number)
            "type": kind,
            "repo": repo,
        }
        return self.issues[(repo, number)]

    def _touch(self, issue):
        self.clock += 1
        issue["updatedAt"] = f"2026-12-01T00:00:{self.clock:02d}Z"

    def _ref(self, key):
        i = self.issues[key]
        return {"id": i["id"], "number": i["number"], "repository": {"nameWithOwner": i["repo"]}}

    def _view(self, issue):
        out = {k: issue[k] for k in ("id", "number", "title", "body", "url", "updatedAt", "state")}
        out["labels"] = {"nodes": [{"name": n} for n in issue["labels"]]}
        if self.relations:
            key = (issue["repo"], issue["number"])
            out["issueType"] = {"name": issue["type"]} if issue["type"] else None
            out["parent"] = self._ref(issue["parent"]) if issue["parent"] else None
            out["subIssues"] = {
                "nodes": [self._ref(k) for k, i in self.issues.items() if i["parent"] == key]
            }
        return out

    def graphql(self, query, v):
        if "addSubIssue" in query:
            parent = next(k for k, i in self.issues.items() if i["id"] == v["parent"])
            child = next(i for i in self.issues.values() if i["id"] == v["child"])
            if child["parent"] and not v["replace"]:
                return {"errors": [{"message": "Issue already has a parent"}]}
            child["parent"] = parent
            self._touch(child)
            return {"data": {"addSubIssue": {"issue": {"number": child["number"]}}}}
        if "repository(owner" in query:
            if not self.relations and "subIssues" in query:
                return {"errors": [{"message": "Field 'subIssues' doesn't exist on type 'Issue'"}]}
            repo = f"{v['owner']}/{v['name']}"
            if (repo, v["number"]) in self.pulls or (repo, v["number"]) not in self.issues:
                return {
                    "data": {"repository": {"issue": None}},
                    "errors": [
                        {
                            "type": "NOT_FOUND",
                            "message": "Could not resolve to an Issue with the number of "
                            f"{v['number']}.",
                        }
                    ],
                }
            return {"data": {"repository": {"issue": self._view(self.issues[(repo, v["number"])])}}}
        raise AssertionError(f"unexpected query: {query}")

    def rest(self, method, path, body):
        url = urlparse(path)
        if method == "GET" and url.path == "/user/repos":
            page = int(parse_qs(url.query)["page"][0])
            items = [
                {"full_name": n, "node_id": n}
                for n in self.all_repos[(page - 1) * 100 : page * 100]
            ]
            more = page * 100 < len(self.all_repos)
            return 200, {"Link": '<x>; rel="next"'} if more else {}, items
        if m := re.fullmatch(r"/repos/([\w-]+/[\w-]+)/issues", url.path):
            repo = m.group(1)
            n = 1 + max([k[1] for k in self.issues if k[0] == repo] or [0])
            issue = self.add(repo, n, body["title"], body.get("body", ""), body.get("labels", []))
            return 201, {}, {"number": n, "node_id": issue["id"]}
        if m := re.fullmatch(r"/repos/([\w-]+/[\w-]+)/issues/(\d+)", url.path):
            issue = self.issues[(m.group(1), int(m.group(2)))]
            issue["body"] = body["body"]
            self._touch(issue)
            return 200, {}, {"number": issue["number"]}
        raise AssertionError(f"unexpected request: {method} {path}")

    def send(self, method, url, headers, body):
        payload = json.loads(body) if body else None
        path = url.removeprefix("https://api.github.com")
        self.requests.append((method, path, payload))
        assert headers["Authorization"] == "Bearer ghp_test"
        if path == "/graphql":
            return (
                200,
                {},
                json.dumps(self.graphql(payload["query"], payload["variables"])).encode(),
            )
        status, hdrs, data = self.rest(method, path, payload)
        return status, hdrs, json.dumps(data).encode()

    def writes(self):
        return [
            r
            for r in self.requests
            if r[0] != "GET" and not (r[1] == "/graphql" and "mutation" not in r[2]["query"])
        ]
