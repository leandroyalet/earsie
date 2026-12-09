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

## Safety and EARS limits (review of 2026-12-05)

- [x] One lock per repo around every command that changes it, and every file
      written whole (temporary file, then replace): parallel `new` calls get
      distinct IDs and all are written [test_safety_and_limits]
- [x] Publish: a fence longer than any backtick run in the scenarios;
      `--yes` needs the preview's `--plan` digest; a plan removes the
      sections when nothing is approved any more [test_safety_and_limits]
- [x] EARS limits as rules: one system name (error), the component's own
      subjects (error), `multiple-sentences`, `multiple-triggers`,
      `too-many-conditions`, `formula`, `constraint`, `decision-table`,
      `state-machine`, "unless" in `misplaced-clause` [test_safety_and_limits]
- [x] Approval bound to the text: `- status: approved @ <hash>` and
      `@approved-<hash>` on scenarios; `approval-changed` (error) and
      `approval-unrecorded` (warning); publish refuses both; a changed
      approval does not meet a policy [test_approval_binding, test_config_rules]
- [x] Snapshots: `.earsie/sources` by default for new repos, `snapshot-missing`
      warning, an unchanged fetch rewrites nothing [test_snapshots]
- [x] Errors: `auth` and `internal` codes, `--version`, every stored ticket
      field type-checked, unreadable files are `data` [test_errors]
- [x] Ticket keys in any case everywhere; `new --source` never reads a path
      [test_keys]; previews of tracker writes refuse offline what the write
      would [test_ticket_previews]; `ticket edit --state` [test_tickets]
- [x] `earsie.toml`: unknown rule names and a policy that cannot be met are
      refused [test_config_rules]
- [x] `move` takes along the scenarios that test only the moved requirements
      [test_move_scenarios]
- [x] Independent review of the above, all reproduced and fixed
      [test_review_round2]: Backgrounds in the scenario approval hash; publish
      refuses a changed scenario instead of dropping it; `move` leaves
      scenarios that inherit Feature tags, and checks the target; ticket-key
      tags outside the hash; `scenario add` drafts a scenario tagged only on
      its Examples; IDs in any case in trace/approve/deprecate/edit/move; a
      blocked plan shows no diff; the lock in the git folder, not the temp
      directory; a Rule's Background published with its own scenarios only
- [x] Second review pass, all fixed [test_review_round2]: `readme` refused as
      a feature name; `move` checks the target's Feature-line tags; published
      scenarios keep their `Rule:` lines, and the Rule is part of the
      approval; `export` names the file to approve for a changed scenario
- [x] Also: `duplicate-requirement`, READMEs under requirements/ skipped,
      `scenario remove`, `policy changed` on fetch, Typer below 1.0
      [test_repo_checks, test_scenario_commands, test_policies]

## Workspaces: user scope by default (2026-12-06)

- [x] A workspace is a directory with earsie.toml; format 2 keeps ids.json and
      tickets/ in its root [test_workspaces]
- [x] User scope by default: `<data dir>/workspaces/<name>/`, nothing written
      to the repository; directories bound in `<config dir>/config.toml`
- [x] Platform directories: XDG on Linux, Application Support on macOS (XDG
      when set), AppData on Windows; no dependency
- [x] `init --scope project` keeps the workspace in `<repo>/.earsie/`
- [x] One workspace per command, never merged: --workspace / EARSIE_WORKSPACE,
      then a project workspace above, then the deepest binding
- [x] `workspace list|bind|unbind`; `config` shows scope, root, resolved_by
- [x] The older layout still loads as a project workspace; doctor suggests
      `migrate`, which previews, copies to user scope (repository untouched)
      or moves into .earsie/
- [x] The lock: a user workspace's in itself, a project's in its git folder
- [x] Every test that uses a workspace runs in both scopes (conftest `repo`)
- [x] No credential in any file in either scope

## Requirement quality engine (2026-12-06)

- [x] Word-level detectors of core/rules.py exposed with spans and shared by
      `check` and the engine; `check` unchanged [test_detectors, test_rules,
      test_safety_and_limits]
- [x] Notation-neutral segmentation: conditions leading or trailing, any modal
      verb, predicate, missing actor [test_quality_segment]
- [x] Six dimensions, each rule in exactly one; issue vs potential; severity,
      evidence, message and review area [test_quality_rules, test_quality_segment]
- [x] Scoring: integer penalties, repeats capped at twice, overlapping evidence
      and subsumed rules not counted twice, weighted mean rounded half up,
      not-assessed dimensions out of the denominator, critical issues listed
      apart, ruleset version pinned to a digest [test_quality_scoring]
- [x] Consistency only with related requirements: opposite responses,
      different numbers, variant spellings [test_quality_consistency]
- [x] EARS compliance kept out of the score: no import of the EARS parser,
      notation-only pairs score the same [test_quality_independence]
- [x] `[quality]` weights, pass_score, disable; `[rules]` "off" honoured
      [test_quality_config, test_quality_service]
- [x] `earsie assess [ID...] [--text]`: storage, ticket keys, related sets,
      EARS apart, JSON contract, exit 1 on a failing requirement
      [test_quality_service, test_assess_cli, test_agent_cli]
- [x] `earsie compare [TICKET] [--original] [--to] [--to-text]`: one-to-one and
      one-to-many, pooled issues, resolved/remaining/introduced, information
      loss and additions, semantic equivalence never claimed, exit 1 on a
      regression [test_compare_core, test_compare_cli, test_agent_cli]
- [x] Same bytes on every run, any hash seed, any file order
      [test_quality_determinism]
- [x] Self-review of the engine, each defect reproduced and fixed
      [test_quality_review]: quadratic time on long text; a wide and/or
      clause hiding a vague term; a range "1-2" taken for a spelling of "12";
      a modal inside a condition or trailing clause read as a missing response
      or a second obligation; text with no words scored 100; "as long as";
      "the former owner"; quality words inside a condition; "U.S." ending a
      sentence; a Markdown heading joined to the next line [test_compare_cli];
      a subsumed issue reported as introduced [test_compare_core]; the
      repository's own requirements have no actual issue (read only)
- [x] README "Measuring requirement quality"; skill guidance; 0.5.0 skill
      recognised as outdated
- [x] Second, independent review: 14 defects, each reproduced and fixed
      [test_quality_review2, test_quality_independence]: a text stating no
      behaviour passed (now a critical missing-response; obligation markers
      "is required to", "need to", "has to", "want to"; stated actions); a
      critical issue hidden when no weighted dimension is assessed, and "???"
      not assessed; one-to-many pooling collapsing distinct defects (now only
      true copies); notation-only pairs scoring differently (chained
      conditions, trailing "where", "is required to", a stated action); a
      bullet list read as one sentence; subsumption across the whole
      requirement (now in the same place), and one missing threshold counted
      twice; "as soon as" read as vague; "???" and "Mr." ending a sentence
      (also in `check`); a modal in reported content as a second obligation;
      conflicts found only with a comma after the condition; "sign-in" vs "to
      sign in" as variant spellings; a deprecated requirement named with
      `--to` compared silently (now `status` and `warnings`); `ears.after`
      typed apart from `ears.before` (now `compliant`, `compliant_count`,
      `total`); an escape clause between commas read as a joined action
- [x] Missing behaviour split by certainty: critical `missing-response` only
      with no candidate main clause (conditions only, a noun phrase, a single
      word, a bare modal); a clause-like text with no known verb gets the
      potential `unrecognised-behaviour`; plural subjects with no determiner
      ("Managers approve refunds") are stated actions; realistic prose has no
      critical issue [test_quality_review2]
- [x] Precision and recall per rule, measured against a labelled corpus of 262
      texts (213 written from the rule definitions, 49 of earsie's own), labelled
      blind by two models; tests/corpus/REPORT.md, kept up to date by a test
      [test_quality_corpus]
- [x] Ruleset 2, from the first measurement: an imperative with a verb outside
      the list ("Reboot the node if ...", "Log in with SSO") gets `missing-actor`,
      not a false critical `missing-response`; quoted text is content for the
      wording rules and ends no sentence; a vague term defined by a number
      ("fast, meaning within 1.5 seconds") is not vague. Issues' precision on the
      corpus 0.89 -> 0.97, no true positive lost [test_quality_ruleset2]
- [ ] Recall: `joined-response` 0.35, `nested-conditions` 0.33,
      `conflicting-response` 0.40 (worded differently), `undefined-reference`
      0.44 ("specified in section 4.2"); precision: `pronoun` 0.45,
      `unrecognised-behaviour` 0.38. `check` still flags quoted text
- [x] Ruleset 3, from the review of ruleset 2: a quoted placeholder still
      counts; prepositions and adverbs start no imperative ("Between the two
      nodes."); a vague term is defined only by a measurement (a comparator or
      a unit), not "see REQ-12"; an inch mark (5") opens no quotation; "Supply",
      "Embed", "Bring", "Focus" are imperatives. Publish ignores only alignment
      padding of "." items outside fenced blocks [test_quality_ruleset2,
      test_publish_normalise]. Cost on the corpus: a quoted status value
      ('To be confirmed') is a placeholder again (issues' precision 0.97 -> 0.96)
- [ ] Calibrate penalties, weights and thresholds against requirements people
      have rated (the model is an uncalibrated heuristic); the corpus labels
      presence only, not severity

## Verified against the real services (2026-12-07)

The fakes encode what the adapters send and expect. Each item needed one real
run; they were run with earsie 0.6.0 on a real Linear team and a private GitHub
repository, with throwaway issues.

- [x] Linear: fetch with a real key: title, state, labels, `children` and `parent`
      as the adapter reads them. Still unseen: `project` filled in (no issue was
      in a Linear project)
- [x] Linear: `projects` (teams), `ticket create` with team lookup, a label and a
      parent, `ticket link`, `publish`
- [x] Linear reformats Markdown on save: `-` bullets become `*`, and a published
      list of ten or more requirements has its numbers right-aligned (" 1." ...
      "21."). `publish` then showed the whole section as a change on every run.
      Fixed: the comparison ignores a numbered item's indentation and reads
      "1\." as "1."; alignment alone no longer warns
      [test_linear::test_publish_after_linear_*_has_nothing_more_to_write]
- [x] Linear: rate limits are HTTP 429 with the GraphQL code `RATELIMITED`
      (Linear's API documentation, "Rate limiting"); the adapter checks both
- [x] GitHub: `issueType`, `parent`, `subIssues` and `addSubIssue(replaceParent:)`
      on github.com, confirmed apart with `gh api`. `issueType` is null on a
      personal repository (issue types belong to organisations)
- [ ] GitHub: `publish` round trip (the body is stored as sent)
- [x] The skill, end to end, in a Claude Code session on a real ticket: fetch,
      status, check, new, scenario add, compare; approve and publish by the user
- [ ] `earsie init` asks for the snapshot directory with no terminal to answer,
      and aborts instead of taking its default
- [ ] `compare` reads a fenced code block in a ticket description as prose: an
      example in the ticket floods `information_loss` (one "entity" made of the
      whole block) and gives the original issues it does not have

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
- The lock is advisory, one per workspace (a project's in its git folder,
  a user's in the workspace): it orders earsie commands on one machine, not edits
  by hand, a `git pull`, or two clones of the same repo.
- An approval hash covers the sentence (requirements) or the requirement tags,
  name, steps and Backgrounds (scenarios). Data a step refers to outside the
  file (fixtures, step definitions) is not part of it.
- The published "Requirements (EARS)" list is numbered 1..n over the approved
  requirements, not by their IDs (an ID would make the tracker link the ticket
  to itself); after a deprecation the numbers shift.
- Tracker queries read at most 250 sub-issues (Linear) or 100 sub-issues and
  100 labels (GitHub) per ticket, without paging; `fetch --children` skips
  children in GitHub repos with no key. Paging needs a real-service run to
  verify (see above).
- The EARS limit rules are word patterns: `formula` misses formulas in words
  ("twice the amount"), `constraint` knows a fixed list of phrasings, and
  `decision-table` groups only requirements in one file with the same When.

- Quality engine: English word patterns only. Known false positives: `pronoun`
  on an unambiguous "it", `passive-voice` takes any "by" as an actor,
  `unmeasurable` on "short"/"high" used without a quantity, `absolute` on a
  legitimate "never", `missing-threshold` on "availability of a function".
  Segmentation is approximate (an actor only before a modal or as a bare verb;
  "if" meaning "whether" read as a condition).
- Consistency finds only negation and number differences between otherwise
  identical statements, and variant spellings of hyphenated terms.
- Information loss is lexical: paraphrases, number words and unit changes are
  missed or falsely flagged; the ticket title is not compared; Markdown is read
  line by line.
- Sentence-level rules (`long-sentence`, `multiple-sentences`...) are matched
  before/after by rule alone, so a different long sentence reads as remaining.

## Future

MCP server (`earsie[mcp]` calling services), `update`/`uninstall` commands, GitHub
Projects, OS keychain for credentials, comments and state changes, set-level checks
(duplicates, contradictions), spaCy clustering, other languages.
