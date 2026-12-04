# earsie

Validate, author and organize software requirements written in
[EARS](https://alistairmavin.com/ears/) (Easy Approach to Requirements Syntax),
with optional [Gherkin](https://cucumber.io/docs/gherkin/reference/) scenarios
as acceptance criteria, linked to tickets in Linear, GitHub or the repo itself.

`earsie` helps people write requirements that others can read and test. It is
deterministic and uses no LLM: it checks structure and never writes or
rewrites content. It is meant to be run by you, or by Claude Code through the
skill it installs. Everything works locally; the network is used only by the
commands that talk to a tracker (`fetch`, `publish`, `ticket create|link` for
Linear or GitHub, `projects`, `doctor --online`).

## Install

```sh
uv tool install /path/to/earsie   # or a git URL: uv tool install git+<url>
earsie install     # the Claude Code skill, for every project (~/.claude/skills/earsie)
earsie doctor      # what is set up and what is missing
```

`uv tool` gives earsie its own environment, so it never touches the
dependencies of the project you work in (`pipx install` works the same way).
Both `install` and `doctor` are safe to run any time.

To update: `uv tool upgrade earsie && earsie install`. `install` replaces a
skill file it wrote earlier, and leaves one you have edited alone unless you
pass `--force`. `earsie install --project .` puts the skill in one project
instead (`earsie init --update-skill` refreshes it, with the same rule). When
both exist, Claude Code uses the one in `~/.claude/skills/`; `earsie doctor`
says which.

## Requirements repo

Requirements live in their own repo, one per product, marked by `earsie.toml`:

```
earsie.toml
requirements/
  platform/              # a component, declared in earsie.toml
    login.md             # a feature: its requirements
    login.feature        # optional: Gherkin scenarios for them
  billing-app/
    refunds.md
.earsie/
  ids.json               # ID counters, so numbers are never reused
  tickets/LOC-1.json     # local tickets, if you use them
```

```sh
earsie init --name acme \
  --component "platform:PLAT:the platform" \
  --component "billing-app:BILL:the billing app"
```

Each component declares a folder, an ID prefix and the subject phrases allowed
before `shall`. Run `earsie init` with no options to be asked for them.

## Requirement entries

```markdown
### PLAT-001
When a user signs in, the platform shall record the sign-in time.

- status: draft

Free-form notes, ignored by the checker.
```

- `status` is `draft`, `approved` or `deprecated`.
- Requirements derived from a ticket are named `<TICKET>.<n>` (for example
  `ENG-123.2`) and carry `- source: ENG-123 @ <hash>`.
- Level-3 headings are reserved for requirement IDs.

```sh
earsie new                 # guided: pick a pattern, fill the slots
earsie new -c platform -f login --when "a user signs in" --response "record the sign-in time"
earsie check               # everything; exit code 1 on any error
earsie check requirements/billing-app --json
earsie check --text "The platform shall respond within 200 ms."
earsie list --by pattern   # or component, feature, status, source
earsie approve PLAT-001    # refused for a requirement with errors
earsie deprecate PLAT-003
earsie move PLAT-002 -c billing-app -f audit-trail   # ID, metadata and notes are kept
earsie add-component "mobile-app:MOB:the mobile app"
```

`new` writes a requirement only if it has no errors, and always as `draft`.

## Gherkin scenarios (optional)

Scenarios go in a `.feature` file beside the requirements they test, tagged
with the requirement IDs:

```gherkin
Feature: Refunds

  @ENG-123.1 @draft
  Scenario: A refund over the limit waits for a manager
    Given an order of 800 EUR
    When the customer asks for a full refund
    Then the refund waits for manager approval
```

`earsie check` checks their structure (a Feature, steps in Given/When/Then
order, a Then in every scenario, a column in every Examples table for each
outline placeholder, consistent tables, closed doc strings) and that every
requirement tag names a requirement that exists. A requirement tag is a
derived ID (`@ENG-123.1`) or one with a component prefix (`@PLAT-001`); other
tags, such as ticket keys (`@ENG-123`), are left alone. Tags on `Examples`
count for their scenario. `@draft` marks a scenario not yet approved;
`earsie approve requirements/billing-app/refunds.feature [--scenario NAME]`
removes it from scenarios with no errors, changing nothing else in the file.
Only approved scenarios with no errors count as acceptance criteria. `earsie
trace` lists the scenarios of each requirement.

## Tickets and policies

A ticket is a Linear issue, a GitHub issue, or a local ticket kept in the repo.
Not every ticket needs a formal specification, and a parent and its children
rarely need the same. Policies say what each ticket needs:

```toml
[policies.epic]
ears = "optional"        # "required", "optional" or "none"
gherkin = "none"

[policies.story]
ears = "required"
gherkin = "required"

[[policy_rules]]                         # the first matching rule wins
match = { has_children = true }
policy = "epic"

[[policy_rules]]
match = { labels_any = ["acceptance"] }
policy = "story"

[tickets."ENG-40"]                       # one ticket, set by hand
policy = "story"
```

Rules can match `labels_any`, `labels_all`, `has_parent`, `has_children`,
`provider`, `team`, `repo`, `project`, `kind` and `state`. With no rule
matching, `default_policy` applies (the built-in `default`: both optional,
nothing required). The built-in `none` needs nothing. Neither built-in can be
redefined; define your own policy and set `default_policy` to it.

```sh
earsie status ENG-100 --tree   # each ticket's policy, why, and what is missing
earsie ticket list             # stored tickets with policy and parent
earsie ticket create local --title "Refunds" --description "..."
earsie ticket create local --title "Manager approval" --parent LOC-1 --label acceptance
earsie ticket edit LOC-2 --description "..."
earsie ticket link LOC-3 --parent LOC-1
```

`check` reports unmet policies as `policy-ears-missing` and
`policy-gherkin-missing` (warnings by default). A ticket's EARS need is met by
one approved requirement derived from it; its Gherkin need, when every
approved requirement has an approved scenario.

## Linear and GitHub

`earsie` reads tickets from the tracker and keeps a snapshot of each one. A
requirement records a hash of its ticket's title and description; when a later
fetch brings different content, `fetch`, `check`, `list` and `trace` flag the
requirement and `trace` shows what changed. No requirement is edited. Once you
have reviewed it:

```sh
earsie trace ENG-123.1 --reviewed
```

```sh
earsie fetch ENG-123                 # Linear
earsie fetch acme/billing#7          # GitHub, stored as BGH-7
earsie fetch ENG-100 --children      # a parent and its sub-tickets (up to 500)
earsie projects linear               # teams and projects; 'github' lists repos
earsie ticket create linear --team ENG --title "..." --parent ENG-100 --yes
earsie ticket create github --repo acme/billing --title "..." --yes
earsie ticket link ENG-124 --parent ENG-100 --yes
earsie import issues.json            # issue JSON from anywhere else
```

Commands that change a tracker show what they would send and send nothing
without `--yes`.

**Linear.** Create a personal API key (Settings > Account > Security &
Access): Read to fetch, Read and Write to create, link and publish. Restrict
it to the teams you need, and export it:

```sh
export LINEAR_API_KEY=lin_api_...
```

Optionally list your teams in `earsie.toml` (`[providers.linear] teams =
["ENG"]`); with one team, `ticket create` needs no `--team`.

**GitHub.** Give each repo a short key; it names the repo's issues in
requirement IDs:

```toml
[providers.github]
repos = [{ repo = "acme/billing", key = "BGH" }]
```

The token comes from `GITHUB_TOKEN` or `GH_TOKEN` (a fine-grained token with
Issues read, or read and write), or from a signed-in GitHub CLI
(`gh auth login`). Parents and children are GitHub sub-issues; on a server
without them, tickets have no relations. GitHub Projects are not supported yet.

**Local tickets** use the key `LOC` (change it with `[providers.local] key`).

Keys are never written to any file, by `earsie` or in a requirements repo.
Ticket keys must not be the same as a component prefix.

## Publishing

```sh
earsie publish ENG-123          # fetch, check, and show the change
earsie publish ENG-123 --yes    # write it
earsie export ENG-123           # the same sections, to paste by hand
```

`publish` writes the approved requirements of a ticket into its description,
under "Requirements (EARS)", and its approved scenarios under "Acceptance
criteria (Gherkin)" unless the ticket's policy says `gherkin = "none"`. Only
these sections change; the rest of the description is kept as it is in the
tracker, and the sections are left out of the content hash, so publishing does
not flag anything as changed. A section holds only what earsie writes there:
its heading, the numbered list, the fenced scenarios. Anything else, such as a
note someone adds below it, belongs to the description: it counts as a change
to review, and the next publish keeps it, above the sections.

It refuses when nothing is approved, when the ticket changed after a
requirement was written (review it first), or when the policy is not met
(`--allow-incomplete` overrides). Before writing it checks that the ticket did
not change meanwhile; afterwards it fetches the ticket again and warns if the
tracker reformatted the sections.

## With Claude Code

`earsie install` puts a skill in `~/.claude/skills/earsie/`. It teaches Claude
Code to fetch a ticket, check its policy, draft EARS requirements and Gherkin
scenarios, check each one, and add them as drafts. Approving, marking changed
tickets as reviewed, and every change to a tracker stay with you: Claude Code
shows you what `publish` or `ticket create` would send, and adds `--yes` only
when you agree.

## What is checked

EARS syntax (always errors):

```
Where <feature>, while <state>, when <trigger>, if <condition>, then
the <subject> shall <response>.
```

Every clause is optional. Clauses must be separated by commas and appear in
that order, `If` needs `then`, the modal verb must be `shall`, and the subject
must be a phrase declared in `earsie.toml`. `During` is accepted in place of
`While`, as in the EARS paper.

Quality rules (warnings by default; set each to `off`, `warning` or `error`
under `[rules]` in `earsie.toml`):

| Rule | Flags |
|---|---|
| `vague-term` | "fast", "user-friendly", "etc." (list editable under `[vague_terms]`) |
| `multiple-shall` | more than one `shall` in a sentence |
| `joined-response` | "and/or", or several actions joined in one response |
| `unmeasurable` | "quickly", "large" with no number anywhere in the sentence |
| `escape-clause` | "if possible", "where feasible" |
| `negative-ubiquitous` | `shall not` with no condition |
| `pronoun` | "it", "they" in the response |
| `passive-voice` | passive response with no actor |
| `misplaced-clause` | a condition after `shall`, or two clauses with no comma between them |
| `source-changed` | the requirement's ticket changed after it was written |
| `policy-ears-missing`, `policy-gherkin-missing` | a ticket's policy is not met |
| `gherkin-multiple-cycles`, `gherkin-untraced`, `gherkin-deprecated-requirement` | a scenario with a second When/Then, no requirement tag, or a deprecated requirement |

`joined-response` (action detection), `passive-voice` and `misplaced-clause`
are word-pattern heuristics and are reported as low confidence.

Exit codes: 0 ok, 1 findings or refused, 2 usage or configuration, 3 tracker
or network.

## Development

```sh
uv sync
uv run pytest
uv run ruff check
```

The code is in four layers: `core/` (EARS, quality rules, Gherkin, policies,
managed sections; no I/O), `storage/` (files), `providers/` (Linear, GitHub,
local tickets; the only network code, on the standard library) and
`services/` (the use cases the CLI calls). This repo is itself an earsie
requirements repo: `earsie status LOC-1 --tree` shows the roadmap.
