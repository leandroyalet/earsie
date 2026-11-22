# earsie

Validate, author and organize software requirements written in
[EARS](https://alistairmavin.com/ears/) (Easy Approach to Requirements Syntax).

`earsie` is deterministic: no LLM and no network access. It is meant to be run
by you, or by Claude Code in a draft → check → fix loop.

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

## What is checked

EARS syntax (always errors):

```
Where <feature>, while <state>, when <trigger>, if <condition>, then
the <subject> shall <response>.
```

Every clause is optional. Clauses must be separated by commas and appear in
that order, `If` needs `then`, the modal verb must be `shall`, and the subject
must be a phrase declared in `earsie.toml`.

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

`joined-response` (action detection) and `passive-voice` are word-pattern
heuristics and are reported as low confidence.

## Development

```sh
uv sync
uv run pytest
uv run ruff check
```
