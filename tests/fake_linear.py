"""An in-memory stand-in for Linear's GraphQL API, enough for the adapter's queries."""

import json
import re

from earsie.providers import http


class FakeLinear:
    def __init__(self, monkeypatch):
        self.teams = [{"id": "team-eng", "key": "ENG", "name": "Engineering"}]
        self.projects = [{"id": f"p{i}", "name": f"Project {i}"} for i in range(3)]
        self.labels = [
            {"id": "lab-acc", "name": "acceptance", "team": None},
            {"id": "lab-ops", "name": "ops", "team": {"key": "OPS"}},
        ]
        self.issues: dict[str, dict] = {}
        self.requests: list[dict] = []
        self.clock = 0
        self.after_get = None  # called with the issue after each issue query
        self.on_update = None  # may change the description Linear stores
        monkeypatch.setattr(http, "_send", self.send)
        monkeypatch.setattr(http, "sleep", lambda seconds: None)
        monkeypatch.setenv("LINEAR_API_KEY", "lin_api_test")

    def add(self, key, title="Title", description="", labels=(), parent=None):
        self.clock += 1
        self.issues[key] = {
            "id": f"uuid-{key}",
            "identifier": key,
            "title": title,
            "description": description,
            "url": f"https://linear.app/x/issue/{key}",
            "updatedAt": f"2026-12-01T00:00:{self.clock:02d}Z",
            "state": {"name": "Todo"},
            "labels": {"nodes": [{"name": n} for n in labels]},
            "parent": None,
            "project": None,
        }
        if parent:
            self.issues[key]["parent"] = {"identifier": parent}
        return self.issues[key]

    def _view(self, issue):
        children = [
            {"identifier": k} for k, i in self.issues.items()
            if (i.get("parent") or {}).get("identifier") == issue["identifier"]
        ]  # fmt: skip
        return issue | {"children": {"nodes": children}}

    def _by_uuid(self, uuid):
        return next(i for i in self.issues.values() if i["id"] == uuid)

    def _touch(self, issue):
        self.clock += 1
        issue["updatedAt"] = f"2026-12-01T00:00:{self.clock:02d}Z"

    def answer(self, query, v):
        if "issueCreate" in query:
            inp = v["input"]
            n = 1 + max([int(k.split("-")[1]) for k in self.issues] or [0])
            parent = self._by_uuid(inp["parentId"])["identifier"] if "parentId" in inp else None
            labels = [lab["name"] for lab in self.labels if lab["id"] in inp.get("labelIds", [])]
            issue = self.add(f"ENG-{n}", inp["title"], inp["description"], labels, parent)
            return {"issueCreate": {"success": True, "issue": self._view(issue)}}
        if "issueUpdate" in query:
            issue = self._by_uuid(v["id"])
            changes = dict(v["input"])
            if "parentId" in changes:
                issue["parent"] = {
                    "identifier": self._by_uuid(changes.pop("parentId"))["identifier"]
                }
            if "description" in changes:
                text = changes.pop("description")
                issue["description"] = self.on_update(text) if self.on_update else text
            self._touch(issue)
            return {"issueUpdate": {"success": True, "issue": self._view(issue)}}
        if "issueLabels" in query:
            names = {n.lower() for n in v["names"]}
            return {
                "issueLabels": {
                    "nodes": [lab for lab in self.labels if lab["name"].lower() in names]
                }
            }
        if "teams(filter" in query:
            return {"teams": {"nodes": [t for t in self.teams if t["key"] == v["key"]]}}
        for name, items in (("teams", self.teams), ("projects", self.projects)):
            if f"{name}(first" in query:
                start = int(v["after"] or 0)
                page = items[start : start + 2]  # small pages, to exercise pagination
                more = start + 2 < len(items)
                return {
                    name: {
                        "nodes": page,
                        "pageInfo": {"hasNextPage": more, "endCursor": str(start + 2)},
                    }
                }
        if re.search(r"\bissue\(id", query):
            issue = self.issues.get(v["id"])
            if issue and self.after_get:
                self.after_get(issue)
            return {"issue": self._view(issue) if issue else None}
        raise AssertionError(f"unexpected query: {query}")

    def send(self, method, url, headers, body):
        payload = json.loads(body)
        self.requests.append(payload)
        data = self.answer(payload["query"], payload.get("variables") or {})
        return 200, {}, json.dumps({"data": data}).encode()

    def mutations(self):
        return [r for r in self.requests if r["query"].startswith("mutation")]
