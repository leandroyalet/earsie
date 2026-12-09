# earsie

Validate, author and organize software requirements written in
[EARS](https://alistairmavin.com/ears/) (Easy Approach to Requirements Syntax),
with optional [Gherkin](https://cucumber.io/docs/gherkin/reference/) scenarios
as acceptance criteria, linked to tickets in Linear, GitHub or the workspace itself.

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

## Workspaces

Requirements, their configuration and their data live in a **workspace**: a
directory with `earsie.toml`. By default a workspace is yours, kept in your
user's data directory, and nothing is written to the repositories you work in.

```sh
cd ~/code/shop          # any directory: a code repository, or none
earsie init --name acme \
  --component "platform:PLAT:the platform" \
  --component "billing-app:BILL:the billing app"
```

This creates the user workspace `acme` and binds the current directory to it:
earsie commands run there, or in any directory under it, use `acme`. Run
`earsie init` with no options to be asked for the product and components. Each
component declares a folder, an ID prefix and the subject phrases allowed
before `shall`.

```
<data dir>/workspaces/acme/
  earsie.toml
  requirements/
    platform/              # a component, declared in earsie.toml
      login.md             # a feature: its requirements
      login.feature        # optional: Gherkin scenarios for them
    billing-app/
      refunds.md
  ids.json                 # ID counters, so numbers are never reused
  tickets/LOC-1.json       # local tickets, if you use them
  sources/linear/ENG-123.json   # ticket snapshots (see sources_dir)
```

| | Settings (`config.toml`: bindings) | Workspaces (`workspaces/<name>/`) |
|---|---|---|
| Linux | `$XDG_CONFIG_HOME/earsie`, or `~/.config/earsie` | `$XDG_DATA_HOME/earsie`, or `~/.local/share/earsie` |
| macOS | `~/Library/Application Support/earsie` (`$XDG_CONFIG_HOME/earsie` when set) | `~/Library/Application Support/earsie` (`$XDG_DATA_HOME/earsie` when set) |
| Windows | `%APPDATA%\earsie` | `%LOCALAPPDATA%\earsie` |

A workspace keeps its `earsie.toml` with its requirements, so the two are
versioned, backed up and moved together. The settings file holds only which
directories use which workspace. Credentials are never in either: they come
from the environment (see [Linear and GitHub](#linear-and-github)).

```sh
earsie workspace list                 # your workspaces, their bindings, the one used here
earsie workspace bind acme ~/code/api # another repository, same workspace
earsie workspace unbind ~/code/api
earsie --workspace acme status ENG-1  # from anywhere (or EARSIE_WORKSPACE=acme)
```

### Project workspaces (opt-in)

A team that wants to version and share its requirements, configuration and
policies with the code keeps a project workspace in the repository's
`.earsie/`:

```sh
earsie init --scope project --name acme --component "platform:PLAT:the platform"
```

```
.earsie/
  earsie.toml  requirements/  ids.json  tickets/  sources/
  .gitignore                # earsie.lock
```

Commit `.earsie/`. Every clone and CI then see the same requirements,
snapshots and findings.

### Which workspace a command uses

One workspace, never a mix of two; the first of these wins:

1. `--workspace NAME`, then the `EARSIE_WORKSPACE` variable: that user workspace.
2. A project workspace in the current directory or the nearest one above it.
3. The user workspace bound to the current directory or the nearest one above
   it (the deepest binding wins).

Otherwise the command stops with exit code 2 and says how to choose one.
`earsie config` shows the workspace in use and why (`resolved_by`). A
repository with a project workspace cannot be bound: its own workspace always
wins there.

earsie prints the files of a workspace relative to its root (`requirements/
platform/login.md`); a command that takes a file accepts that form from
anywhere, as well as a path from the current directory.

### The older layout, and migrating it

Before 0.5.0, `earsie init` put `earsie.toml` and `requirements/` at the root
of a repository and its data in `.earsie/`. Such a repository still works as it
is, as a project workspace; `earsie doctor` suggests migrating it. Nothing is
migrated without you:

```sh
earsie migrate --to user              # show what would be copied; writes nothing
earsie migrate --to user --yes        # copy it to a user workspace, bind the repository
earsie migrate --to project --yes     # or move it into the repository's .earsie/
```

`--to user` copies; the repository is left exactly as it was, and its files
keep winning there until you remove `earsie.toml`, `requirements/` and
`.earsie/` from it. `--to project` moves `earsie.toml` and `requirements/` into
`.earsie/`. Both keep every requirement, ID counter, local ticket and snapshot
(snapshots kept outside the repository stay where they are), and change only
`format` and `sources_dir` in `earsie.toml`.

### Locking

Commands that change a workspace run one at a time: a second one waits for the
first, so commands run in parallel (as agents do) cannot reuse an ID or lose a
write. Every file is written whole or not at all. A user workspace's lock is
`earsie.lock` in the workspace; a project workspace's is in the repository's
git folder (`.git/earsie.lock`), or in `.earsie/` outside git.

## Requirement entries

```markdown
### PLAT-001
When a user signs in, the platform shall record the sign-in time.

- status: draft

Free-form notes, ignored by the checker.
```

- `status` is `draft`, `approved` or `deprecated`. `earsie approve` writes
  `- status: approved @ 3f9a1c2`: a hash of the sentence it approved. If the
  sentence changes afterwards (spacing aside), `check` reports
  `approval-changed` as an error and `publish` leaves the requirement out
  until it is approved again. A requirement approved by an earlier earsie,
  with no hash, still counts as approved; `check` warns
  (`approval-unrecorded`) and `publish` waits for `earsie approve` to record it.
- Requirements derived from a ticket are named `<TICKET>.<n>` (for example
  `ENG-123.2`) and carry `- source: ENG-123 @ <hash>`.
- Level-3 headings are reserved for requirement IDs. A `README.md` anywhere
  under `requirements/` is not read as requirements, so `readme` is not a
  feature name.

```sh
earsie new                 # guided: pick a pattern, fill the slots
earsie new -c platform -f login --when "a user signs in" --response "record the sign-in time"
earsie check               # everything; exit code 1 on any error
earsie check requirements/billing-app --json
earsie check PLAT-001      # one requirement and the scenarios tagged with it
earsie check ENG-123       # a ticket: its requirements, their scenarios, its policy
earsie check --text "The platform shall respond within 200 ms."
earsie edit PLAT-001 --text "When a user signs in, the platform shall record the time."
earsie list --by pattern   # or component, feature, status, source
earsie approve PLAT-001    # refused for a requirement with errors
earsie deprecate PLAT-003
earsie move PLAT-002 -c billing-app -f audit-trail   # ID, metadata and notes are kept
earsie add-component "mobile-app:MOB:the mobile app"
```

`new` writes a requirement only if it has no errors, and always as `draft`.
`move` also moves the scenarios that test only the moved requirements, with
their tags and approvals. A scenario stays where it is, and `move` says so,
when it also tests a requirement that stays, when its file or the target file
has a Background, a Rule or errors, when its Feature line has tags it
inherits, or when the target already has a scenario of that name.
`edit` replaces a requirement's sentence with the one you give, under the same
rule; the ID, source and notes stay. An edited `approved` requirement goes back
to `draft`, to be approved again, and a `deprecated` one is not edited.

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

Add them with `earsie scenario add`, from the text or from stdin. Each one
must be tagged with a requirement that exists; it goes, tagged `@draft`, into
the `.feature` file beside that requirement's `.md` file, which is created if
needed. Nothing is written if anything has an error, and the scenario is
written as given, only re-indented. `earsie scenario edit` replaces one
scenario by name and keeps the rest of the file; an approved scenario becomes
a draft again. `earsie scenario remove` takes one scenario out, with its own
tags. `Feature`, `Background` and `Rule` lines are written by hand.

```sh
earsie scenario add --input - <<'EOF'
@ENG-123.1
Scenario: A refund over the limit waits for a manager
  Given an order of 800 EUR
  When the customer asks for a full refund
  Then the refund waits for manager approval
EOF
earsie scenario edit requirements/billing-app/refunds.feature \
  "A refund over the limit waits for a manager" --input new-scenario.txt
```

`earsie check` checks their structure (a Feature, steps in Given/When/Then
order, a Then in every scenario, a column in every Examples table for each
outline placeholder, consistent tables, closed doc strings) and that every
requirement tag names a requirement that exists. A requirement tag is a
derived ID (`@ENG-123.1`) or one with a component prefix (`@PLAT-001`); other
tags, such as ticket keys (`@ENG-123`), are left alone. Tags on `Examples`
count for their scenario. `@draft` marks a scenario not yet approved;
`earsie approve requirements/billing-app/refunds.feature [--scenario NAME]`
removes it from scenarios with no errors and records what was approved as
`@approved-<hash>` (its requirement tags, name and steps, and the Backgrounds
published with it, and its Rule), changing nothing else in the file. A scenario changed after its approval is an
`approval-changed` error and counts as nothing until it is approved again;
one with neither `@draft` nor `@approved-...` (written by hand, or approved by
an earlier earsie) counts as approved, with an `approval-unrecorded` warning,
and is published only after `earsie approve` records it. `scenario add` and
`scenario edit` drop any `@approved-...` tag they are given. Only approved
scenarios with no errors count as acceptance criteria. `earsie trace` lists
the scenarios of each requirement.

## Tickets and policies

A ticket is a Linear issue, a GitHub issue, or a local ticket kept in the workspace.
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
earsie ticket show ENG-100     # a stored ticket: description, labels, relations, policy
earsie ticket list             # stored tickets with policy and parent
earsie ticket create local --title "Refunds" --description "..."
earsie ticket create local --title "Manager approval" --parent LOC-1 --label acceptance
earsie ticket edit LOC-2 --description "..."
earsie ticket edit LOC-2 --state closed   # policies can match the state
earsie ticket link LOC-3 --parent LOC-1
```

Ticket keys are read in any case (`eng-100` is `ENG-100`) by every command.
Labels, state and sub-tickets can change a ticket's policy: when a fetch or
import does, it says `policy changed: story -> epic` (`policy_changed` in
JSON), because the next publish follows the new policy.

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

Reading needs no key when the issue comes from somewhere else, such as a
Linear MCP server connected to Claude: `earsie import` stores it as `fetch`
would. It takes one issue, a list, `{"issues": [...]}`, `{"nodes": [...]}` or
`{"issue": {...}}`, with the state and labels as names or objects, and
ignores fields it does not keep (comments, assignee, priority). Each issue
must carry its `description` field (empty or null is fine), so a summary or
a list entry is not stored as the ticket. The stored text is only as exact as
the copy given to it: a later `fetch` with the key reports the ticket as
changed if the copy differed. Writing to the tracker (`publish`, `ticket
create`, `ticket link`) always needs the key.

Commands that change a tracker show what they would send and send nothing
without `--yes`. The preview already refuses what the write would refuse
without asking the tracker: a parent in another tracker, a missing or
undeclared team (`[providers.linear] teams`), a repo with no key.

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

Keys are never written to any file by earsie, in a workspace, in your user
settings or in a repository; they work the same in user and project workspaces.
Ticket keys must not be the same as a component prefix.

## Publishing

```sh
earsie publish ENG-123                        # fetch, check, show the change and its plan
earsie publish ENG-123 --yes --plan 3f9a1c2b7e0d  # write exactly that change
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
(`--allow-incomplete` overrides).

The preview ends with a plan: a digest of the ticket as read and of the
description to write. `--yes` needs that plan, and writes nothing if the
change is no longer the one you reviewed (a requirement approved, edited or
deprecated since, or the ticket edited in the tracker); run the preview again.
Right before writing it reads the ticket once more, and afterwards it fetches
it again and warns if the tracker reformatted the sections.

When none of a ticket's requirements is approved any more (all deprecated,
say) but the ticket still shows the sections, the plan removes them.

Scenarios are published in a fence longer than any run of backticks inside
them, so a doc string in ```` ``` ```` cannot end it early. A file's Background
comes first; scenarios inside a Rule follow a `Rule:` line and that Rule's
Background.

## Configuration reference

`earsie config` prints the workspace in use (its scope, root and how it was
chosen) and what earsie reads from its `earsie.toml`, after checking it
(`--json` for the whole of it). A mistake in the file stops every command with
exit code 2 and a message naming the key.

| Key | Meaning |
|---|---|
| `format` | The file and workspace layout version: `2` (`1`, the older layout, keeps the data in `.earsie/`). A newer number is refused. |
| `sources_dir` | Where ticket snapshots go: relative to the workspace (`init` writes `sources`) or absolute. When the key is missing: `sources` (format 2), `~/.earsie/<name>/sources` (format 1). |
| `[product]` `name`, `subjects` | The product, and subject phrases any requirement may use. |
| `[[components]]` `folder`, `prefix`, `subjects`, `repos` | A folder under `requirements/`, its ID prefix, the subjects its requirements may use before `shall` (besides the product's), and the code repos it lives in (recorded only). |
| `[policies.<name>]` `ears`, `gherkin` | `"required"`, `"optional"` or `"none"`. `default` and `none` are built in. `gherkin = "required"` with `ears = "none"` is refused: there would be nothing to cover. |
| `[[policy_rules]]` `match`, `policy` | The first rule whose `match` fits a ticket picks its policy. |
| `default_policy` | The policy when no rule matches (`default`). |
| `[tickets."<KEY>"]` `policy` | One ticket's policy, set by hand. |
| `[rules]` | `<rule> = "off"`, `"warning"` or `"error"`, for the rules below that are not EARS syntax or file format. An unknown name is refused, with the closest one suggested. |
| `[vague_terms]` `extra`, `ignore` | Words added to, or removed from, the `vague-term` list. |
| `[quality]` `pass_score`, `disable` | For `assess` and `compare`: the score a requirement and a dimension need to pass (0-100, default 70), and quality rules to skip. A shared rule set `"off"` under `[rules]` (`vague-term`, `pronoun`...) is skipped too; the skipped rules are listed in every result. |
| `[quality.weights]` | `ambiguity`, `verifiability`, `completeness`, `atomicity`, `understandability`, `consistency`: whole numbers, 0 or more, at least one above 0, need not add up to 100. Unset ones keep their default (25, 20, 20, 15, 10, 10); 0 leaves a dimension out of the score. |
| `[providers.linear]` `teams` | Linear team keys; with one, `ticket create` needs no `--team`. |
| `[providers.github]` `repos` | `{ repo = "owner/name", key = "BGH" }` for each repo whose issues are used. |
| `[providers.local]` `key` | The key of local tickets (`LOC`). |

## With Claude Code

`earsie install` puts a skill in `~/.claude/skills/earsie/`, for every
project; `earsie install --project .`, or `earsie init --scope project
--skill`, puts it in one project's `.claude/skills/earsie/` instead. Each leaves the rest of `.claude/`
alone, replaces only a skill file earsie wrote, and keeps one you edited unless
you pass `--force`. `earsie doctor` says which copy Claude Code uses.

The skill teaches Claude Code when to use earsie and how: read the settings
(`earsie config`), fetch the ticket and read it (`earsie ticket show`), see
what its policy asks for (`earsie status`), draft requirements with
`earsie new` and scenarios with `earsie scenario add`, check them, and report
what is still open. The checks are earsie's: the skill never has Claude Code
judge EARS or Gherkin by itself or write requirement files by hand. Approving, marking changed
tickets as reviewed, and every change to a tracker stay with you: Claude Code
shows you what `publish` or `ticket create` would send, and adds `--yes` only
when you agree.

A session, abridged. You ask: "Write the requirements for ENG-123 and publish
them once I approve."

```console
$ earsie config --json            # components, subjects, policies
$ earsie fetch ENG-123 --json
{"success": true, "tickets": [{"id": "ENG-123", "outcome": "new", "source_changed": [], ...}]}
$ earsie ticket show ENG-123 --json
{"success": true, "ticket": {"description": "Refunds over 500 EUR need a manager...", ...},
 "policy": {"name": "story", "ears": "required", "gherkin": "required", ...}, "requirements": []}
$ earsie check --text "If a refund exceeds 500 EUR, then the billing app shall require manager approval." --json
{"success": true, "valid": true, "requirements": [{"pattern": "unwanted-behaviour", "findings": []}], ...}
$ earsie new -c billing-app -f refunds --source ENG-123 --text "If a refund ..." --json
{"success": true, "written": true, "id": "ENG-123.1", "status": "draft", ...}
```

Claude Code then adds the scenario with `earsie scenario add`, tagged
`@ENG-123.1` (earsie adds `@draft`), and stops:
the drafts are yours to read. You run `earsie approve ENG-123.1` and
`earsie approve requirements/billing-app/refunds.feature`, and ask it to
publish:

```console
$ earsie check ENG-123 --json     # requirements, scenarios and policy: valid
$ earsie publish ENG-123 --json   # the diff and "plan"; Claude Code shows them to you
$ earsie publish ENG-123 --yes --plan 3f9a1c2b7e0d --json
{"success": true, "written": true, "warnings": [], ...}
```

## JSON output and exit codes

Every command except `init` and `install` takes `--json`. With it, stdout
holds exactly one JSON object and nothing else; messages for people go to
stderr.

- `success` is `true` exactly when the exit code is 0.
- A command that stops before it has a result says why under `error`:

  ```json
  {"success": false, "error": {"code": "not_found", "message": "no stored ticket ENG-9; fetch it first"}}
  ```

- Checks report `valid` and `findings`; each finding has `rule`, `severity`
  (`error` or `warning`), `message` and `confidence` (`high` or `low`).
  Findings are part of the result, never an `error`: a check with errors has
  `"success": false`, `"valid": false` and exit code 1.
- Field names are stable; new fields may be added.
- `assess` prints `evaluator_version`, `ruleset_version`, `scoring` (`weights`,
  `pass_score`, `disabled_rules`), `summary` (`assessed`, `pass`, `fail`,
  `not_assessed`, `critical`) and `requirements`: each with `id`, `file`,
  `line`, `text`, `status` (`pass`, `fail`, `not_assessed`), `score` (one
  decimal, or null), `reason`, `dimensions` (always the six, in order: `name`,
  `weight`, `status`, `score`, `reason`, `penalty`), `issues` (`rule`,
  `dimension`, `severity`, `kind`, `evidence`, `message`, `review`, `penalty`,
  `suppressed_by`), `critical`, and `ears` (`compliant`, `pattern`,
  `findings`). Exit 1 when a requirement fails.
- `compare` prints the versions and `scoring`, `relationship` (`type`
  one-to-one or one-to-many; `original` `kind`, `id`, `hash`; `transformed`
  `id` (`#n` for the n-th `--to-text`), `link` (`source`, `explicit`, `text`),
  `status` (the requirement's status, null for text), `source_state`),
  `warnings` (a list of strings: a deprecated requirement named or left out),
  `before` (an assessment), `after` (`aggregation`
  `pooled-issues`, `score`, `dimensions`, `critical`, `members` `mean`, `min`,
  `lowest`, and each member's assessment under `requirements`),
  `compared_dimensions`, `excluded_dimensions`, `score` (`before`, `after`,
  `delta`), `dimensions` (`name`, `before`, `after`, `delta`), `issues`
  (`resolved`, `remaining`, `introduced`, each with `rule`, `dimension`,
  `severity`, `kind`, `evidence`, `message`, `members`), `ears` (`before`
  `compliant`: true, false or null; `after` `compliant`: true when every
  rewritten requirement is, `compliant_count`, `total`), `structural`
  (`information_loss`, `additions`: `rule`, `evidence`, `message`,
  `confidence`), `semantic_equivalence` and `verdict` (`improved`,
  `unchanged`, `regressed`, or `not_assessed` when no dimension can be
  compared and no critical issue is introduced). Exit 1 when the verdict is
  `regressed`.

| Exit | `error.code` | Meaning |
|---|---|---|
| 0 | | Done. |
| 1 | `refused`, `conflict`, or none (findings) | Errors found, a requirement that fails `assess`, a `compare` that regressed, or the command refused: nothing approved to export, a blocked publish, a ticket changed while publishing, a publish plan that no longer matches, another command holding the workspace too long. |
| 2 | `usage`, `not_found`, `config`, `data` | A wrong request, something that does not exist, a mistake in `earsie.toml`, or a stored file that cannot be read. |
| 3 | `auth`, `tracker` | A credential is missing or refused (`auth`); Linear or GitHub refused or could not be reached (`tracker`). |
| 4 | `internal` | A bug in earsie. With `--json` it is still one JSON object; please report the message. |

`earsie --version` prints the version.

### In CI

`earsie check` exits 1 on any error and 0 otherwise, so it can be a required
check on a repository with a project workspace: CI sees the same requirements
and snapshots you do, and needs no tracker credentials.

```yaml
# .github/workflows/requirements.yml
on: [pull_request]
jobs:
  check:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: astral-sh/setup-uv@v6
      - run: uv tool install git+<earsie repo URL>
      - run: earsie check
```

## Command reference

| Command | What it does | Writes |
|---|---|---|
| `init [DIR] [--scope user\|project]` | Create a workspace; a user one is bound to DIR; `--skill`, `--update-skill` (project) | user dirs, or `.earsie/` |
| `workspace list\|bind\|unbind` | Your user workspaces and the directories that use them | user settings |
| `migrate --to user\|project [--yes]` | Move a workspace in the older layout | user dirs, or the repo |
| `install` | Install or update the Claude Code skill | `~/.claude` or a project |
| `doctor [--online]` | Check the installation, the workspace and the credentials | |
| `config` | Show the workspace in use, why, and its settings | |
| `check [PATH... \| ID...] [--text]` | Check requirements, scenarios and policies | |
| `assess [ID...] [--text]` | Score requirement quality; EARS compliance apart | |
| `compare [TICKET] [--original] [--to ID] [--to-text]` | Compare an original with its rewrite | |
| `new` | Add a requirement as a draft | workspace |
| `edit ID --text` | Replace a requirement's sentence | workspace |
| `scenario add --text \| --input` | Add scenarios as drafts beside their requirements | workspace |
| `scenario edit FILE NAME` | Replace one scenario | workspace |
| `scenario remove FILE NAME` | Remove one scenario | workspace |
| `list [--by]` | List requirements, grouped | |
| `trace ID [--reviewed]` | A requirement's ticket, scenarios and drift | workspace, with `--reviewed` |
| `approve ID... \| FILE.feature` | Approve requirements or scenarios | workspace |
| `deprecate ID...` | Mark requirements deprecated | workspace |
| `move ID... -c -f` | Move requirements to another feature file | workspace |
| `add-component` | Declare a component in `earsie.toml` | workspace |
| `fetch TICKET... [--children]` | Read tickets from Linear or GitHub and store them | snapshots |
| `import [FILE]` | Store issue JSON from elsewhere | snapshots |
| `status TICKET [--tree]` | A ticket's policy and what it still needs | |
| `ticket show TICKET` | A stored ticket, description included | |
| `ticket list` | Stored tickets with their policy | |
| `ticket create PROVIDER` | Create a ticket | tracker, with `--yes` |
| `ticket link TICKET --parent` | Make a ticket a sub-ticket | tracker, with `--yes` |
| `ticket edit TICKET` | Edit a local ticket: title, description, labels, `--state` | workspace |
| `projects PROVIDER` | Teams and projects, or repositories, the credentials see | |
| `export TICKET` | The sections `publish` would write | |
| `publish TICKET` | Write them into the ticket's description | tracker, with `--yes --plan` |

## What is checked

EARS syntax (always errors):

```
Where <feature>, while <state>, when <trigger>, if <condition>, then
the <subject> shall <response>.
```

Every clause is optional. Clauses must be separated by commas and appear in
that order, `If` needs `then`, and the modal verb must be `shall`. There is
exactly one subject (the system name): a phrase declared in `earsie.toml` for
the requirement's component, or for the product. "The platform or the API
shall" is an error, and so is another component's subject. `During` is
accepted in place of `While`, as in the EARS paper.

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
| `snapshot-missing` | the requirement's ticket has no stored snapshot here, so a change cannot be detected |
| `approval-unrecorded` | approved, but the approved text is not recorded (see above) |
| `duplicate-requirement` | the same sentence as a live requirement with a lower ID |
| `policy-ears-missing`, `policy-gherkin-missing` | a ticket's policy is not met |
| `gherkin-multiple-cycles`, `gherkin-untraced`, `gherkin-deprecated-requirement` | a scenario with a second When/Then, no requirement tag, or a deprecated requirement |

`joined-response` (action detection), `passive-voice` and `misplaced-clause`
are word-pattern heuristics and are reported as low confidence.

### Where EARS reaches its limits

EARS is not suited to every requirement. A sentence with more than three
conditions gets unwieldy; some requirements are better as a formula, a
decision table or a state-transition diagram; and non-functional
requirements that are not conditional behaviour, such as architectural
constraints, fit it poorly (see
[EARS on Wikipedia](https://en.wikipedia.org/wiki/Easy_Approach_to_Requirements_Syntax#Limitations)).
These rules point such requirements out. They are warnings, all but
`multiple-sentences` low confidence, and can be turned off like the others:

| Rule | Flags | Suggests |
|---|---|---|
| `multiple-sentences` | more than one sentence in a requirement | one sentence each |
| `multiple-triggers` | a `When` clause joining triggers with "or" | one requirement per trigger |
| `too-many-conditions` | more than three conditions across the clauses | splitting it, or a decision table in the notes |
| `formula` | "=", "×", "calculated as", "the sum of" | the formula in the notes, referred to by the requirement |
| `constraint` | an unconditional "be written in", "run on", "comply with" | recording it as a constraint, unless it can be checked |
| `decision-table` | three or more requirements in a file with the same subject and trigger, differing by conditions | a decision table in the notes |
| `state-machine` | three or more requirements in a file that move the system to another state or mode | a state-transition diagram or table in the notes |

`misplaced-clause` also flags "unless" after `shall`: EARS has no Unless
clause, so state the condition with If ... then or While. The notes under a
requirement are free text, so a table or diagram goes there; the requirement
keeps the testable sentence.

## Measuring requirement quality

`earsie assess` scores how good a requirement is, whatever its notation, and
`earsie compare` measures what a rewrite (into EARS, usually) changed. Both
are deterministic: the same text, settings and earsie version give the same
bytes, with no LLM, network or clock involved. Every point lost is traced to a
rule, the text it matched and an explanation; earsie never rewrites a
requirement, it only points at what a person should review.

**The score is a heuristic.** Its rules, penalties, weights and thresholds are
initial hypotheses that need empirical calibration; it is not a proven measure
of semantic quality. A score of 100 means that no rule found anything, not that
the requirement is right.

### Dimensions and rules

Six dimensions, each scored 0-100. Every rule belongs to exactly one of them.
An **issue** is a defect the rule detects; a **potential** issue is a
heuristic warning that may be a false positive, and costs less.

| Dimension | Rule | Kind, severity | Detects |
|---|---|---|---|
| Ambiguity | `vague-term` | issue, medium | "fast", "user-friendly", "etc." (the `check` list, with `[vague_terms]`); not when a definition with a measurement follows: a number after "within", "under", "below" ... or with a unit ("fast, meaning within 2 seconds", "fast (2 s on 4G)"); "user-friendly (see REQ-12)" is still vague |
| | `escape-clause` | issue, high | "if possible", "where feasible" |
| | `and-or` | issue, medium | "and/or" |
| | `pronoun` | potential, low | "it", "they" after the modal verb |
| | `mixed-and-or` | potential, low | "and" and "or" in one clause with no comma |
| Verifiability | `unmeasurable` | issue, high | "quickly", "large" with no number within 6 words after or 3 before ("as long as" and the condition "as soon as" excepted; "as soon as possible" counts) |
| | `unverifiable-outcome` | issue, medium | "maximise", "optimise", "improve", "try to" after the modal, no number in the sentence |
| | `missing-threshold` | potential, medium | "response time", "latency", "availability", "scalable" in the main clause (not a condition), with no number in the sentence |
| | `absolute` | potential, low | "always", "never", "at all times" in the main clause |
| Completeness | `missing-response` | issue, critical | certainly no behaviour: only condition clauses ("When the user submits the order."), a noun phrase or single word ("Login.", "The export button.", "42"), or a modal verb with nothing after it |
| | `unrecognised-behaviour` | potential, medium | no obligation marker or known verb, but the text reads like a clause ("x y z", text in another language, a verb outside the lists): the behaviour may not be stated |
| | `placeholder` | issue, critical | "TBD", "TBC", "TODO", "???", "to be defined" |
| | `missing-actor` | issue, high | "Shall log errors", "Send a receipt", "Archive the order", "Log in with SSO": no one acts |
| | `passive-voice` | potential, medium | a passive after the modal with no "by" |
| | `undefined-reference` | potential, medium | "as described above", "see below", "the latter" (not "the former owner") |
| Atomicity | `multiple-sentences` | issue, high | more than one sentence ("e.g.", "Mr.", "Dr.", "U.S. users" and a "???" placeholder do not end one) |
| | `multiple-obligations` | issue, high | more than one of shall, must, should outside the conditions (not one inside a quotation or in what the first reports: "a message stating that the password must ...") |
| | `joined-response` | potential, medium | several actions joined after the modal ("save the order and send a receipt") |
| Understandability | `long-sentence` | issue, medium; potential, low | a sentence over 40 words; over 30 |
| | `too-many-conditions` | issue, medium | more than three conditions |
| | `nested-conditions` | potential, medium | a condition inside a relative clause of another ("when a note that was saved while offline is opened"); a chain such as "if X while Y" is two conditions, not nested |
| | `wordy-phrase` | potential, low | "in order to", "due to the fact that" |
| Consistency | `conflicting-response` | issue, critical | a related requirement with the same actor and conditions that says the opposite ("shall" / "shall not") |
| | `conflicting-value` | potential, high | a related requirement identical but for its numbers |
| | `inconsistent-term` | potential, low | a term spelt differently in related requirements ("e-mail", "email"); the spaced form after "to" or a modal verb is a verb ("sign-in" page, "to sign in") and is not counted |

Quoted text (a message, a label: '...', "...", “...”) is content, not the
requirement's own wording: a match wholly inside a quotation counts for none of
the wording rules (vague, escape, and/or, pronoun, quantity, threshold,
absolute, passive, reference, joined, nested, wordy), and a full stop inside one
ends no sentence. A placeholder still counts inside quotes (the message "TBD" is
a message still to be written), so a quoted value such as 'To be confirmed' is
flagged too. A requirement written entirely in quotes is assessed as usual, and
a `"` right after a digit is an inch mark (5"), not a quotation.

The rules are notation-neutral: they read the requirement cut into its
conditions (When, While, If, Where, Unless, Once, As soon as ... leading or
trailing, with or without a comma; a chain such as "if X while Y" is two
conditions), its main clause and its predicate. The predicate is what follows
the first **obligation marker**: shall, must, should, will, would, may, can,
is/are required to, need(s) to, has/have to, and a user story's want(s) to
("I want to export my orders"). With none, a **stated action** starts it: is,
are, was, were, has, have, does, do, a known verb in its third-person form
("The platform stores the order") or after a plural subject ("Users export"),
any word after a plural subject with more words after it ("Managers approve
refunds", "The users approve refunds"), or a word between a subject and an
object ("Each order gets a number"); or a sentence that starts with a bare
verb: a known verb ("Send a receipt"), a two-word verb ("Log in", "Back up"),
or any other word followed by "the", "a", "each" ... ("Archive the order"),
unless it is a plural, an -ing, -ed or -ly form (but "Supply", "Embed",
"Bring", "Focus" ... are verbs), a preposition, or a linking word or adverb
("Then the node reboots", "Between the two nodes", "Always the latest
version"). When none is found, the certainty decides: a text
with no candidate main clause (only conditions, a noun phrase, a single word)
certainly states no behaviour and fails with a critical `missing-response`;
a text that still reads like a clause (three words or more, a word after a
noun-like one and more words after it) gets the potential
`unrecognised-behaviour` instead, listed with its evidence. That is where "x y
z" and a requirement in another language land (the markers are English): a
warning, never a silent 100.
So "The app should be user-friendly when a user signs in." and "When a user
signs in, the app shall be user-friendly." score the same, and so do "It
stores the file." and "It shall store the file.". The weak modals `should` and
`may`, and a missing condition, are deliberately not penalised: that would
reward EARS syntax.

### Scoring

- An issue costs its dimension 60 (critical), 30 (high), 16 (medium) or 6
  (low) points; a potential issue 14 (high), 8 (medium) or 4 (low).
- The same rule found again in one requirement costs half its penalty the
  second and third time, and nothing after: at most twice the penalty.
- No double penalty: when two matches overlap ("be properly saved" is a
  passive; "properly" is also vague), the more severe is counted and the other
  is kept with `suppressed_by` and a penalty of 0. Some rules subsume others in
  the same place (overlapping text, or the same clause or action):
  `multiple-sentences` over `multiple-obligations`, `and-or` over
  `mixed-and-or` and `joined-response`, `vague-term`, `unmeasurable`,
  `unverifiable-outcome` and `placeholder` over `missing-threshold` (one
  missing threshold, "The response time shall be fast."), `placeholder` over
  `missing-response` and `unrecognised-behaviour`, `too-many-conditions` over `nested-conditions`,
  `missing-actor` over `passive-voice`. In "show a small icon and keep the
  latency acceptable" the two actions are two places, and both count.
- Dimension score = max(0, 100 - its penalties).
- Overall score = the weighted mean of the assessed dimensions, rounded half up
  to one decimal: Σ(weight × score) / Σ(weight). Default weights: ambiguity 25,
  verifiability 20, completeness 20, atomicity 15, understandability 10,
  consistency 10. A dimension that is not assessed leaves the denominator; a
  weight of 0 keeps a dimension in the report but out of the score.
- A dimension passes when its score is at least `pass_score` (70) and it has
  no critical issue. A requirement **fails** when it has any critical issue
  (whatever the weights, even when no weighted dimension is assessed; critical
  issues are also listed apart, under `critical`), its score is below
  `pass_score`, or a weighted dimension fails. It is **not assessed** when it
  has no words (and no placeholder such as "???"), or when no dimension with a
  weight above 0 is assessed and there is no critical issue.

Consistency is only assessed against related requirements: those derived from
the same ticket, or, for component requirements, those in the same feature
file (in `compare`, the rewritten set). A requirement on its own, and text
given with `--text`, is `not_assessed` for Consistency, with the reason, and
the dimension leaves the denominator: missing context is never counted as a
pass. When nothing is found it reads "no conflict detected among N
requirements".

Each result names `evaluator_version` (earsie's version) and
`ruleset_version`, which changes whenever a rule, penalty, word list or default
weight does, so scores from different rulesets are not compared by mistake.

### EARS compliance is reported apart

EARS compliance (the `ears-*` syntax rules and the rules about where EARS is
weak: `misplaced-clause`, `negative-ubiquitous`, `multiple-triggers`,
`formula`, `constraint`) is shown under `ears` and never enters the score. The
quality engine does not use the EARS parser or the declared subjects, so a
requirement cannot score higher just because it follows EARS: "The platform
must respond quickly." and "The platform shall respond quickly." get the same
score, and an undeclared subject makes a requirement non-compliant without
changing its quality. EARS is a means to good requirements; the score measures
the requirements.

### Assessing

```console
$ earsie assess                      # every requirement that is not deprecated
$ earsie assess PLAT-001 ENG-123     # a requirement, and those derived from a ticket
$ earsie assess --text "The app must be fast." --json
```

Each requirement shows its status and score, the six dimension scores (`n/a`
with the reason when not assessed), each issue with its severity, rule, the
text it matched and why, `(potential)` for heuristic warnings, and its EARS
compliance. Exit code 1 means a requirement failed; it is a result, not an
error.

### Comparing before and after

```console
$ earsie compare ENG-123             # the ticket's description against its requirements
$ earsie compare ENG-123 --to ENG-123.1 --to-text "When ..., the app shall ..."
$ earsie compare --original "Refunds must be quick." --to-text "If a refund ..., then ..."
```

With a ticket, the original is its stored description without the sections
earsie publishes (its title when it has none), and the rewrite is the live
requirements derived from it (`- source: ENG-123 @ <hash>` is the link); a
deprecated one is left out, with a warning. `--to` and `--to-text` name the
rewrite instead; they are required with `--original`. A deprecated requirement
named with `--to` is compared, with a warning (under `warnings` in JSON, on
stderr otherwise), and each member's `status` is shown. A Markdown description
is read with each list item and heading as a sentence of its own; a line that
introduces a list ("Checkout:") stays with its first item.

One rewritten requirement is a one-to-one comparison; several are one-to-many.
Each keeps its own assessment (`after.requirements`). The set is scored as one
body by **pooling** its members' issues. Only a true copy collapses: the same
rule on the same matched text in the same sentence (compared without case or
extra spaces), as when one sentence is repeated in several requirements; it
counts once. A conflict between two members, or a term spelt two ways, is also
one issue. Every other issue counts, each rule's repeats at half its penalty
as within one requirement: "show the price quickly", "show the tax quickly"
and "show the total quickly" are three defects. So splitting a requirement
neither dilutes a defect (as a mean would) nor is punished for itself (as a
minimum would); the members' mean and minimum are shown too. Before and after
are compared over the dimensions assessed on both sides
(`compared_dimensions`); the others are listed with why
(`excluded_dimensions`): Consistency, for instance, is never assessed for a
single original.

The report lists **resolved**, **remaining** and **introduced** issues (an
issue is the same before and after when its rule and matched text are; for
sentence-level rules, its rule), the EARS compliance on both sides, and
**structural** warnings: numbers, names (quoted text, ALL-CAPS, CamelCase,
words with a digit, `/` or `_`, capitalised words inside a sentence), negations
and conditions the original has and the rewrite lost, original sentences few of
whose words reappear, and numbers and names only the rewrite has (possibly
invented). The verdict is `improved`, `unchanged` or `regressed`: regressed
when the score drops or a critical issue is introduced (even when no dimension
can be compared), which exits with 1. Deleting the behaviour ("When the user
submits the order.") introduces a critical `missing-response`.
Information-loss warnings never change the exit code.

**Whether the rewrite means the same is not assessed**: the report always says
`"semantic_equivalence": {"status": "not_assessed", ...}`. Detectable
structural differences are reported; equivalence needs a person.

### Reading the results

- Read the issues, not the number: the score summarises them, with uncalibrated
  weights.
- A `potential` issue may be a false positive; review it rather than rewriting
  to make it go away.
- `review` says what a person should decide; it is never a suggested rewrite.
- Do not edit a requirement only to raise its score.

### Limits and known false positives

- The thresholds are a starting point: one high-severity issue leaves its
  dimension at exactly 70, which still passes with the default `pass_score`;
  raise `pass_score` for a stricter gate.
- The word lists are short and shared with `check`: "secure" or "accurate"
  are not flagged unless added under `[vague_terms]`.
- English only, and word patterns: `pronoun` on an unambiguous "it";
  `passive-voice` takes any "by" as an actor; `unmeasurable` on "short" or
  "high" used without a quantity in mind; `absolute` on a legitimate "never";
  `joined-response` on words that are both verbs and nouns; `missing-threshold`
  when the threshold is stated in another requirement or the word is not about
  a quantity ("the availability of a function").
- Segmentation is approximate: an actor is only looked for before an
  obligation marker or stated action, or in a sentence that starts with a bare
  verb; with no comma after a leading condition, the subject is taken to start
  at the last "the", "a", "it" ... before the modal verb. A condition clause
  with its own commas, a "where" that is not a condition, or "if" meaning
  "whether" can be cut in the wrong place. Stated actions are recognised from
  word shapes and a short verb list: a verb they miss gives the potential
  `unrecognised-behaviour`, and a noun phrase that reads like a clause ("Daily
  backups of all data.") gets it too rather than the critical issue.
- An inline enumeration ("the following: 1. login 2. logout") reads as several
  sentences.
- Consistency only compares related requirements, and only finds a negation or
  a number that differs between otherwise identical statements, and variant
  spellings of hyphenated terms. Contradictions worded differently are not
  found.
- Information loss is lexical: paraphrases ("five hundred", "exceeds" for
  "over"), number words and unit changes ("5 seconds" to "5 minutes") are
  missed or falsely flagged; a ticket title is not compared.
- A multi-sentence ticket description scores low on Atomicity by design; and
  sentence-level rules match by rule before and after, so "one long sentence
  before, another after" reads as remaining.
- `compare` reads the latest stored ticket; a requirement written from an older
  version is shown with its `source_state`.
- `check` and `assess` share some rule names but differ in scope: `check` runs
  its quality rules only on sentences with "shall", and `assess` on any text;
  `assess` ignores quoted text and defined vague terms, and `check` does not.

### Measured precision and recall

Each rule is measured against a labelled corpus, `tests/corpus/quality.toml`:
requirement texts, each labelled with the rules that truly apply to it. The
measured figures, rule by rule with every false positive and false negative, are
in [`tests/corpus/REPORT.md`](tests/corpus/REPORT.md). A test fails when the report is not
what the rules give today, so a change to a rule shows its measured effect in
the same commit.

The labels were made blind to the engine: most texts were written for the corpus
from the rule definitions alone, the rest are earsie's own requirements, and two
models labelled every text independently against the same definitions, without
seeing earsie's code, documentation or output, or each other's labels. Where
they disagreed, the decision and its reason are recorded with the text, and all
labels were settled before the engine was first run on them.

The figures describe the rules on this corpus, not their rates in the field:
most texts were written to exercise the rules, so defects are far more common
there than in real requirements, and the labellers are models, not a panel of
requirements engineers. Use them to compare rules and to see what a change does,
not as a guarantee. To see the current figures:

```console
$ uv run python -m tests.quality_corpus            # print the report
$ uv run python -m tests.quality_corpus --write    # rewrite REPORT.md after a change
```

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `No earsie workspace for ...` | Nothing is bound to this directory. `earsie workspace bind NAME`, `--workspace NAME`, or `earsie init`. |
| `doctor` warns `old layout` | `earsie.toml` is at the repository's root (before 0.5.0). It still works; see [migrating](#the-older-layout-and-migrating-it). |
| `no stored ticket ENG-9; fetch it first` | Run `earsie fetch ENG-9`. Local tickets need no fetch. |
| Exit 3, `LINEAR_API_KEY is not set` | Export the key in the shell that runs earsie (or Claude Code). |
| Exit 3 on GitHub | Set `GITHUB_TOKEN` or `GH_TOKEN`, or run `gh auth login`; `earsie doctor --online` checks it. |
| `repo 'x/y' has no key in earsie.toml` | Add it under `[providers.github] repos` with a short key. |
| `approval-changed` | The text changed after it was approved. Read the change; if it is right, `earsie approve` it again, otherwise restore the approved text. |
| `approval-unrecorded`, or `publish` says "approved by an earlier earsie" | Run `earsie approve <ID>` or `earsie approve <file.feature>` once, after reading it, to record the approval. |
| `snapshot-missing` | Run `earsie fetch <ticket>`; in a project workspace, commit `.earsie/sources` so every clone has them. |
| `SOURCE CHANGED, review needed` | The ticket changed after the requirement was written. Read `earsie trace <ID>`, edit if needed, then `earsie trace <ID> --reviewed`. |
| `publish` says `blocked:` | Each line names the reason: drafts to approve, a changed ticket to review, or an unmet policy. |
| `--yes needs --plan` | Run `earsie publish <ticket>` first and pass the plan it prints. |
| `the change to ... is not the one reviewed` | Something changed since the preview. Run the preview again, read the new diff, and use its plan. |
| `another earsie command has been changing ...` | Commands that change a workspace run one at a time; one ran for over two minutes. Wait for it, or check for a stuck process. |
| Claude Code ignores the skill, or uses an old one | `earsie doctor` shows which copy it uses; `earsie install` updates yours. |
| `Left ... as it is` from `install` | You edited the skill file; `--force` replaces it. |

## Development

```sh
uv sync
uv run pytest
uv run ruff check
```

The code is in four layers: `core/` (EARS, quality rules, Gherkin, policies,
managed sections; no I/O), `storage/` (files), `providers/` (Linear, GitHub,
local tickets; the only network code, on the standard library) and
`services/` (the use cases the CLI calls). This repository keeps its own
requirements in a project workspace (the older layout): `earsie status LOC-1
--tree` shows the roadmap.
