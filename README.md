# earsie

Validate, author and organize software requirements written in
[EARS](https://alistairmavin.com/ears/) (Easy Approach to Requirements Syntax).

`earsie` is deterministic and uses no LLM. The only command that uses the
network is `earsie fetch`, which reads issues from Linear. It is meant to be
run by you, or by Claude Code in a draft → check → fix loop.

## Install

```sh
uv tool install /path/to/earsie     # or, while developing: uv sync && uv run earsie
```

## Requirements repo

Requirements live in their own repo, one per product, marked by `earsie.toml`:

```
earsie.toml
requirements/
  platform/            # a component, declared in earsie.toml
    login.md           # a feature
  billing-app/
    refunds.md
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
- Requirements derived from an issue are named `<ISSUE>.<n>` (for example
  `ENG-123.2`) and carry `- source: ENG-123 @ <hash>`.
- Level-3 headings are reserved for requirement IDs.

## Commands

```sh
earsie new                 # guided: pick a pattern, fill the slots
earsie new -c platform -f login --when "a user signs in" --response "record the sign-in time"
earsie check               # all requirements
earsie check requirements/billing-app --json
earsie check --text "The platform shall respond within 200 ms."
```

`check` exits with 1 if there is any error. `new` writes the requirement only
if it has no errors, and always as `draft`.

```sh
earsie list                          # grouped by component
earsie list --by pattern             # or feature, status, source
earsie list --status draft -c platform --json
earsie approve PLAT-001 PLAT-002     # refused for a requirement with errors
earsie deprecate PLAT-003
earsie move PLAT-002 -c billing-app -f audit-trail   # ID, metadata and notes are kept
earsie add-component "mobile-app:MOB:the mobile app"
```

## Issues from a tracker

`earsie` keeps a snapshot of each issue that requirements are written from.
`fetch` reads issues from Linear; `import` takes issue JSON from anywhere else
(Claude Code through the Linear MCP server, or an export):

```sh
earsie fetch ENG-123 ENG-124         # needs LINEAR_API_KEY, see below
earsie import issues.json            # or pipe JSON on standard input
earsie new -c billing-app -f refunds --source ENG-123 \
  --text "If a refund exceeds 500 EUR, then the billing app shall require manager approval."
earsie trace ENG-123                 # the issue and every requirement derived from it
earsie trace ENG-123.1               # one requirement and its source
```

`fetch` needs a Linear personal API key with the Read permission in the
`LINEAR_API_KEY` environment variable. It sends one read-only query per issue
to `https://api.linear.app/graphql` and never changes anything in Linear.

For `import`, the input is one issue object, a list, or `{"issues": [...]}`. Each issue needs
`identifier` and `title`; `description`, `state`, `labels`, `url` and
`updatedAt` are kept when present.

Snapshots go to `sources_dir` from `earsie.toml`, under `linear/`. A requirement
records a hash of the issue's title and description at the time it was written.
When a later import brings different content, `import`, `check` (rule
`source-changed`, a warning), `list` and `trace` flag the requirement, and
`trace` shows what changed. No requirement is edited. Once you have reviewed
it, record the new content as the baseline:

```sh
earsie trace ENG-123.1 --reviewed
```

## With Claude Code

`earsie init` installs a Claude Code skill at `.claude/skills/earsie/SKILL.md`
in the requirements repo. It teaches Claude Code the loop: fetch an issue,
`earsie import` it, draft EARS sentences, `earsie check` each one, and add them
with `earsie new --source`. Claude Code only writes drafts; approving, and
marking a changed issue as reviewed, stay with you. When you ask it to publish
an issue, it writes the approved requirements back to the issue's description.

After upgrading `earsie`, refresh the skill with `earsie init --update-skill`.

### Publishing approved requirements

```sh
earsie export ENG-123                 # the section, to paste by hand
earsie export ENG-123 --description   # the whole description, section replaced or added
```

The section lists the approved requirements derived from the issue under a
"Requirements (EARS)" heading, placed at the end of the description. `earsie`
does not write to Linear: you paste the text, or Claude Code saves it through
the Linear MCP server. The section is ignored when issue content is compared,
so publishing does not flag the requirements as out of date.

### Connecting Linear

`earsie fetch` only needs steps 1 and 2 below, with a Read key. The rest is for
Claude Code, which reaches Linear through Linear's MCP server. What it can do there is
decided on Linear's side, by the endpoint and by the key's permissions:

| Mode | Endpoint | Key permissions |
|---|---|---|
| Read-only | `https://mcp.linear.app/mcp/readonly` | Read |
| Read and publish | `https://mcp.linear.app/mcp` | Read, Write |

Updating an issue's description needs the Write permission, which also allows
other changes; the skill limits Claude Code to replacing the description with
`earsie export` output, and only when you ask. Restrict the key to the teams
you need in either mode. The steps below use the read-only endpoint; for
publishing, use the other URL and a key with Write.

1. In Linear, open Settings > Account > Security & Access and create a personal
   API key with the permissions for your mode, restricted to the teams you need.
2. Export it in your shell profile:

   ```sh
   export LINEAR_API_KEY=lin_api_...
   ```

3. Add the endpoint to Claude Code. The single quotes matter:
   they store the variable's name, not the key, in Claude Code's configuration.

   ```sh
   claude mcp add --transport http linear https://mcp.linear.app/mcp/readonly \
     --header 'Authorization: Bearer ${LINEAR_API_KEY}'
   ```

4. Start a new Claude Code session in the requirements repo and run `/mcp` to
   confirm the `linear` server is connected.

The key is never written to a file in this repo or in a requirements repo.
`earsie fetch` reads it from the environment to send it to Linear, and nothing
else in `earsie` uses it.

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

`joined-response` (action detection), `passive-voice` and `misplaced-clause`
are word-pattern heuristics and are reported as low confidence.

## Development

```sh
uv sync
uv run pytest
uv run ruff check
```
