# Checklist

Each item is done only when it has a test (named in brackets) or a recorded manual run.
The roadmap itself is tracked in earsie: `earsie status LOC-1 --tree`.

## 0.1 (stabilisation)

- [x] misplaced-clause, verified paper corpus, During alias, joined-response nouns,
      move, add-component, template rules, entries without a sentence, CRLF files
- [x] Packaged install with `uvx --from <repo> earsie` (manual run)
- [x] export, with the exported section ignored by the content hash

## 0.2 (architecture review of 2026-12-03)

- [x] Phase 0: Python 3.11, `format = 1`, earsie's own requirements in this repo;
      fix hyphenated 'shall'/'if' [test_rules: test_shall_inside_a_hyphenated_word...,
      test_cli: test_format_version]
- [x] Phase 1: core/storage/providers/services; Ticket with relations; old snapshot files
      load [test_tickets]
- [x] Phase 2: policies, status, local tickets [test_policies]
- [x] Phase 3: Gherkin parse/check/trace/approve/publish [test_gherkin]
- [x] Phase 4: Linear adapter, safe publish [test_linear, against tests/fake_linear.py]
- [x] Phase 5: GitHub adapter [test_github, against tests/fake_github.py]
- [x] Phase 6: install, doctor, skill, README [test_install]
- [x] Tests cannot touch the real home directory (conftest: isolated_home)
- [x] Code review of 0.2.0: publish keeps text added under a section, GitHub
      non-2xx writes fail, CommonMark fences, local tickets re-hashed on read,
      parent checked before create, approve edits only tag lines, one
      line-splitting rule for requirement files, CRLF/BOM kept, config types,
      add-component validates before writing, exit codes 1/2/3, Gherkin
      placeholders per Examples, Examples tags, ticket keys as plain tags
      [test_review_fixes]

## 0.3 (agent interface)

- [x] Agent interface: one JSON contract (`success`, `error.code`, exit codes)
      on every command but init and install; errors as JSON with `--json`;
      `edit`, `ticket show`, `config`, `check <ID or ticket>`; `new --json`
      never prompts; skill uses them; README reference [test_agent_cli]
- [x] `scenario add` / `scenario edit`: Gherkin text in, checked, written as
      given and tagged @draft beside its requirements; edit replaces one
      scenario and keeps the file [test_scenario_commands]

## Not yet verified against the real services

The fakes encode what the adapters send and expect. Each item needs one real run.

- [ ] Linear: fetch with a real key (field names, `children`, `parent`, `project`)
- [ ] Linear: `projects`, `ticket create` (team lookup, labels), `ticket link`, `publish`;
      whether Linear reformats the published Markdown on save
- [ ] Linear: the GraphQL error code for rate limits (assumed `RATELIMITED`)
- [ ] GitHub: the GraphQL fields `issueType`, `parent`, `subIssues` and the
      `addSubIssue(replaceParent:)` mutation on github.com
- [ ] GitHub: `publish` round trip (the body is stored as sent)
- [ ] The skill, end to end, in a Claude Code session on a real ticket

## Known limits, not planned for this version

- Table 1 of the EARS paper has one requirement whose subject is not a system name;
  earsie requires a declared subject.
- `passive-voice` treats any "by" after the verb as an actor ("enabled by default").
- `unmeasurable` flags "short", "high" and similar whenever the sentence has no number.
- A requirement cannot quote EARS keywords ("the word shall", "If clauses"); the parser
  reads them as structure.
- The check right before a publish write compares `updatedAt`; neither tracker offers a
  true compare-and-swap, so a change in the same second can be missed.

- In a "Requirements (EARS)" section every numbered item is earsie's: an item
  someone adds there is replaced on the next publish (the diff shows it first).
- A snapshot stored by an earlier version keeps the hash computed then. For a
  description with text after a published section, or a heading inside a code
  block, the first fetch after upgrading may report a change that needs
  `trace --reviewed`.
- No comma is required between the last clause and the subject
  ("When a user signs in the platform shall ...").

## Future

MCP server (`earsie[mcp]` calling services), `update`/`uninstall` commands, GitHub
Projects, OS keychain for credentials, comments and state changes, set-level checks
(duplicates, contradictions), spaCy clustering, other languages.
