# Stabilisation checklist

Each item is done only when it has a test (named in brackets) or a recorded manual run.

## Done

- [x] Clauses with no comma between them, or a condition after `shall`, are reported
      (`misplaced-clause`, low confidence) [test_rules: test_misplaced_clause]
- [x] Test corpus verified against the EARS paper PDF: 9 prose examples and 4 Table 1
      interpretations, quoted [test_ears: PAPER, PAPER_TABLE]
- [x] `During` accepted in place of `While`, as the paper allows
      [test_ears: test_during_is_an_alias_of_while]
- [x] `joined-response` no longer fires on nouns that look like verbs ("summary and report")
      [test_rules: test_nouns_that_look_like_verbs..., test_joined_actions_are_still_found]
- [x] "clear" and "normal" removed from the vague-word list (verb / state name)
      [test_rules: test_ordinary_words_are_not_vague]
- [x] `earsie move` between feature files and components [test_cli: test_move_keeps_id...]
- [x] `earsie add-component` [test_cli: test_add_component, ..._refuses_a_team_key_in_use]
- [x] `earsie.toml` template lists every configurable rule
      [test_cli: test_template_lists_every_configurable_rule]
- [x] Entry with metadata but no sentence no longer reads the status line as the sentence
      [test_cli: test_entry_with_metadata_but_no_sentence]
- [x] Multi-line sentences, CRLF files, files with no trailing newline
      [test_cli: test_multi_line_sentence_crlf_and_no_trailing_newline]
- [x] Packaged install: wheel built and run in an isolated environment with
      `uvx --from <repo> earsie` (init, new, check; skill file present). Manual run.

- [x] Publishing approved requirements back to the issue: `earsie export`, with the exported
      section ignored by the content hash [test_sources: test_export_*,
      test_publishing_the_section_does_not_cause_drift]

- [x] `earsie fetch` reads issues from Linear's GraphQL API with `LINEAR_API_KEY`
      [test_sources: test_fetch_*]. Manual run against the real API with an invalid key
      (HTTP 401 reported). Not yet run with a valid key on a real issue.

## Blocked on the Linear connection (needs a new Claude Code session)

- [ ] One real `get_issue` call; adjust `sources.normalize` and the skill's import step to
      the actual output; add a test using that output as a fixture
- [ ] Run the skill end to end on a real issue and tune its wording
- [ ] Publish once for real: confirm which MCP tool updates a description, and whether
      Linear reformats Markdown on save (if it does, a publish shows up as a content change)

## Known limits, not planned for this version

- Table 1 of the paper has one requirement whose subject is not a system name ("the
  frequency of ... periods shall be consistent ..."); earsie requires a declared subject.
- `passive-voice` treats any "by" after the verb as an actor ("enabled by default").
- `unmeasurable` flags "short", "high" and similar whenever the sentence has no number.

## Deferred features

Set-level checks (duplicates, contradictions), parent/child hierarchy, spaCy clustering,
CI gate, other languages, MCP server / team use.
