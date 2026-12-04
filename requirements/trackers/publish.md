# Publish

### LOC-4.1
When the user runs publish without the --yes option, the tracker sync shall show the change to the description without writing the change to the ticket.

- status: draft
- source: LOC-4 @ 79f258b

### LOC-4.2
When the tracker sync publishes to a ticket, the tracker sync shall keep the text outside the managed sections unchanged.

- status: draft
- source: LOC-4 @ 79f258b

### LOC-4.3
If the ticket changes between the publish plan and the write, then the tracker sync shall stop without writing to the ticket.

- status: draft
- source: LOC-4 @ 79f258b

### LOC-4.4
If a requirement derived from the ticket was written from an earlier version of the ticket, then the tracker sync shall refuse to publish.

- status: draft
- source: LOC-4 @ 79f258b

### LOC-4.5
If the policy of the ticket is not met and the user did not pass the --allow-incomplete option, then the tracker sync shall refuse to publish.

- status: draft
- source: LOC-4 @ 79f258b

### LOC-4.6
If the tracker changes the formatting of the published sections on save, then the tracker sync shall warn the user.

- status: draft
- source: LOC-4 @ 79f258b
