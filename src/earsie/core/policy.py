"""Which specification a ticket needs, and whether it has it.

A policy says whether a ticket needs EARS requirements and Gherkin scenarios:
"required", "optional" or "none". Rules in earsie.toml pick a policy from the
ticket's attributes; the first rule that matches wins. Everything here is
deterministic and does no I/O.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from .model import WARNING, Finding, Ticket

REQUIRED, OPTIONAL, NONE = "required", "optional", "none"
NEEDS = (REQUIRED, OPTIONAL, NONE)

DEFAULT = "default"
MATCH_KEYS: dict[str, type] = {
    "labels_any": list,
    "labels_all": list,
    "has_parent": bool,
    "has_children": bool,
    "provider": str,
    "team": str,
    "repo": str,
    "project": str,
    "kind": str,
    "state": str,
}
POLICY_RULES = ("policy-ears-missing", "policy-gherkin-missing")


@dataclass(frozen=True)
class Policy:
    name: str
    ears: str
    gherkin: str


BUILTIN = {
    DEFAULT: Policy(DEFAULT, OPTIONAL, OPTIONAL),
    NONE: Policy(NONE, NONE, NONE),
}


@dataclass
class PolicyRule:
    match: dict[str, object]
    policy: str


def _same(a: object, b: object) -> bool:
    return isinstance(a, str) and isinstance(b, str) and a.lower() == b.lower()


def matches(match: dict[str, object], ticket: Ticket) -> bool:
    labels = {label.lower() for label in ticket.labels}
    for key, want in match.items():
        if key == "labels_any":
            ok = any(str(w).lower() in labels for w in want)
        elif key == "labels_all":
            ok = all(str(w).lower() in labels for w in want)
        elif key == "has_parent":
            ok = (ticket.parent is not None) == want
        elif key == "has_children":
            ok = bool(ticket.children) == want
        else:
            ok = _same(getattr(ticket, key), want)
        if not ok:
            return False
    return True


def select(
    ticket: Ticket,
    policies: dict[str, Policy],
    rules: list[PolicyRule],
    default: str,
    overrides: dict[str, str],
) -> tuple[Policy, str]:
    """The ticket's policy, and why it was chosen, in words."""
    if ticket.identifier in overrides:
        name = overrides[ticket.identifier]
        return policies[name], f"set for {ticket.identifier} in earsie.toml"
    for i, rule in enumerate(rules, 1):
        if matches(rule.match, ticket):
            shown = ", ".join(f"{k} = {json.dumps(v)}" for k, v in rule.match.items())
            shown = shown or "any ticket"
            return policies[rule.policy], f"policy rule {i} ({shown})"
    return policies[default], "default policy"


@dataclass
class Coverage:
    policy: Policy
    reason: str
    approved: list[str] = field(default_factory=list)
    drafts: list[str] = field(default_factory=list)
    covered: list[str] = field(default_factory=list)
    uncovered: list[str] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        return not self.findings


def evaluate(
    policy: Policy,
    reason: str,
    requirements: list[tuple[str, str | None]],
    covered_ids: set[str],
) -> Coverage:
    """Compare what a ticket has with what its policy needs.

    `requirements` are (ID, status) of the requirements derived from the ticket;
    `covered_ids` are requirement IDs that at least one approved scenario covers.
    """
    c = Coverage(policy, reason)
    c.approved = [i for i, s in requirements if s == "approved"]
    c.drafts = [i for i, s in requirements if s == "draft"]
    c.covered = [i for i in c.approved if i in covered_ids]
    c.uncovered = [i for i in c.approved if i not in covered_ids]

    if policy.ears == REQUIRED and not c.approved:
        drafts = f" ({len(c.drafts)} still draft)" if c.drafts else ""
        c.findings.append(
            Finding(
                "policy-ears-missing",
                WARNING,
                f"Policy '{policy.name}' requires EARS requirements; none is approved{drafts}.",
            )
        )
    if policy.gherkin == REQUIRED:
        if not c.approved:
            message = "there are no approved requirements to cover yet"
        elif c.uncovered:
            message = f"no approved scenario covers {', '.join(c.uncovered)}"
        else:
            message = ""
        if message:
            c.findings.append(
                Finding(
                    "policy-gherkin-missing",
                    WARNING,
                    f"Policy '{policy.name}' requires Gherkin scenarios; {message}.",
                )
            )
    return c
