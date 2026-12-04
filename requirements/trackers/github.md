# Github

### LOC-5.1
When the GitHub adapter reads an issue of a repo listed in earsie.toml, the GitHub adapter shall name the issue with the key of the repo and the issue number.

- status: draft
- source: LOC-5 @ 04f9cf0

### LOC-5.2
If an issue number belongs to a pull request, then the GitHub adapter shall report that no issue was found.

- status: draft
- source: LOC-5 @ 04f9cf0

### LOC-5.3
If the GitHub server has no sub-issues, then the GitHub adapter shall read issues without a parent or children.

- status: draft
- source: LOC-5 @ 04f9cf0

### LOC-5.4
If no token is set in GITHUB_TOKEN or GH_TOKEN, then the GitHub adapter shall use the token of the signed-in GitHub CLI.

- status: draft
- source: LOC-5 @ 04f9cf0

### LOC-5.5
If the published description is longer than 65536 characters, then the tracker sync shall refuse to publish to GitHub.

- status: draft
- source: LOC-5 @ 04f9cf0
