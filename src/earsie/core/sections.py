"""The sections earsie manages inside a ticket description.

`earsie export` and `earsie publish` write them at the end of the description.
Everything else in the description belongs to the people who wrote it, and is
what a requirement's content hash is computed from.
"""

from __future__ import annotations

import hashlib
import re

REQUIREMENTS_TITLE = "Requirements (EARS)"
SCENARIOS_TITLE = "Acceptance criteria (Gherkin)"
MANAGED = (REQUIREMENTS_TITLE, SCENARIOS_TITLE)

_HEADING = re.compile(r"^#{1,6}[ \t]+(.*?)[ \t]*$")
_FENCE = re.compile(r"^(`{3,}|~{3,})")


def _split(description: str) -> tuple[list[list[str]], list[str]]:
    """(segments outside the managed sections, lines of the managed sections).

    A managed section runs from its heading to the next heading or the end.
    Headings inside fenced code blocks are not headings.
    """
    lines = description.replace("\r\n", "\n").split("\n")
    segments: list[list[str]] = [[]]
    managed: list[str] = []
    skipping, fence = False, None
    for line in lines:
        stripped = line.strip()
        if fence:
            if stripped.startswith(fence):
                fence = None
        elif m := _FENCE.match(stripped):
            fence = m.group(1)
        elif h := _HEADING.match(line):
            if h.group(1) in MANAGED:
                skipping = True
                segments.append([])
                managed.append(line)
                continue
            skipping = False
        (managed if skipping else segments[-1]).append(line)
    return segments, managed


def managed_text(description: str) -> str:
    """Only the managed sections of a description."""
    return "\n".join(_split(description)[1])


def strip_sections(description: str) -> str:
    """The description without the managed sections."""
    segments, _ = _split(description)
    if len(segments) == 1:
        return description.replace("\r\n", "\n")
    texts = ["\n".join(s) for s in segments]
    parts = [texts[0].rstrip()] + [t.strip() for t in texts[1:]]
    return "\n\n".join(p for p in parts if p)


def render_requirements(texts: list[str]) -> str:
    # A plain numbered list: the full ID would make the tracker link the issue to itself.
    lines = [f"## {REQUIREMENTS_TITLE}", ""]
    lines += [f"{n}. {text}" for n, text in enumerate(texts, 1)]
    return "\n".join(lines) + "\n"


def render_scenarios(scenarios: list[str]) -> str:
    body = "\n\n".join(s.strip("\n") for s in scenarios)
    return f"## {SCENARIOS_TITLE}\n\n```gherkin\n{body}\n```\n"


def with_sections(description: str, sections: list[str]) -> str:
    """The description with the managed sections replaced, or added at the end."""
    base = strip_sections(description).strip()
    managed = "\n\n".join(s.strip() for s in sections if s.strip())
    return "\n\n".join(p for p in (base, managed) if p) + "\n"


def content_hash(title: str, description: str) -> str:
    """Hash of what a requirement is written from: the title and description,
    without the managed sections, so publishing does not make requirements look
    out of date."""
    body = "\n".join(line.rstrip() for line in strip_sections(description).strip().split("\n"))
    return hashlib.sha256(f"{title.strip()}\n\n{body}".encode()).hexdigest()
