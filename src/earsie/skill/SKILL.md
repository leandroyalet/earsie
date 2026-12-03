---
name: earsie
description: Write, rewrite, check and organize EARS requirements in this requirements repo with the `earsie` CLI. Use when asked to turn a Linear issue or free text into requirements, to check or fix existing requirements, or to see which requirements are affected by a changed issue.
---

# Writing requirements with earsie

This repo holds software requirements written in EARS, one Markdown file per
feature under `requirements/<component>/`. The `earsie` CLI validates them. It
is deterministic: you draft sentences, `earsie` decides whether they pass.

## Hard rules

- **One kind of write to Linear, and only on request.** When the user asks to
  publish or update an issue, you may replace that issue's description with the
  exact output of `earsie export <ISSUE> --description` (see "Publishing to
  Linear"). Nothing else: never create, delete, comment on, re-title, re-assign
  or change the state of anything in Linear, and never publish on your own
  initiative.
- **You write drafts only.** Never run `earsie approve` or
  `earsie trace --reviewed`, and never edit a `- status:` line or the hash on a
  `- source:` line by hand. Approving and marking a changed issue as reviewed
  are the user's decisions. Run `earsie deprecate` only when the user asks for
  that specific requirement.
- **Do not invent content.** If an issue gives no number, threshold, actor or
  error behaviour, do not make one up to satisfy a rule. Write what the issue
  supports and list the gap as an open question for the user.
- **IDs are permanent.** Never renumber, reuse or hand-write an ID; `earsie new`
  assigns them.

## Before writing

1. Read `earsie.toml`: the components, and the subject phrases each one allows
   before `shall`. Only those phrases are valid subjects.
2. Run `earsie list --by feature` to see existing features and requirements, so
   new ones go in the right file and do not repeat what is there.

## From a Linear issue

1. Store a snapshot of the issue:

   ```sh
   earsie fetch ENG-123
   ```

   It reads the issue from Linear with the user's `LINEAR_API_KEY`. If it
   succeeds, go to step 3 and read the issue with `earsie trace ENG-123`.
2. Only if `fetch` fails because the key is not set: fetch the issue through
   the Linear MCP server, save it as JSON and import it. Copy `title` and
   `description` exactly as returned, character for character: the stored hash
   is computed from them.

   ```sh
   earsie import /path/to/issue.json
   ```

   Accepted shape: one object, a list, or `{"issues": [...]}`, with
   `identifier` (for example `ENG-123`) and `title` required, and
   `description`, `state`, `labels`, `url`, `updatedAt` kept when present. If
   the MCP tool returns text instead of JSON, build the object from its fields.
   Write the file outside the repo (a temporary directory), not into it.
3. Read the issue and list each distinct, testable behaviour it asks for. One
   behaviour becomes one requirement. Skip implementation notes, estimates and
   discussion.
4. For each behaviour, pick the component and feature, draft the sentence, and
   check it before writing anything:

   ```sh
   earsie check --text "<sentence>" --json
   ```

   Fix every error. Resolve each warning by rewording, or keep the sentence and
   tell the user why (findings with `"confidence": "low"` are heuristics and can
   be wrong).
5. Add it. The ID (`ENG-123.1`, `ENG-123.2`, ...) and the source hash are
   assigned for you:

   ```sh
   earsie new -c <component> -f <feature> --source ENG-123 --text "<sentence>"
   ```
6. Report: the requirements added (ID and sentence), warnings you left in place
   and why, and open questions the issue did not answer.

For free text with no issue, do the same without `--source`; the ID then comes
from the component prefix (`PLAT-004`).

## EARS

```
Where <feature>, while <state>, when <trigger>, if <condition>, then
the <subject> shall <response>.
```

| Pattern | Shape | Use for |
|---|---|---|
| Ubiquitous | The `<subject>` shall `<response>`. | Always true |
| Event-driven | When `<trigger>`, the `<subject>` shall `<response>`. | A response to an event |
| State-driven | While `<state>`, the `<subject>` shall `<response>`. | Behaviour during a state |
| Optional feature | Where `<feature>`, the `<subject>` shall `<response>`. | Only when a feature is present |
| Unwanted behaviour | If `<condition>`, then the `<subject>` shall `<response>`. | Errors, failures, misuse |
| Complex | Several clauses, in the order above | Combined conditions |

- The modal verb is always `shall`.
- Clauses are separated by commas and appear in the order Where, While, When,
  If. `If` always takes `then`. Join several conditions of the same kind with
  "and" inside one clause. `During` may replace `While` where it reads better.
- Conditions go before the subject, never after `shall`: write "When the order
  ships, the platform shall send the invoice", not "the platform shall send the
  invoice when the order ships".
- For each triggered behaviour, consider whether the issue also describes what
  happens when it fails; that is a separate `If ... then` requirement.

## Quality rules

`earsie check` warns about: vague words ("fast", "user-friendly", "etc."),
more than one `shall`, several actions joined in one response, quantities with
no number ("quickly", "large"), escape clauses ("if possible"), `shall not`
with no condition, pronouns in the response ("it", "they"), and a passive
response with no actor. Prefer an active response that names what is acted on:
"the platform shall record the failure in the audit log", not "the failure
shall be logged".

## Changing existing requirements

Edit the sentence in its Markdown file, leaving the `### <ID>` heading and the
metadata lines alone, then run `earsie check <file>`. If the requirement is
`approved`, propose the new wording to the user first instead of editing it.

## When an issue has changed

Re-importing an issue flags the requirements written from its earlier content
("source changed, review needed"). Run `earsie trace <issue or requirement ID>`
to see what changed, then tell the user which requirements are affected and
propose new wording where the change matters. Clearing the flag
(`earsie trace <ID> --reviewed`) is the user's action.

## Publishing to Linear

Only when the user asks to publish or update a specific issue. Only approved
requirements are published; you still never approve anything yourself.

1. Run `earsie fetch <ISSUE>` again (or fetch and `earsie import` it), so the
   snapshot holds the current description. If it says "source changed, review needed",
   stop and show the user `earsie trace <ISSUE>` before going further.
2. Build the new description:

   ```sh
   earsie export <ISSUE> --description
   ```

   It is the current description with a "Requirements (EARS)" section replaced
   or added at the end. If the command fails because nothing is approved, tell
   the user which requirements are still drafts and stop.
3. Show the user the section that will be written, then update the issue's
   description in Linear with the command's output, unchanged. Do not reword,
   reorder or reformat any part of it, including the text outside the section.
4. Run `earsie fetch <ISSUE>` once more. It should report
   "unchanged": the requirements section is ignored when comparing content. If
   it reports a change instead, Linear reformatted the description on save;
   show the user `earsie trace <ISSUE>` and let them decide.

If the Linear connection has no tool for updating an issue, it is the
read-only endpoint: print `earsie export <ISSUE>` for the user to paste and
say why.

## Other commands

```sh
earsie check                    # everything; exit code 1 if any error
earsie check <path> --json
earsie list --by pattern        # or component, feature, status, source
earsie trace ENG-123 --json
earsie export ENG-123           # approved requirements as a Markdown section
earsie move <ID> -c <component> -f <feature>   # keeps the ID
```
