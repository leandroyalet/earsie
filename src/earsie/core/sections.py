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
_FENCE_OPEN = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_LIST_ITEM = re.compile(r"^\s*\d+\\?[.)][ \t]+\S")  # also "1\. ", as some trackers save it


def fenced_blocks(lines: list[str]) -> dict[int, int]:
    """Fenced code blocks, as {first line: last line}, following CommonMark.

    A backtick fence's info string has no backticks (so "```x``` is ..." is
    inline code, not a fence), a fence closes on a bare run of the same
    character at least as long, and a fence that never closes is ignored.
    """
    out: dict[int, int] = {}
    i = 0
    while i < len(lines):
        m = _FENCE_OPEN.match(lines[i])
        if m and not (m.group(1)[0] == "`" and "`" in m.group(2)):
            run = m.group(1)
            close = re.compile(rf"^ {{0,3}}{re.escape(run[0])}{{{len(run)},}}[ \t]*$")
            end = next((j for j in range(i + 1, len(lines)) if close.match(lines[j])), None)
            if end is not None:
                out[i] = end
                i = end + 1
                continue
        i += 1
    return out


def _split(description: str) -> tuple[list[list[str]], list[str]]:
    """(segments outside the managed sections, lines of the managed sections).

    A managed section holds only what earsie writes there: its heading, blank
    lines, and a numbered list (requirements) or fenced blocks (scenarios).
    It ends at the next heading or at the first line earsie would not have
    written, so text someone adds after it is theirs: it is kept, and counted
    in the content hash. Headings inside fenced code blocks are not headings.
    """
    lines = description.replace("\r\n", "\n").split("\n")
    fences = fenced_blocks(lines)
    segments: list[list[str]] = [[]]
    managed: list[str] = []
    section: str | None = None  # the managed section being read, if any
    i = 0
    while i < len(lines):
        line = lines[i]
        if i in fences:
            block = lines[i : fences[i] + 1]
            if section == SCENARIOS_TITLE:
                managed += block
            else:
                section = None
                segments[-1] += block
            i = fences[i] + 1
            continue
        if h := _HEADING.match(line):
            if h.group(1) in MANAGED:
                section = h.group(1)
                segments.append([])
                managed.append(line)
                i += 1
                continue
            section = None
        elif (
            section
            and line.strip()
            and not (section == REQUIREMENTS_TITLE and _LIST_ITEM.match(line))
        ):
            section = None  # text earsie did not write: it belongs to the description
        (managed if section else segments[-1]).append(line)
        i += 1
    return segments, managed


def _trim(text: str) -> str:
    """Without leading and trailing blank lines; indentation is kept."""
    lines = text.split("\n")
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines).rstrip()


def managed_text(description: str) -> str:
    """Only the managed sections of a description."""
    return "\n".join(_split(description)[1])


def strip_sections(description: str) -> str:
    """The description without the managed sections."""
    segments, _ = _split(description)
    if len(segments) == 1:
        return description.replace("\r\n", "\n")
    parts = [_trim("\n".join(s)) for s in segments]
    return "\n\n".join(p for p in parts if p)


def render_requirements(texts: list[str]) -> str:
    # A plain numbered list: the full ID would make the tracker link the issue to itself.
    lines = [f"## {REQUIREMENTS_TITLE}", ""]
    lines += [f"{n}. {text}" for n, text in enumerate(texts, 1)]
    return "\n".join(lines) + "\n"


def render_scenarios(scenarios: list[str]) -> str:
    body = "\n\n".join(s.strip("\n") for s in scenarios)
    # Longer than any run of backticks inside, so a ``` doc string cannot close it.
    fence = "`" * max([3, *(len(run) + 1 for run in re.findall(r"`+", body))])
    return f"## {SCENARIOS_TITLE}\n\n{fence}gherkin\n{body}\n{fence}\n"


def with_sections(description: str, sections: list[str]) -> str:
    """The description with the managed sections replaced, or added at the end."""
    base = _trim(strip_sections(description))
    managed = "\n\n".join(s.strip() for s in sections if s.strip())
    return "\n\n".join(p for p in (base, managed) if p) + "\n"


def content_hash(title: str, description: str) -> str:
    """Hash of what a requirement is written from: the title and description,
    without the managed sections, so publishing does not make requirements look
    out of date."""
    body = "\n".join(line.rstrip() for line in strip_sections(description).strip().split("\n"))
    return hashlib.sha256(f"{title.strip()}\n\n{body}".encode()).hexdigest()
