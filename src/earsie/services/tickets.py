"""Use cases about tickets: storing, fetching, and the requirements they lead to."""

from __future__ import annotations

from dataclasses import dataclass, replace

from .. import providers
from ..core import policy
from ..core.model import OFF, TICKET_KEY_RE, Ticket
from ..storage import requirements as store
from ..storage import tickets
from ..storage.config import Config


@dataclass
class Stored:
    ticket: Ticket
    outcome: str  # new | unchanged | changed
    stale: list[str]  # requirements written from an earlier version
    diff: str | None
    policy_changed: tuple[str, str] | None = None  # (before, now), when the fetch changed it


def resolve_key(cfg: Config, ref: str) -> str:
    """A ticket key from what a user typed: ENG-12, eng-12, or owner/repo#7."""
    ref = ref.strip()
    if "#" in ref:
        repo, _, number = ref.partition("#")
        key = cfg.github_key(repo)
        if key is None:
            raise tickets.TicketError(
                f"repo '{repo}' has no key in earsie.toml; add it under "
                '[[providers.github.repos]] with a short key, e.g. key = "BGH"'
            )
        if not number.isdigit():
            raise tickets.TicketError(f"'{ref}' is not an issue reference such as owner/repo#7")
        return f"{key}-{number}"
    key = ref.upper()
    if not TICKET_KEY_RE.match(key):
        raise tickets.TicketError(f"'{ref}' is not a ticket key such as ENG-123")
    return key


def check_keys(cfg: Config, items: list[Ticket]) -> None:
    for t in items:
        if t.team in cfg.prefixes:
            raise tickets.TicketError(
                f"{t.identifier}: team key '{t.team}' is also a component prefix in earsie.toml; "
                "rename the prefix so the two kinds of ID cannot be confused"
            )


def store_all(cfg: Config, items: list[Ticket]) -> list[Stored]:
    """Store tickets and report requirements whose source changed. Edits no requirement."""
    check_keys(cfg, items)
    entries = store.load_all(cfg)[0]
    out = []
    for t in items:
        outcome, previous = tickets.save(cfg, t)
        # Labels, state and sub-tickets pick the policy: a fetch can change it.
        changed = None
        if previous is not None:
            before, now = policy_for(cfg, previous)[0].name, policy_for(cfg, t)[0].name
            changed = (before, now) if before != now else None
        stale = [
            e.id
            for e in entries
            if e.source and e.source[0] == t.identifier and not t.hash.startswith(e.source[1])
        ]
        diff = tickets.diff(previous, t) if stale and outcome == "changed" else None
        out.append(Stored(t, outcome, stale, diff, changed))
    return out


def fetch(cfg: Config, refs: list[str], children: bool = False, limit: int = 500) -> list[Stored]:
    """Read tickets from their trackers and store them. With `children`, follow sub-tickets.

    Stops with an error past `limit` tickets rather than storing part of a tree silently.
    """
    queue = [resolve_key(cfg, r) for r in refs]
    seen: set[str] = set()
    fetched: list[Ticket] = []
    adapters: dict[str, providers.Provider] = {}
    while queue and len(fetched) < limit:
        key = queue.pop(0)
        if key in seen:
            continue
        seen.add(key)
        name = tickets.provider_for(cfg, key)
        if name not in adapters:
            adapters[name] = providers.get(cfg, name)
        ticket = adapters[name].get(key)
        fetched.append(ticket)
        if children:
            queue += [c for c in ticket.children if TICKET_KEY_RE.match(c)]
    if [k for k in queue if k not in seen]:
        raise tickets.TicketError(
            f"more than {limit} tickets under {', '.join(refs)}; nothing was stored. "
            "Fetch smaller parts of the tree",
            "refused",
        )
    return store_all(cfg, fetched)


def policy_for(cfg: Config, ticket: Ticket) -> tuple[policy.Policy, str]:
    return policy.select(
        ticket, cfg.policies, list(cfg.policy_rules), cfg.default_policy, cfg.ticket_policies
    )


def covered_ids(cfg: Config) -> set[str]:
    """Requirement IDs covered by at least one approved scenario."""
    from .scenarios import covered

    return covered(cfg)


def coverage(
    cfg: Config, ticket: Ticket, entries: list | None = None, covered: set[str] | None = None
) -> policy.Coverage:
    entries = store.load_all(cfg)[0] if entries is None else entries
    chosen, reason = policy_for(cfg, ticket)
    from .requirements import approval_changed

    # A requirement changed after its approval needs approving again: a draft.
    derived = [
        (e.id, "draft" if approval_changed(e) else e.meta.get("status"))
        for e in entries
        if e.source and e.source[0] == ticket.identifier
    ]
    result = policy.evaluate(
        chosen, reason, derived, covered_ids(cfg) if covered is None else covered
    )
    findings = []
    for f in result.findings:
        severity = cfg.rule_severity.get(f.rule, f.severity)
        if severity != OFF:
            findings.append(replace(f, severity=severity))
    result.findings = findings
    return result


@dataclass
class StatusRow:
    key: str
    depth: int
    ticket: Ticket | None
    coverage: policy.Coverage | None


def status(cfg: Config, key: str, tree: bool = False) -> list[StatusRow]:
    entries = store.load_all(cfg)[0]
    covered = covered_ids(cfg)
    rows: list[StatusRow] = []
    seen: set[str] = set()

    def visit(k: str, depth: int) -> None:
        if k in seen:
            return
        seen.add(k)
        t = tickets.load(cfg, k) if TICKET_KEY_RE.match(k) else None
        rows.append(StatusRow(k, depth, t, coverage(cfg, t, entries, covered) if t else None))
        if tree and t:
            for child in t.children:
                visit(child, depth + 1)

    visit(key, 0)
    if rows[0].ticket is None:
        raise tickets.TicketError(f"no stored ticket {key}; fetch it first", "not_found")
    return rows


@dataclass
class CreatePlan:
    provider: str
    scope: str | None  # Linear team or GitHub repo
    title: str
    description: str
    parent: str | None
    labels: list[str]


def plan_create(
    cfg: Config,
    provider_name: str,
    title: str,
    description: str = "",
    scope: str | None = None,
    parent: str | None = None,
    labels: list[str] | None = None,
) -> CreatePlan:
    """What `create` would send, checked without contacting the tracker, so a
    preview refuses what the write would refuse."""
    if not title.strip():
        raise tickets.TicketError("a ticket needs a title")
    parent = resolve_key(cfg, parent) if parent else None
    if parent and provider_name != "local" and tickets.provider_for(cfg, parent) != provider_name:
        raise tickets.TicketError(
            f"{parent} is in {tickets.provider_for(cfg, parent)}: a {provider_name} ticket "
            "cannot be its sub-ticket (they would be in different trackers)"
        )
    if provider_name == "linear":
        if not scope:
            if parent:
                scope = parent.split("-", 1)[0]
            elif len(cfg.linear_teams) == 1:
                scope = cfg.linear_teams[0]
            else:
                raise tickets.TicketError("Linear needs a team: pass --team, e.g. --team ENG")
        scope = scope.upper()
        if cfg.linear_teams and scope not in cfg.linear_teams:
            raise tickets.TicketError(
                f"team '{scope}' is not in [providers.linear] teams "
                f"({', '.join(cfg.linear_teams)}) in earsie.toml"
            )
    if provider_name == "github":
        if not scope and parent:
            scope = cfg.github_repos.get(parent.split("-", 1)[0])
        if not scope:
            raise tickets.TicketError("GitHub needs a repo: pass --repo owner/name")
        if cfg.github_key(scope) is None:
            raise tickets.TicketError(
                f"repo '{scope}' has no key in earsie.toml; add it under [[providers.github.repos]]"
            )
    return CreatePlan(provider_name, scope, title.strip(), description, parent, labels or [])


def create(
    cfg: Config,
    provider_name: str,
    title: str,
    description: str = "",
    scope: str | None = None,
    parent: str | None = None,
    labels: list[str] | None = None,
) -> Ticket:
    """Create a ticket in a tracker (or locally) and store it."""
    p = plan_create(cfg, provider_name, title, description, scope, parent, labels)
    parent = p.parent
    adapter = providers.get(cfg, provider_name)
    ticket = adapter.create(p.scope, p.title, description, parent=parent, labels=labels)
    if provider_name != "local":
        store_all(cfg, [ticket])
        if parent:
            _refresh(cfg, [parent])
    return ticket


def plan_link(cfg: Config, child: str, parent: str) -> tuple[str, str, str]:
    """(child, parent, tracker), checked without contacting the tracker."""
    child, parent = resolve_key(cfg, child), resolve_key(cfg, parent)
    if child == parent:
        raise tickets.TicketError(f"{child} cannot be a sub-ticket of itself")
    name = tickets.provider_for(cfg, child)
    if name != "local" and tickets.provider_for(cfg, parent) != name:
        raise tickets.TicketError(f"{child} and {parent} are in different trackers")
    return child, parent, name


def link(cfg: Config, child: str, parent: str, replace: bool = False) -> None:
    """Make one ticket the sub-ticket of another, in its tracker."""
    child, parent, name = plan_link(cfg, child, parent)
    providers.get(cfg, name).set_parent(child, parent, replace=replace)
    if name != "local":
        _refresh(cfg, [child, parent])


def _refresh(cfg: Config, keys: list[str]) -> None:
    """Store the current version of tickets after earsie changed their relations."""
    stored = [t for k in keys if (t := tickets.load(cfg, k)) is not None]
    if stored:
        fetch(cfg, [t.identifier for t in stored])
