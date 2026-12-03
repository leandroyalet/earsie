# Http

### TRK-001
If a tracker answers a read with a rate limit or a server error, then the tracker sync shall send the read once more.

- status: draft

### TRK-002
When a request that creates or changes a ticket fails, the tracker sync shall report the failure without sending the request again.

- status: draft
