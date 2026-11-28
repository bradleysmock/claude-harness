
> `<worktree>` and `<project>` below are placeholders: resolve them with "Resolve the worktree" in `${CLAUDE_PLUGIN_ROOT}/context/harness-reference.md` before use. A read step falls back only on exit code 3 (nothing checked out); any other failure stops.
>
> `<ticket-dir>` is the ticket's working directory, and `ticket <verb>` means `python3 "${CLAUDE_PLUGIN_ROOT}/lib/ticket.py" <verb>`: see "Ticket storage" in `${CLAUDE_PLUGIN_ROOT}/context/harness-reference.md`.

Generate a concise ticket status summary from the `.tickets/` directory.

**Optional ticket argument (ticket 0075).** If `$ARGUMENTS` names a single
four-digit ticket, produce the same output below and additionally append a
trailing `### Audit` section (after Step 3's normal output) built from
`lib.audit.read("XXXX", root=project_root)` — one line per entry
(`<ts> <who> <action>: <detail>`), oldest first, omitted entirely when no
entries exist for that ticket. No argument keeps today's full-portfolio
output unchanged.

> **Source of truth (harness-tickets model).** In-flight tickets no longer live on `main` — the number claim and coarse lifecycle live on the `harness-tickets` ledger, and the ticket dir lives only on its feature branch. Enumerate in-flight and completed tickets from the ledger (which joins worktree fine status and `main`'s `completed/`):
> ```bash
> python3 "${CLAUDE_PLUGIN_ROOT}/lib/ticket.py" list-json   # [{number,slug,title,status,owner,effort,depends_on,branch,completed}]
> ```
> The `ticket.py dirs` listing below still surfaces any local/legacy copies and each ticket's worktree status, but the ledger is authoritative for *which* tickets are in flight (a local scan on `main` alone would see zero in-flight tickets).

## Step 1 — Read all status files

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/lib/ticket.py" dirs   # [{slug, path, completed}] — read each <path>/status.md
```

Separate tickets by location and status:
- **Active tickets**: any ticket under `.tickets/` (not `completed/`) — these are open regardless of status value.
- **Completed tickets**: any ticket `dirs` marks `completed` — these are archived (status `done` or `cancelled`).

Collect each active ticket's number, title, status string, and `owner` field. Read these from the ticket's **worktree** copy when it exists locally — `<ticket-dir>/status.md` — because post-claim states (`solution`, `implementing`, `review-ready`, `changes-requested`) are **branch-only**; `main`'s copy is just the `claimed` stub. Fall back to `main`'s stub when the worktree is absent.

> **Cross-machine limitation:** without the ticket's worktree locally, only `main`'s `claimed` stub is visible, so the ticket reads as `claimed` even when its pushed branch is further along. Accepted; inspect the branch directly (`ticket.py read-at ticket/<slug> <slug> status.md`) if needed.

## Step 2 — Read problem.md for open tickets

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/lib/ticket.py" brief XXXX problem.md   # once per active ticket
```

From each open ticket's `problem.md`, extract:
- Any `## Dependencies` section listing other ticket numbers
- Scope signals: tickets touching migrations + multiple handlers + middleware are **large**; tickets adding a filter or extending one endpoint are **small**

## Step 3 — Output

Produce output in this exact structure — no preamble, no closing remarks:

### Open Tickets

| Ticket | Title | Status | Owner |
|---|---|---|---|
| NNNN | Title | `status` | owner |

*(sorted ascending by ticket number)*

### Completed Tickets

| Ticket | Title | Status |
|---|---|---|
| NNNN | Title | `done` / `cancelled` |

*(sorted ascending by ticket number; omit section if no completed tickets)*

### Implementation Order

**Wave N — [short wave label]**
N. **NNNN** — one-line reason (size signal + dep note if relevant)

**Critical path:** `NNNN → NNNN → NNNN` — one sentence naming the bottleneck ticket.

### Dependency Graph

Build the dependency graph from every open and completed ticket's `depends-on:` field by
delegating to `ticket_deps.py` — do **not** re-implement graph logic in prose:

```python
from pathlib import Path
from lib.ticket_deps import build_graph, load_project_statuses, mermaid_diagram, topo_layers

graph = build_graph(load_project_statuses(Path(".")))   # open and completed tickets
diagram = mermaid_diagram(graph)                # Mermaid `graph TD`, labels sanitized
waves = topo_layers(graph)                      # execution-order waves
```

Render a fenced ` ```mermaid ` block containing the `graph TD` output so GitHub renders it:

````
```mermaid
graph TD
    0010["0010 Base ticket"]
    0032["0032 Dependent ticket"]
    0010 --> 0032
```
````

Then render the **execution-order waves** from `topo_layers` in the same wave format as the
Implementation Order section above (one wave per topological layer). If no ticket declares a
`depends-on:` field, state: *No declared dependencies — all tickets are independent.*

## Ordering rules

1. **Status stage first** — `implementing` > `review-ready` > `requirements` > `solution` > `problem` > `open`. Tickets already in motion go first.
2. **Unblock others early** — if ticket A is a dependency of tickets B and C, A moves up.
3. **Small before large** — when two tickets have equal priority, the smaller one goes first.
4. **Wave labels** should be short and descriptive (e.g., "finish active work", "small unblocked extensions", "audit foundation", "capstone / depends on all above").

## Critical path

The longest dependency chain: `A → B → C` where each ticket is a dependency of the next. Follow with one sentence naming the end goal. If all tickets are independent, say: **Critical path:** none — all open tickets are independent.
