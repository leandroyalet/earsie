# Policies

### LOC-2.1
When more than one policy rule matches a ticket, the policy engine shall apply the first matching rule in earsie.toml.

- status: draft
- source: LOC-2 @ dbdf8eb

### LOC-2.2
Where earsie.toml sets a policy for a ticket key, the policy engine shall apply that policy instead of the policy rules.

- status: draft
- source: LOC-2 @ dbdf8eb

### LOC-2.3
If no policy rule matches a ticket, then the policy engine shall apply the default policy.

- status: draft
- source: LOC-2 @ dbdf8eb

### LOC-2.4
While the policy of a ticket requires EARS requirements and no requirement derived from the ticket is approved, the policy engine shall report a policy-ears-missing finding.

- status: draft
- source: LOC-2 @ dbdf8eb

### LOC-2.5
The policy engine shall evaluate the policy of each ticket separately from the policy of the parent ticket.

- status: draft
- source: LOC-2 @ dbdf8eb
