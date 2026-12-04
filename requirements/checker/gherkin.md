# Gherkin

### LOC-3.1
If a scenario has no Then step, then the Gherkin checker shall report a gherkin-no-then error.

- status: draft
- source: LOC-3 @ e9ffd34

### LOC-3.2
If a scenario tag names a requirement ID that does not exist in the repo, then the Gherkin checker shall report a gherkin-unknown-requirement error.

- status: draft
- source: LOC-3 @ e9ffd34

### LOC-3.3
While a scenario has the draft tag, the Gherkin checker shall exclude the scenario from requirement coverage.

- status: draft
- source: LOC-3 @ e9ffd34
