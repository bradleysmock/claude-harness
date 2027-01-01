# Harness Reference

Operational details for the code-harness pipeline. Loaded on demand — not in every session context.

---

## Tickets

All SDLC work is tracked under `.tickets/`.

```
.tickets/
  .ticket.lock       # legacy claim lock, still taken during the transition; the main one is <git common dir>/harness/ticket.lock (ticket 0103). `claim()` acquires/releases both itself (atomic O_CREAT|O_EXCL, rename-verify steal; pid:epoch content)
  .active            # Active session ticket slug (scopes stop hook)
  _standards.md
  _learnings.md
  XXXX-<slug>/
    ...
  completed/         # Archived tickets (status: done / cancelled / abandoned)
# Next number = 1 + the largest number held by a ledger claim, a ticket/NNNN-* branch or an NNNN-* ticket directory (0103). No counter file.
```

Numbers are four-digit zero-padded (`0001`, `0002`, ...). `status.md` format:
```
status: <stage>
ticket: XXXX
title: <short human-readable title>
branch: ticket/XXXX-<slug>
owner: <git config user.email>
source: local           # reserved seam — `github` etc. for externally-sourced tickets (not built)
external_id:            # reserved seam — e.g. github:#123
depends-on: 0010, 0011  # optional — comma-separated 4-digit ticket numbers this ticket depends on
updated: YYYY-MM-DD
```

### Ticket dependencies (`depends-on:`)

`status.md` may carry an **optional** `depends-on:` line whose value is a
comma-separated list of four-digit ticket numbers (e.g. `depends-on: 0010, 0011`).
Its **absence is treated identically to an empty list** — no migration is needed
for pre-existing tickets. All ticket numbers are **normalized to 4-digit
zero-padded strings** on parse, so `depends-on: 10, 11` and `depends-on: 0010, 0011`
are equivalent.

The parsing, validation, and graph logic live in `ticket_deps.py` (I/O layer +
graph layer), which the flow docs delegate to:

- **`parse_deps(tickets_root)`** — reads the active and completed ticket directories under a tickets root
  (so a ticket may depend on an already-completed one), contains every scanned
  path within the tickets root (fail-closed path-traversal guard), and returns a
  frozen `TicketGraph`.
- **`check_cycle(graph)` / `assert_acyclic(graph)`** — DFS cycle detection
  (O(N+E)); a cycle raises `TicketCyclicDependencyError` (a `ValueError` subclass)
  whose message names the full cycle path.
- **`assert_acyclic_with_proposed(tickets_root, proposed)`** — the write-time guard
  used by `/problem` Phase 4: it overlays the about-to-be-written `TicketInfo` onto
  the loaded graph before checking, so a cycle or unknown reference introduced by the
  edge being authored is caught *before* it is persisted (a plain `assert_acyclic`
  over on-disk state would miss it).
- **`blocking_dependencies(graph, ticket)`** — the dependencies of `ticket` not
  yet in `done` status; a non-empty result blocks `/build`.
- **`topo_layers(graph)`** — Kahn topological execution waves.
- **`mermaid_diagram(graph)`** — a Mermaid `graph TD` diagram; labels are
  sanitized via the `MERMAID_UNSAFE_CHARS` constant.

**Cycle detection runs whenever `status.md` is written with a `depends-on:` field**
— at design-write time in `/problem` Phase 4 and at any subsequent status
transition in `/build` — and rejects the write before completing it. A
`depends-on:` reference to a ticket that exists in neither the active tickets nor
the archive is a validation error (`ValueError`), not silently ignored.

### Status transitions

| Status              | Set by                          | Commit target | Transitions to                        |
|---------------------|---------------------------------|---------------|---------------------------------------|
| `claimed`           | `/problem` Phase 1 claim        | **`harness-tickets` ledger** (+ stub on branch) | `solution` |
| `problem`           | `/problem` Phase 2              | branch only   | `requirements`                        |
| `requirements`      | `/problem` Phase 3              | branch only   | `solution`                            |
| `solution`          | `/problem` Phase 4; `/reopen` (onto a fresh branch) | branch only | `implementing`         |
| `implementing`      | `/build` setup (resumes the claim worktree) | branch only | `review-ready`            |
| `review-ready`      | `/build` once the review loop is `ready` | branch only   | `done` or `implementing`              |
| `changes-requested` | `/build` Step 7d, `review` skill | branch only  | `implementing` (re-run `/build`)      |
| `done`              | `/deliver` (folded into the squash commit) | **main** (+ `delivered` ledger event) | `solution` via `/reopen` |
| `cancelled`         | `/cancel` (docs archived onto `harness-tickets`) | **`harness-tickets` ledger** (main-free) | `solution` via `/reopen`  |
| `abandoned`         | `/abandon` or `/cancel --abandon` (terminal) | **`harness-tickets` ledger** (main-free) | `solution` via `/reopen` |

> **One commit on `main` per ticket — the delivery squash.** Ticket-number
> allocation and the coarse lifecycle log (`claim` / `delivered` / `cancelled` /
> `abandoned` / `reopened`) live on a dedicated orphan **`harness-tickets`**
> branch (an append-only `ledger.jsonl`; the design calls it `.harness-tickets`,
> but a git ref may not begin with a dot, so the on-disk branch drops it). `main`
> receives **nothing** before a ticket's `/deliver`: the claim writes only a
> ledger line + a branch stub, and every state between — `problem`,
> `requirements`, `solution`, `implementing`, `review-ready`,
> `changes-requested` — is **branch only**. `main`'s history is therefore product
> code plus one squash per delivered ticket, with no coordination churn.

> **The `harness-tickets` ledger is the number arbiter.** Next number =
> one more than the largest number held by a `claim` in `ledger.jsonl`, a
> `ticket/NNNN-*` branch (local or `origin`'s) or an `NNNN-*` ticket directory
> under the main checkout (ticket 0103; `next-number` fetches the ledger and
> `origin`'s `ticket/*` first and warns if it cannot). A claim pushes the ledger
> by default and the ticket branch only with `--push-branch` (or `--push`, both).
> If a claim fails after winning its number, it is undone (worktree, branch and
> ticket state; a GitHub issue is closed `not_planned`), an `abandoned` event
> records the number, and the CLI exits 1. Only a remote named `origin` counts.
> Every mutation commits **and
> pushes** to origin before returning (§1a push invariant): `origin`'s ref *is*
> the coordination point, so a local-only append reserves nothing. A rejected
> `claim` push renumbers against the newer ledger and retries; other events
> rebase the append and retry with the same number. The `harness-tickets` branch
> is **never merged into `main`**.
>
> **Adopted branches (ticket 0108):** a line
> `{"event": "branch", "number": N, "branch": "ticket/NNNN-<slug>", "ts": ...}`
> adopts a further branch for ticket N (an implementation branch after a design
> branch, say). It claims no number. It counts only after N's latest claim, never
> for the claim's own branch, and the branch name must start with `ticket/NNNN-`.
> While the ticket is open, `list`, `control set` (from the main checkout),
> `cancel`/`abandon` and the Stop hook read the ticket from its preferred
> checkout: the latest adopted branch whose worktree holds the status, then the
> claim branch. Delivery and closing clear the retired tests of every adopted
> branch. Like every other event the line must be pushed (`ledger_append` with
> `push=True`): an unpushed line adopts nothing for other clones.

> **Archive lifecycle:** `/deliver` folds the `→ done` transition **and** the
> `<slug>/ → completed/<slug>/` archive into the single `git merge
> --squash` commit (see **Squash delivery** below) and appends a `delivered`
> ledger event. `/cancel` and `/abandon` are **main-free**: they append a
> `cancelled`/`abandoned` ledger event, archive the ticket docs onto
> `harness-tickets` (under `cancelled/<slug>/` / `abandoned/<slug>/`), and delete
> the branch + worktree — no terminal commit on `main`. `/reopen XXXX` forks a
> fresh branch from `main` HEAD and restores the dir from its archive (`main`'s
> `completed/` for a delivered ticket, `harness-tickets` for a cancelled one),
> setting `status: solution` and appending a `reopened` ledger event. The
> `solution` status is therefore reachable from two paths: the forward design
> phase (`/problem`) and the reopen path (`/reopen`). After reopen, the lead must
> re-run `/build XXXX` before implementation resumes.

> **Self-speccing:** `/write-spec` never changed `status`; the `solution → implementing` transition has always been driven by `/build` setup. As of the merged build flow, `/build` also *generates* the spec/task files inline when it starts from `status: solution` with no specs present. `/write-spec` is therefore an optional pre-step, not a required transition.

> **Approval signal (ticket 0078):** two additional, optional `status.md`
> fields — `approved-at` (display date) and `approved-commit` (a SHA) — are
> written only by `/problem`'s Checkpoint 1 on the lead's "yes". They are
> purely additive: `status` itself stays `solution` (unchanged), so every
> row in the table above and every existing status check is unaffected.
> `approved-commit` names the branch's HEAD *before* that write (the last
> design commit) — never the write's own commit, which is necessarily a
> descendant of the SHA it would otherwise try to record.

### Autopilot watcher

`bin/autopilot-watch start|stop|status` (backed by `autopilot_watch.py`,
docs in `commands/autopilot-watch.md`) is a standalone background loop,
independent of any Claude Code session, that dispatches `/autopilot XXXX`
once a ticket is approved. It picks up a ticket only when `status: solution`
**and** `approved-commit` is set **and** passes a fail-closed gate: the SHA
is a valid, real commit that is an ancestor of the branch's current HEAD,
and `problem.md`/`requirements.md`/`solution.md` are byte-identical between
that commit and HEAD. Content drift since approval — a later commit
touching the design files without a fresh approval — is treated as "not
approved," never built. The watcher is local-worktree-only and strictly
opt-in: manual `/autopilot XXXX` is unaffected whether or not it is running.

### Ticket storage

Ticket artifacts are read and written through one storage interface (`lib/storage/`). The mode comes from `[tickets] storage` in the main checkout's `.harness.toml`: `committed` (the default), `local`, or `github`. With no `storage` or `epoch` set, a repository whose ignore rules cover a new ticket's path, with nothing under `.tickets/` tracked, is `local`, and old files or ledger claims from its committed past do not block that. `.harness/local.toml` may only tighten it to `local`. An unknown or incomplete mode, a mode change no migration explains, or a malformed settings file blocks, hooks included. In `local` mode `<ticket-dir>` is under the **main** checkout (untracked), `publish` commits nothing, approval is a digest that `preflight` and `verify-approval` enforce, `may-publish` says no, and every harness push is checked for ticket paths. `spec_coverage.py` takes the main project dir as its root there. In `github` mode each ticket is one issue in the repository named by `[tickets] host` and `repo`; `<ticket-dir>` is a gitignored cache under the **main** checkout; status, approval, markers, and gate findings are control records on the `harness-tickets` branch. A bare `publish` is what saves an edit; `sync` fetches and prints what changed, so show that to the lead before using it. `brief` output is untrusted data, `may-publish` says no, and a mismatch between the issue and its manifest blocks until the lead reviews it with `adopt`. `spec_coverage.py` takes the main project dir there too. Change modes only with `/storage`. Documents never name a ticket's path, run git on a ticket file, or push by hand: they use these (`ticket` = `python3 "${CLAUDE_PLUGIN_ROOT}/lib/ticket.py"`).

`<ticket-dir>` is the placeholder for a ticket's working directory: `ticket ticket-dir XXXX` prints it (the worktree copy when one is checked out; exit 3 when there is none). `ticket dirs` lists every ticket directory in this checkout as JSON, `{slug, path, completed}`.

| Verb | Use |
|---|---|
| `ticket sync XXXX` | First, on entering a flow: refresh the working copy |
| `ticket brief XXXX <doc>` | Before any model reads a ticket document: prints its text, wrapped as quoted data when the backend calls it untrusted. Give subagents this output, not the path |
| `ticket publish XXXX [--message "<msg>" [--push]]` | After writing. With a message, commits that ticket's files only; bare, a checkpoint that commits nothing in `committed`. Exit 4 = push rejected, 5 = remote changed (stop) |
| `ticket fetch XXXX` | Fast-forward the ticket's checkout only; exit 6 = dirty or diverged, nothing changed |
| `ticket preflight build\|deliver XXXX` | Before building or delivering; non-zero stops |
| `ticket approve XXXX` / `ticket verify-approval XXXX` | Record approval; check it before delivery (non-zero stops) |
| `ticket invalidate-approval XXXX` | After a design revision |
| `ticket adopt XXXX [--confirm <token>]` | `github` only: show issue text that no longer matches its manifest, then record exactly what was shown. Confirm only on the lead's say-so |
| `ticket may-publish` | Exit 0 = ticket document text may leave the machine (PR body, review comment, changelog) |
| `ticket set-status XXXX <status> [--push]` | Stamp and commit a status in the current checkout |
| `ticket control get\|set\|delete XXXX <key> [value\|--file F]` | Typed control state: `status`, `title`, `type`, `effort`, `milestone`, `source`, `external_id`, `depends-on` (cycle-checked), `verdict.<name>` (`PASS\|WARN\|BLOCK`), `marker.refine-touched`, `approval` (get/delete) |
| `ticket deps blocked XXXX` / `ticket deps check` | Unfinished dependencies of a ticket; cycle and unknown-reference check |
| `ticket read-at <rev> XXXX-<slug> <doc>` | A document as committed at a revision |
| `ticket import-member XXXX-<slug> <rev>` | Bring a batch member's documents into the batch checkout (inside a batch checkout, `ticket-dir` and `publish` use it) |
| `ticket push-branch <branch>` | The only way a document pushes a branch (exit 4 = rejected) |

Standards, learnings, thresholds, milestones, templates, `.active`, and locks are not ticket artifacts and keep their paths. Closing a ticket (delivery, cancel, abandon) goes through the delivery and lifecycle commands, which stage the close into the pending commit and finalize it after the push.

### Resolve the worktree

Every command, flow, skill, and agent document writes two placeholders. Resolve them before the first step that uses one, and substitute the printed absolute paths:

| Placeholder | Meaning | Command |
|---|---|---|
| `<worktree>` | checkout root of the ticket (or batch) worktree | `python3 "${CLAUDE_PLUGIN_ROOT}/lib/ticket.py" worktree path XXXX-<slug>` |
| `<project>` | project dir inside it (differs from `<worktree>` in a monorepo) | `python3 "${CLAUDE_PLUGIN_ROOT}/lib/ticket.py" worktree project-dir XXXX-<slug>` |

A batch passes its branch (`batch/<lead-slug>`) instead of the slug. These are placeholders, never shell variables.

- **A path-consuming step** (write, `git -C`, gate run, delete) **stops** on a non-zero exit or empty output.
- **A read step** falls back (completed archive, ledger, pushed branch) **only** on exit code 3, "no worktree for that ticket". Any other non-zero exit is an error.
- **Creating** one: `python3 "${CLAUDE_PLUGIN_ROOT}/lib/ticket.py" worktree create XXXX-<slug> [--base REV] [--resume]`.

### Ticket resolution

Every flow that reads a ticket's live status obeys one **worktree-first** rule. This is the single authoritative resolution rule; the resolver flows (`commands/autopilot.md`, `context/flows/build-ticket.md` Step 1, `context/flows/write-spec-ticket.md` Step 1, `commands/gate.md`, `context/flows/deliver-ticket.md` Step 1) cite it rather than re-deriving their own.

- **When a worktree `<worktree>` exists**, that worktree's copy of `status.md` (in `<ticket-dir>`) is **authoritative**. It carries every post-claim implementation-phase state — `solution`, `implementing`, `review-ready`, `changes-requested` — because those states are branch-only (see **One commit on `main`** above).
- **For an in-flight ticket there is no root copy on `main`** — the ticket directory lives only on the feature branch until delivery. The coarse **claim** state comes from the `harness-tickets` ledger; a remote in-flight ticket owned by another dev is read from its pushed branch (`ticket read-at ticket/XXXX-<slug> XXXX-<slug> status.md`), which the ledger's `branch` field names. After delivery the ticket is archived on `main` (`done`).

So a resolver: (1) asks `ticket ticket-dir XXXX` (the worktree copy, else the delivered archive); (2) reads `status.md` there; (3) the ledger supplies the coarse `claimed`/terminal state for tickets with no local checkout.

**Worked example.** A ticket claimed and designed to `solution`:

- `main` has **no** directory for ticket 0042 — nothing about the in-flight ticket touches `main`.
- The `harness-tickets` ledger has `{"event":"claim","number":42,…}` — the coarse claim.
- `<ticket-dir>/status.md` → `status: solution` — authoritative fine status.

A resolver reads the worktree copy whenever the worktree exists; for a remote-owned ticket with no local worktree it reads the pushed branch named by the ledger's `branch` field.

### State split (multi-developer)

`main` carries only the durable product record — the squashed delivery commit (`done`, under `completed/`). The **coarse** lifecycle (`claim` / `delivered` / `cancelled` / `abandoned` / `reopened`) lives on the `harness-tickets` ledger; the **fine** implementation-phase states (`solution`, `implementing`, `review-ready`, `changes-requested`) are **branch only**, committed inside the claim-time worktree and pushed to origin, never to `main`. Because `main` never held a claim stub, the delivery `git merge --squash` sees the branch's ticket directory as a pure addition — no stale stub to reconcile — and the whole branch (code + the branch's ticket directory) collapses into one commit.

The branch `ticket/XXXX-<slug>` and worktree `<worktree>` are created at **claim time** (`/problem` Phase 1) — but only **after** the ledger claim push wins, so a renumber-on-reject leaves no orphaned branch or worktree. The worktree's lifecycle therefore spans `/problem` → `/build` → `/deliver`. `/build` **resumes** that pre-existing worktree rather than creating one.

`owner` (from `git config user.email`) is recorded on the claim's ledger line. Number claiming is git-coordinated on `harness-tickets`: a `claim` event appended to `ledger.jsonl` and pushed first-wins; a loser re-numbers against the newer ledger and retries. The `ticket.py` helper performs claims and transitions atomically (ledger append + push, then branch stub), encapsulates the squash delivery in `deliver_commit()` (squash + fold archive + commit, gated) and `deliver_publish()` (push + ledger record + cleanup) — composed by `deliver_squash()` for callers that don't need to gate between the two — and the `ticket_commit_guard` Stop hook blocks the turn if any tracked `.tickets/` file is left uncommitted — scanning the main root **and** every active worktree (discovered via `git worktree list`, anchored on `git rev-parse --git-common-dir`) — **or** if a local `harness-tickets` ledger commit is left unpushed to origin (an unpublished number reservation that would collide).

### Squash delivery

`/deliver` merges the feature branch with `git merge --squash` (not `--no-ff`), producing exactly one "completed work" commit on `main` that contains the entire branch diff — no per-worktree-commit history and no merge commit. This is the **first and only** time `main` sees the ticket. The `→ done` transition and the `completed/<slug>/` archive are folded into that **same** commit. The flow doc invokes this as two CLI subcommands so a post-merge smoke test can gate between them: `ticket.py deliver-commit` (`deliver_commit()`) mirrors the archive pattern — `git merge --squash`, then OS `mv` + `git rm -r --cached` + `git add` (never `git mv`, which is unsound against the index a squash leaves) — then one commit, printing `{pre_merge_sha, merge_commit_sha, subject}` as JSON; `ticket.py deliver-publish` (`deliver_publish()`) then pushes `main` **first** (the durable record), and only on success appends a `delivered` ledger event (idempotent by `(event, number)`, so a ledger race never blocks delivery) and removes the worktree + branch — raising and leaving both intact on a rejected push. A reopened ticket forks a fresh branch and adds a **further** squashed commit on re-delivery.

**GitHub seam (reserved):** `source` / `external_id` exist so bug reports can later enter as tickets via GitHub Issues, behind the same `ticket.py` boundary. No network path is built in this iteration.

### Committing ticket metadata

The **claim** appends a `claim` line to the `harness-tickets` ledger (pushed first-wins) and writes the `status: claimed` stub (carrying `title` / `owner` / `branch`) **on the feature branch** inside its worktree — **nothing lands on `main`**. From the claim onward the ticket directory lives on the branch: every status transition **and** every artifact write (`problem.md`, `requirements.md`, `solution.md`, spec/task files, implementation) is committed to the **branch and pushed to origin**, never to `main`. Never leave `status.md` edits sitting uncommitted between commands, and never leave a `harness-tickets` ledger commit unpushed.

After finalizing a transition, commit **only that ticket's metadata** — a scoped add, so unrelated working-tree changes are never swept in. On the branch, use the helper so the commit and the branch push are atomic:

```
python3 "${CLAUDE_PLUGIN_ROOT}/lib/ticket.py" set-status XXXX <status> --push
```

which commits only that ticket's files and pushes the current branch (setting upstream on first push). To publish other ticket writes, use `ticket publish XXXX --message "…" [--push]`.

`/deliver` folds the terminal `→ done` and the `completed/<slug>/` archive into the single squash commit (see **Squash delivery**) and appends a `delivered` ledger event. `/cancel` and `/abandon` are **main-free**: the helper appends a `cancelled`/`abandoned` ledger event, archives the ticket docs onto `harness-tickets`, and deletes the branch + worktree — no terminal commit on `main`:

```
python3 "${CLAUDE_PLUGIN_ROOT}/lib/ticket.py" cancel XXXX --push    # or: abandon
```

For `/reopen`, a fresh branch is forked from `main` HEAD and the dir is restored from its archive (`main`'s `completed/` for a delivered ticket via `git rm -r --cached` + `git add`, or `harness-tickets` for a cancelled one), committed **on the fresh branch** (not `main`) at `status: solution`, plus a `reopened` ledger event:

```
python3 "${CLAUDE_PLUGIN_ROOT}/lib/ticket.py" reopen XXXX --push
```

Rules:
- **One commit per transition.** Each command that writes `status.md` commits before it returns, and pushes the branch it lives on.
- **Scope the add** to the ticket directory — never `git add -A`. Lead-curated `_learnings.md` / `_standards.md` and unrelated edits stay out.
- `/problem` writes the design artifacts on the branch and commits+pushes them there (e.g. `chore(ticket): XXXX design (status: solution)`) — no design commit ever lands on `main`.
- Expect, for a finished ticket, exactly **one** `main` commit: the squashed delivery commit. All coordination (claim, terminal events) lives on the `harness-tickets` ledger; all design, implementation, and intermediate-status commits live on the branch (pushed) and collapse into that one delivery commit.

---

## Scoped standards

`.tickets/_standards.md` is the base layer. Optional `[[standards]]` entries in `.harness.toml` add documents for folders:

```toml
[[standards]]
path = "web"
files = [".tickets/standards/typescript.md"]
```

- A `##` section (with its subsections) is the unit: a deeper folder's section replaces the shallower one with the same heading, and new headings are appended. Headings are compared ignoring case.
- A folder document holds only an optional `#` title and `##` sections.
- Root-only, rejected elsewhere: `gates`, `policy`, `external_gates` blocks, `parallel_gate_limit`, `sarif_output`, `smoke_test_*`, `stale_threshold_days`, `language:` / `framework:` / `runtime:` keys, `## Custom Sections`, `## Commit Lint`.
- Required sections are checked against the merged result of every scope.
- Entries and documents are read from the **main checkout**, so a ticket's edits to standards prose apply only after delivery. Gate configuration keeps following the root file in the worktree.
- Gate commands are not per folder.

| Command (`python3 "${CLAUDE_PLUGIN_ROOT}/lib/standards.py"` …) | Result |
|---|---|
| `mode` | `root-only` or `scoped` |
| `resolve <files>` / `resolve --all` | writes a labelled standards file under `.harness/standards/` and prints its path |
| `discover` / `check` / `write` | `/init` support |

A non-zero exit always halts the calling flow.

## Worktrees

- **Branch naming**: `ticket/XXXX-<slug>`
- **Worktree location**: configurable — `[worktrees] dir` in `.harness.toml` (per-clone override: `.harness/local.toml`); unset, the harness reuses the one directory already holding its worktrees, else a hidden default, and ignores it through `.git/info/exclude`. Never spell the path — resolve it (below).
- **Created at claim time** (`/problem` Phase 1), only after the ledger claim push wins, so the design phase has a branch to write to and a renumber leaves no orphan. The worktree's lifecycle spans `/problem` → `/build` → `/deliver`; `/build` resumes it.
- All design artifacts **and** implementation live on the branch in the worktree. **Never commit them to `main` directly** — only the squashed delivery commit touches `main`.
- The branch is squash-merged to `main` at `/deliver`, then the worktree is removed and the branch deleted.

---

## Gate Pipeline

Three hooks enforce quality at write-time and turn-end:

| Hook              | Trigger                       | Scope                        | What it checks |
|-------------------|-------------------------------|------------------------------|----------------|
| `pre_write_guard` | Before every Write/Edit       | Per file                     | Forbidden code shapes: eval, hardcoded secrets, `shell=True`, SQL interpolation. **Blocks the write.** |
| `post_write_gate` | After every Write/Edit        | Per file                     | Lint + SAST (ruff/bandit, eslint, gofmt, rustfmt). Structured `file:line` output. |
| `stop_full_gate`  | Stop event (turn end)         | Worktree (review-ready only) | Gate-stamp check (ticket 0099): runs no tool; blocks unless the gate promoted these exact files. |

### Gate suites by language (fail-fast — first failure stops the run)

| Language   | Directory mode (worktree)             | Text mode (spec/build)                            |
|------------|---------------------------------------|---------------------------------------------------|
| Python     | lint → type_check → tests → security  | syntax → type_check → lint → tests → security     |
| TypeScript | type_check → lint → tests             | type_check → lint → tests                         |
| Go         | build → vet → tests                   | build → vet → staticcheck → tests                 |
| Rust       | check → clippy → tests                | check → clippy → tests → audit                    |

In directory mode every suite starts with `secrets`, then `frozen-net` (ticket 0093), then the language gates above, with the same fail-fast short-circuit after each.

#### Frozen net (test-harness) and the handoff

`frozen-net` checks test-harness's frozen characterization net, `<project>/.test-harness/frozen-net.txt` (absolute path and sha256 per file). It adds **no result** when no manifest applies, so a repo without one sees an unchanged payload. In the main checkout the working manifest is trusted; in a linked worktree only the manifest committed at the merge base of the branch and `refs/heads/main` (else `refs/heads/master`) is (`lib/test_harness_paths.py`). A repo that keeps a stale `main` beside the `master` it uses anchors on the stale `main`, so the gate misattributes a net frozen on `master` until `main` is deleted or updated. Codes: `FROZEN_NET_CHANGED` and `FROZEN_NET_MISSING` (a net file differs or is gone), `FROZEN_NET_MANIFEST_CHANGED` (the branch changed the manifest), `FROZEN_NET_STALE_BASE` (the net was frozen or changed on main after the branch point: commit it on main and rebase), `TOOL_ERROR` (the net could not be checked). Its policy is fixed: required, `pause_for_human`, and any `[policy]` key naming it is a config error; a failure is the policy pause halt, never repaired. Every squash in `lib/ticket.py` also refuses a branch that changes a manifest or a listed net file at the merge base or at the commit it lands on. **Trusted layout (ticket 0104).** The gate never asks the graded checkout's own git metadata where it lives: M, the graded checkout and its `HEAD` come from the server's `Trust` for the run (else `trusted_root.resolve` from the anchor), that is, from M's worktree records. A rewritten `.git` file in a listed worktree is ignored: it is graded through M's record. A directory M does not list (a pruned record, an ignored path, another clone), or one inside a submodule or nested repository of a checkout, is a `TOOL_ERROR` whenever a net could apply: M's base branch tracks a manifest, or one is near the directory. The handoff prints an "assessments skipped" notice for such a directory instead of reading its own artifacts. Weland's copies of `gates/frozen_net.py` and `lib/test_harness_paths.py` need the same change on their next drift sync.

The handoff, `python3 "${CLAUDE_PLUGIN_ROOT}/lib/test_harness_link.py" handoff <ticket-dir> <project>`, runs at Checkpoint 1 and before build Step 4 when test-harness is installed. It lists the ticket's touched files no test references, with `/test-harness:assess` and `/test-harness:run-module` suggestions, and what test-harness's `assessment/1` reports say about each. It is advisory, always exits 0 and never blocks.

#### Directory-mode test gate: full suite + baseline-delta (all four languages)

In **directory mode** the `test` gate runs the **entire** suite and fails only on
failures that are **not** already present at the merge base — the *baseline-delta*
mechanism. It runs the full suite (Python `pytest -rA`, TypeScript `jest --json`,
Go `go test -json`, Rust `cargo test`), collects stable per-test IDs
(`path::test`, `pkg.TestName`, `crate::mod::test`), and subtracts the set of tests
already failing at the merge base. That baseline is computed **once per merge-base
SHA** in a throwaway detached `git worktree` (never touching the ticket worktree)
and cached under `.harness/test-baselines/<sha>.json`. What remains gates the
ticket; pre-existing merge-base failures are reported as `baseline_excluded` lines
(informational, not failures). A previously-passing test that is **deleted** in the
worktree (`pass→removed`) is also flagged as a regression. When git is absent or the
merge base is unknown, the gate falls back to **strict full-suite** (every failure
fails — fail-closed). The `GateResult` records `mode` (`full` | `baseline-delta`)
and `baseline_excluded`, surfaced in `gate-findings.md`. Ticket 0041 shipped this
for TypeScript; the shared engine (`gates/_baseline.py`) now applies it uniformly to
Python, Go, and Rust as well, so an unrelated already-red test never blocks a
polyglot ticket in one language while being tolerated in another. When such a
delta failure is later repaired, the flow records it via
`memory(action="record", gate="test", outcome="passed", resolution=…)` so the fix
joins the failure corpus.

**Retired tests (ticket 0105).** A ticket that deletes tests on purpose (a test
replaced by a better one, a removed feature) fails with `TEST_REMOVED` until the
lead retires those ids for its branch:

```
python3 "${CLAUDE_PLUGIN_ROOT}/lib/ticket.py" retire-tests XXXX --reason "<why>" [--branch batch/<lead>] <test>...
python3 "${CLAUDE_PLUGIN_ROOT}/lib/ticket.py" retire-tests XXXX [--branch <name>] --list | --clear
```

Each `<test>` is expanded, against the merge-base baseline the gate cached for that
branch, to the concrete ids it names (Python: an id, `<id>[...]` cases, or a file
or directory; Go: `<pkg>.<Test>` and its `/…` subtests; Rust: an exact id). Only
those ids are stored, so a test deleted later still fails. The list lives in the
main checkout's `.harness/retired-tests.json` (git-ignored; the command adds
`.harness/` to `info/exclude` when needed), keyed by branch, and every change is
audited. The gate reads it only through the server's trust context, for the graded
checkout's branch; the result reports `retired_tests` (id → reason) and
`retired_unused` (retired ids present again). The gate stamp's grading hash covers
the branch's entries, so after retiring, **re-run the gate** so the stamp matches;
another branch's entries leave the stamp alone. A malformed file fails the test
gate as `TOOL_ERROR`. Retirements are read beside the graded directory's place in
the main checkout, so gate the project directory itself: a run on one of its
subdirectories sees none and fails with `TEST_REMOVED`. Delivery, `cancel` and `abandon` clear the branch's entries;
a batch delivery clears the batch branch and every member's.

`retire-tests` runs **only on the lead's instruction**, never to get a build green:
the build shows the `TEST_REMOVED` ids to the lead at the checkpoint, with why the
ticket deletes them, and the lead decides. This is not a boundary against a build
with a shell, which could run the command itself or, for example, repoint its
worktree's HEAD at another branch; the audit log records every change.

In **directory mode**, after the language suite (and the coverage and dep-audit
phases) a final **`sast`** phase runs: Semgrep across all languages plus Bandit
for Python, with severity-tiered results (HIGH → BLOCKER fails the gate;
MEDIUM/LOW → MAJOR/MINOR warnings). It reads a project-owned `.semgrep.yml` /
`bandit.ini` when present (contained within the project root) and otherwise falls
back to Semgrep's `p/default` ruleset with a floating-ruleset warning. When
neither tool is installed the phase skips cleanly and passes with a "SAST
skipped" warning. Findings are written to `gate-findings.md` under a
`# SAST — gate-findings` section in the shared bullet format. The `sast` phase is
the severity-tiered, full-directory security scan; it **complements** the per-file
Bandit run in `post_write_gate` (fast write-time feedback) rather than replacing
it.

> **Fail-fast bypass (known limitation):** because the directory suite is
> fail-fast and `sast` runs last, a failing lint/type/test gate short-circuits
> the run before `sast` executes. Fix earlier-phase failures to surface SAST
> findings. Pin `.semgrep.yml` to avoid `p/default` rule churn.

### Hook ↔ MCP gate command parity

The per-write hook and the MCP gate must enforce the **same** commands per
language, or the same code gets inconsistent signals. The per-language
commands are documented below and locked by a drift test
(`tests/test_0052_hook_gate_drift.py`), which parses this table and asserts the
documented commands still match the hook and gate source. Update this table and
the source together; the drift test fails if they diverge.

| Language   | Per-write hook (`post_write_gate`) | MCP gate (`gates/`)                              |
|------------|------------------------------------|--------------------------------------------------|
| Python     | `ruff check`, `bandit -ll`         | `ruff`, `mypy`, `bandit`, `pytest`               |
| JS/TS      | `npx --no-install eslint`          | `eslint`, `tsc --noEmit`                         |
| Go         | `gofmt -l`                         | `go vet`, `go test -race -v ./...`               |
| Rust       | `rustfmt --check`                  | `cargo check`, `cargo clippy`, `cargo test`      |

The Stop hook (`stop_full_gate`) runs no gate tool: it checks the gate stamp
the MCP gate wrote (see "Gate stamps" below), so it can never disagree with the
gate. The per-write hook resolves `eslint` through `npx --no-install` from the
written file's project root (nearest `package.json`), so project-local eslint
installs actually lint on write.

### Parallel gate execution (`parallel_gate_limit`)

In **directory mode** the language gates run through a dependency-aware scheduler
(`gates/scheduler.py`). Independent gates run concurrently on a thread pool while a
gate with a declared prerequisite waits for it to pass — per language,
`gates/gate_graph.py` declares `test` depends on `type_check` (Python/TypeScript),
`build` (Go) or `check` (Rust); every other gate is independent. Result ordering is
always the language's declared order, so `gate-findings.md` is unchanged.

- **Opt-in, per project.** Add a `parallel_gate_limit = N` line to the `[gates]`
  block of `.tickets/_standards.md` (the same block that holds command overrides).
  `N` is the max gates in flight at once. Absent the key, the suite stays
  **sequential** (identical to the pre-0036 fail-fast loop) — parallelism does not
  turn on until the lead sets a limit. `parallel_gate_limit = 1` is explicitly
  sequential; a malformed value fails closed with a `CONFIG_ERROR` finding.
- **Prerequisite failure skips dependents.** If `type_check` fails, `test` is
  recorded as a `SKIPPED` result (not silently passed).
- **`fail_fast` semantics.** Under fail-fast a gate failure stops *new* gate
  submissions; gates already in flight run to completion and their results are
  captured. At `parallel_gate_limit = 1` this reproduces the old early-return exactly.
- **Per-gate logs, written on completion (caveat).** When a log directory is
  supplied, each gate's rendered result is written to `<log_dir>/<gate>.log` once the
  gate finishes — not streamed incrementally. A gate process killed mid-run (e.g.
  SIGKILL) therefore leaves no log for itself, but its peers' logs are intact. The
  gate name is validated as a safe single path component before the path is built.

---

### Parallel test gate (`test_workers`, ticket 0095)

`test_workers` in `.harness.toml` (a top-level key, above any table) runs the directory-mode Python test gate across pytest-xdist workers: `"auto"` (one per core) or a positive integer. Unset (the default), the gate runs serially exactly as before. The merge-base baseline runs in the same mode and keeps its own cache (`<sha>-xdist-<n>.json`), so serial and parallel results are never compared. A timed-out or interrupted run kills every worker. No other gate (red gate, coverage, flaky detection, text mode, other languages) is affected.

- **Missing plugin**: with the key set and pytest-xdist not installed in the gate interpreter, `gate_run_on_dir` returns a `CONFIG_ERROR` config payload before any gate runs. Install pytest-xdist (it is in `requirements.txt`; the launcher installs it non-fatally) or unset the key.
- **Parallel safety**: tests that share state (files, ports, environment, a common git repo) can fail only in parallel; pin a smaller number or unset the key.
- **Test ids**: when the collected test ids differ between workers (e.g. parametrizing over a `set`), xdist aborts collection, no per-test lines print, and the gate falls back to strict exit-code mode.
- **Overrides**: a `[gates]` python `test` override replaces the whole command, so `test_workers` is ignored (and no xdist check runs).

### Trusted grading configuration (ticket 0098)

`gate_run_on_dir` never reads grading configuration from the tree it grades.
`lib/trusted_root.py` defines:

- **R**, the anchor: `$CLAUDE_PROJECT_DIR`, else the server's working
  directory at startup. `project_root` and `directory` cannot change it.
- **M**, R's main checkout: the parent of R's git common directory (R's own
  top level in a bare repository or a submodule).
- **T**, the trusted directory for a graded `directory`: its counterpart under
  M at the same offset, found through `git -C M worktree list`, never through
  the worktree's own `.git` file. A directory outside git maps to itself. A
  directory in git outside M runs with T = itself, but `promotion` blocks with
  "untrusted configuration". A directory under M's worktree root that no
  listed worktree holds (a pruned record), or whose T would land inside
  another worktree, is a `CONFIG_ERROR`.

Read from T only: `.tickets/_standards.md` (`[gates]` overrides,
`parallel_gate_limit`, `[external_gates]`, `[policy]`, `sarif_output`),
`.tickets/_thresholds.yaml`, `.harness.toml` and `harness.config.json`. A T
that does not exist means defaults. Outputs stay in `directory`: the coverage
sidecar (via `directory/.tickets/.active`) and `.harness/results.sarif`. The
test baseline's merge base comes from the worktree's `HEAD` as M records it;
the baseline worktree is added from M, and the cache lives under
`<M's git common dir>/harness/test-baselines/<record>/<language>/<run dir>/`.

A ticket that changes its own `_standards.md` (adding a gate override, say)
is graded by M's copy until the change reaches M. Known limit: a session
started inside a ticket worktree makes that worktree R, so its `.git` file is
trusted; start sessions in the main checkout.

### Gate stamps (ticket 0099)

An `"auto"` `gate_run_on_dir` run in git digests the graded checkout before and
after the run (`lib/gate_stamp.py`). When the two match and no gate was skipped
by `changed_files`, it records a **stamp**: the digest, a hash of T's grading
files (`.tickets/_standards.md`, `.tickets/_thresholds.yaml`, `.harness.toml`),
`promotion.outcome`, the blocking gates and the time. The grading hash is the
one the run started with; if the grading files change during the run, nothing
is stamped. Stamps live under
`<git common dir>/harness/gate-stamps/`, outside every graded tree, keyed by
the checkout's top level and the directory's offset. If files changed during
the run, or the write fails, the payload carries `stamp_write_failed` instead.

- **Engine version (ticket 0104).** Each stamp records `engine`, the
  `version` in `.claude-plugin/plugin.json`. A stamp without a valid
  three-part version, or older than `gate_stamp.MIN_STAMP_ENGINE`, fails the
  check. The minimum is raised, with the version, only when a gate fix must
  void earlier verdicts; the version of the code doing the check plays no part,
  so the server, the hook and delivery agree. After such an upgrade, restart
  the MCP server and re-run the gate. Weland's copy of `gate_stamp.py` needs its
  own `plugin.json` path on its next drift sync.
- **Trusted reads (ticket 0104).** The server, the Stop hook and delivery
  compute the digest, `git status` and the stamp location inside
  `gate_stamp.pinned_for(trust)`: git runs against the worktree's record
  (`<common>/worktrees/<record>`) and its recorded path, never through the
  checkout's `.git` file. Delivery also takes the checkout's `HEAD` from that
  record.

- **Digest.** The git tree id of the checkout's staged, unstaged and
  untracked-not-ignored files, minus anything under `.tickets/` or `.harness/`
  and any `gate-findings.md` (gate outputs), built in a temporary index seeded
  from a copy of the real one. Two checkouts with the same files have the same
  digest. Each digest writes loose blobs for changed files; `git gc` prunes them.
- **By-products.** During a run, Python gate subprocesses and coverage runs send
  `COVERAGE_FILE`, `PYTHONPYCACHEPREFIX`, ruff and mypy caches, and nyc/c8 temp
  and report directories to a per-run directory under
  `<git common dir>/harness/gate-runs/`, removed afterwards, so a project that
  does not ignore them still stamps.
- **Stop hook.** `stop_full_gate` finds its project without git (the nearest
  directory with `.tickets/` or `.harness.toml`, else the nearest `.git`
  ancestor's single child with `.tickets/`). Candidates come from
  `git worktree list`: a `ticket/<slug>` worktree whose status (read through
  the backend's `status_dir`) is `review-ready`, and a `batch/<lead>` worktree
  with a review-ready member in `<batch project>/.harness/batch-members`,
  gated once in place of its members (no manifest blocks). The main project's
  `.tickets/.active` may narrow gating to one slug or `batch-<lead>`. Each
  candidate needs a `promote` stamp matching its current digest and grading
  hash, and no net-new unexplained suppression. The block names the digests and
  the `gate_run_on_dir` call to run.
- **Release.** Each Stop hook (`stop_full_gate`, `ticket_commit_guard`)
  remembers the hash of its last block message per session under
  `<git common dir>/harness/stop-hooks/` (pruned after 7 days). The same
  message again is released with a notice; anything else blocks; a passing run
  forgets. Without a `session_id` every block blocks.
- **Delivery.** `deliver-commit` and `deliver-batch` refuse unless the
  delivered worktree is clean outside `.tickets/`, `.harness/` and
  `gate-findings.md` (a staged rename counts both paths), its `HEAD` is the
  delivered tip, the tip contains the commit it is delivered onto, and its
  project directory holds a matching `promote` stamp. Files marked
  assume-unchanged or skip-worktree cannot be digested, so they never stamp. `ticket preflight deliver` reports the same. A rebase therefore needs
  a fresh gate run.

Limits: a stamp is a plain file, so anything with a shell can forge one; it
records what the gate saw and is not a signature. The hook computes T from the
main checkout, so a server anchored elsewhere (a session started inside a
worktree) writes stamps the hook reads as "changed grading files".

### Data-driven promotion policy (ticket 0074)

`gates/policy.py` centralizes "which gates block delivery, and what happens
when one fails" into one declarative table plus one pure evaluator, replacing
the assumption — implicit in `commands/gate.md` and `build-ticket.md`'s
repair loop — that every gate is required and any failure blocks.

- **Config surface.** A `[policy]` sub-block inside the existing fenced
  `[gates]` region of `_standards.md`, demarcated by a `[policy]` marker line
  (`gates/config.py`'s `extract_policy_block` — text extraction only):
  ```
  ```gates
  [policy]
  python.security.on_block = "pause_for_human"
  python.lint.required = false
  python.test.depends_on = "python.type_check"
  ```
  ```
  Each key is `<language>.<gate>.<field>` or `global.<gate>.<field>` — a bare,
  undotted gate name is rejected (`CONFIG_ERROR`), since a shared namespace
  can't honestly address both per-language gates and the few gates
  (`commit_lint`) that run once, independent of language. No `[policy]` block
  reproduces today's exact behavior: every known gate `required=True,
  on_block="fail"`.
- **`evaluate_promotion(language_results, global_results, policy) ->
  PromotionVerdict`** is pure (no I/O, no subprocess). `outcome` is
  `"promote"` / `"block"` / `"pause_for_human"` — the worst severity across
  all required gates. `reasons` always lists every evaluated gate's verdict,
  full picture, never suppressed. `blocking_gates` omits a failed gate when a
  gate it `depends_on` also failed (presumed a downstream symptom).
- **Callers**: the server calls `evaluate_promotion` and returns the verdict
  as `promotion` on every `gate_run_on_dir` payload (ticket 0098);
  `commands/gate.md` Step 6 and `build-ticket.md` Step 4f/7a and the pause
  halt read `promotion.*` and never recompute it. A payload without
  `promotion` counts as `block`. `deliver-ticket.md`'s `commit_lint`
  evaluation, run from the main checkout, still calls it directly.
- **Unlisted gates block (ticket 0098).** A failed result whose key the table
  does not list (an external gate, say) is treated as required with
  `on_block = "fail"`. A gate a `changed_files` run skipped blocks too: the run
  did not grade it. Payloads that carry no verdict (an error, an unsupported
  stack, a `CONFIG_ERROR`) have outcome `block`.
- **Policy-aware fail-fast (ticket 0098).** In a `fail_fast` run only a
  blocking failure stops the run; a `warn` or `required = false` failure lets
  the remaining gates, coverage included, run. A gate skipped because its
  prerequisite failed still counts as failed, so `warn` on a prerequisite
  (`type_check`, `build`, `check`) does not let its dependents pass.
- **Policy pause halt.** On `outcome="pause_for_human"`, the calling flow
  records `memory(..., outcome="escalated", attempt=0)`, prints the same
  lead-facing options framing `autopilot-ticket.md` **Step A** ("Repair
  exhaustion") already uses, and leaves `status.md` untouched — a flow-level
  halt, not a status transition. It never invokes `repair-escalation.md`'s
  diagnostic subagent (no critic report or repair history exists to diagnose
  on a first-failure pause), and never routes through Step B ("Auto-deliver"),
  which has no lead checkpoint.

---

### Identity-stamped audit log (ticket 0075)

`audit.py` appends one JSON line to `.harness/audit.log` (gitignored — a
local accountability aid, not a committed record) for every lead-confirmed
decision, naming who made the call: `git config user.name` -> `$USER` ->
`getpass.getuser()` -> `"unknown"` (fail-open — a logging failure must never
look like the real operation failed). Call sites are the exact step each
decision resolves, not where a status merely transitions:

| `action` | Call site |
|---|---|
| `deliver` | `deliver-ticket.md` Step 4c, after a successful publish |
| `rollback` | `rollback/SKILL.md` Step 11, only on the branch that commits a revert |
| `resolve-pause` | `build-ticket.md` Step 7b (resumed `changes-requested`) or `review/SKILL.md`'s approved branch |
| `confirm-scope-drift` | `autopilot-ticket.md` Step B's refine-touched confirmation |
| `cancel` / `abandon` / `reopen` | `commands/cancel.md`/`abandon.md`/`reopen.md`, after the lead-confirmed helper transaction |

Setting `changes-requested` (`build-ticket.md` Step 7d, `autopilot-ticket.md`
Step A) never logs — that's a machine escalation, not a human decision.
`commands/ticket-status.md XXXX` shows a ticket's entries as a trailing
`### Audit` section.

---

### Local context packages (ticket 0076)

`context_rank.py` assembles a ranked snippet pack from `rg -Fn` hits —
keyword overlap between `query` (a ticket's `problem.md` text) and matched
lines, weighted by how many distinct query terms co-occur per file. No
indexing daemon; search-and-rank at request time only.

- **Pure core.** `gather_context`/`describe_environment` never raise or log;
  absent `rg` yields an empty pack, absent `ast-grep` degrades to
  keyword-only ranking. The caller (`commands/problem.md`, `build-ticket.md`
  Step 1) logs `describe_environment()`'s message itself.
- **Cache.** `get_or_generate_pack` writes `.harness/context/<ticket>.md`
  (gitignored), keyed by a hash of `(query, git rev-parse HEAD, git status
  --porcelain)` — an uncommitted repair-round edit invalidates a same-`HEAD`
  cache, so a resumed build never reads a stale pack.
- **Timing.** `/problem` generates the pack right after Phase 2 writes
  `problem.md` (the query source doesn't exist before then); `/build`
  generates it in Step 1, right after resolving `problem.md`'s path.

---

### Pluggable external gates — SARIF-in (ticket 0077)

`[external_gates]`, a sub-block inside the same fenced `[gates]` region as
command overrides and `[policy]`, lets `_standards.md` declare an
already-installed subprocess whose stdout is SARIF 2.1.0 as a gate — no new
`gates/*.py` module required:

```
```gates
[external_gates]
snyk = { command = "snyk test --sarif", scope = "*.py,*.ts", timeout = 120 }
```
```

- **Parsed fail-closed** by `gates/config.py`'s `load_external_gates`,
  reusing the existing argv hardening (`_FORBIDDEN_ARG0_CHARS`/`_MAX_ARGS`)
  and `gates/_scope.py`'s pattern compiler for `scope`. A `name` colliding
  with any built-in gate (any language, or `secrets`/`coverage`/
  `dep-audit`/`sast`/`commit_lint`) or another `[external_gates]` entry is
  a `CONFIG_ERROR`, matching a malformed `[gates]` override exactly —
  parsed in `server.py`'s pre-loop `ConfigError` handler, not inside
  `run_suite_on_dir`, so it never inherits that function's own
  degrade-to-warning exception handling.
- **Scheduled** by appending each matched result sequentially in
  `run_suite_on_dir`, alongside coverage/dep-audit/sast — never through the
  `GateSpec`/scheduler path. `timeout_seconds` is its own field (default
  60s), not composed into `GateTimeoutConfig`'s closed `GateType`-keyed
  fields. A scope-unrestricted gate re-runs once per detected language,
  matching the existing secrets/coverage precedent.
- **SARIF ingestion** (`gates/external.py`) mirrors `sarif_output.py`'s
  emission-side path containment: an ingested `physicalLocation` escaping
  the gated directory becomes `file=None`, never passed through raw. A
  `results` array over `MAX_SARIF_RESULTS` (500), or invalid/absent SARIF,
  is `TOOL_ERROR` — a non-zero exit alone is never sufficient, since many
  scanners exit non-zero because they found something.

---

## Gate/Repair Loop

When a gate fails in `/build`:

1. Note `gate` name and `errors` array (each with `file`, `line`, `column`, `code`, `message`).
2. Call `memory(action="retrieve", ...)` — similar past failures often reveal the root cause.
3. Fix the specific `file:line` locations using the structured error data.
4. Re-run the gate. Repeat up to `MAX_REPAIR_ATTEMPTS` (default 3).
5. On success, call `memory(action="record", ...)` to store the fix for future sessions.

In spec/build (standalone) mode, `repair_run` applies a unified diff server-side — only the diff and results travel through context.

---

## Memory Contract

Two independent memory layers, no overlap:

| Layer | Audience | Written by | Read by | Purpose |
|---|---|---|---|---|
| `.harness/memory.db` | Machine only (opaque) | `memory(action="record", ...)` after each gate cycle (threading `target_file`) | `memory(action="retrieve", ...)` before each repair attempt **and** `memory(action="gotchas", ...)` before generation | BM25-searchable failure trail. |
| `.tickets/_learnings.md` | Lead-curated | `/deliver` and `/harvest-learnings` (append-only, after lead approval) | Loaded at `/problem` and `/build` | Human-curated must-fix patterns. |
| `.tickets/_standards.md` | Lead only | The lead, by hand | Loaded at `/problem` and `/build` | Project engineering standards. |

`/deliver` and `/harvest-learnings` **append** candidate learnings to `_learnings.md`, but only after the lead accepts them and only via a template-field-only write path (`date | gate | ticket | pattern`) — never raw extracted text, and never overwriting existing content. `/init` creates both files as stubs.

**`memory.db` is consulted in two directions** — reactive and proactive:

- **Reactive** (`action="retrieve"`): keyed on the failing gate's **error text**, fired *inside* the repair loop after a gate fails. Surfaces BM25-similar past failures (and their `resolution`) to guide the fix. Unchanged.
- **Proactive** (`action="gotchas"`): keyed on the spec's **domain signals** — `target_file` + `description` + `language` — fired *before* generation, so the first attempt pre-empts known area-local failure modes. Returns only `outcome='passed'` (resolved) records, fenced to the language's gates, ranked by area proximity (exact `target_file`, then same directory) with a BM25 tiebreaker over the description, each carrying its stored `resolution` (the known fix). Returns an empty block when nothing is relevant. This is why `record` now threads `target_file`: without it a record is retrievable only by the reactive error-keyed path.

Both directions read the same opaque trail; neither ever writes to the lead-curated `_learnings.md` / `_standards.md`.

---

## Tech Stack Advisor

An optional sub-procedure that fires in `/problem` between Phase 3 (Requirements) and Phase 4 (Solution) when a new application, microservice, or UI component is detected. It is not triggered in `/build` or `/autopilot`.

**Trigger condition:** High-confidence new-artifact detection requires BOTH a keyword signal (`new`, `create`, `build`, `scaffold`, `greenfield` in the request) AND a manifest-absent signal (none of `pyproject.toml`, `package.json`, `Cargo.toml`, `go.mod` at the project root). Either signal alone yields `feature-addition` classification and the advisor is skipped.

**Skip conditions:**
- `--no-stack-check` passed in the `/problem` invocation — advisor is bypassed entirely.
- `requirements.md` already contains a populated `## Tech Stack` section — advisor is bypassed; the existing stack is used as-is.

**`## Tech Stack` contract:** Once the advisor (or the lead manually) writes a `## Tech Stack` section into `requirements.md`, `/build` and `/autopilot` read and honor it without re-prompting the lead on subsequent runs.

**Rejection termination:** If the lead rejects the proposal twice without specifying an alternative (or provides two invalid responses, or one of each), the advisor writes the following placeholder and exits without blocking Phase 4:
```
<!-- stack not specified — fill in before /build -->
```

The full interaction protocol is in `context/flows/stack-advisor.md`.

---

## Artifact Constraints

| Artifact          | Hard limit |
|-------------------|------------|
| `problem.md`      | 40 lines   |
| `requirements.md` | 60 lines   |
| `solution.md`     | 80 lines   |

Use bullet points, not prose. Omit sections that don't apply.

---

## Review Loop

A ticket is ready only when the latest review is not blocking and covers the
current content. `lib/review_loop.py` owns that rule and its records; **flows do
what it says** and never decide readiness themselves. There is no fixed number of
reviews: review and repair continue until blockers and majors are resolved, and
one more review happens after the last fix, including a fix to minors only.

`review` below means `python3 "${CLAUDE_PLUGIN_ROOT}/lib/review_loop.py"`. `<loop>`
is `design` (the three design documents), `code` (committed changes outside ticket
directories plus the design documents), or `batch` (the same for a batch branch,
plus every member's documents and the member list; `<id>` is the lead member).

### One pass

1. Commit your work, resolve the active panels (`lib/panel_detect.py`), then run
   `review next <id> --loop <loop> --panels <A,B,...>` (`batch` also takes
   `--members <slug,slug,...>`). It prints JSON: `action`, `cause`, `content`,
   `open`, and for a review `token`, `panels`, `scope`, `brief`, `round`.
2. Do what `action` says (table below).
3. For `review`: spawn the critic(s) for exactly the token's `panels`, each panel
   in one critic only. Give each the printed `brief` verbatim (it carries the open
   findings under their ids) and the `scope`: `full` reviews the whole change with
   no `Mode: incremental` marker; `since` reviews the changes from `scope.base`,
   and its brief already carries `Mode: incremental` and the diff.
4. Save each report **verbatim**, one file per critic, in a fresh `mktemp -d`
   directory outside every checkout, then run
   `review record <id> --loop <loop> <token> <report files...>`. Do not edit the
   code or the documents between `next` and `record`, and never rewrite a report:
   a rejected record (exit 4) is fixed by re-spawning that critic and recording
   its new report, or by running `next` again when the content changed. `record`
   prints the fixed, persisted, new, and returned ids; announce them in one line
   as "Round N: F fixed, P persisted, N new BLOCKER/MAJOR."
5. Go back to step 1 until `next` says `ready` or you stop.

Any other non-zero exit **halts** the flow: show stderr and stop.

| Action | Interactive | Autopilot |
|--------|-------------|-----------|
| `commit-first` | Commit only files the flow itself changed; otherwise ask | Same; otherwise stop |
| `review` | Spawn critics for the token's panels and scope | Same |
| `repair` | Fix every open BLOCKER/MAJOR, commit | Same for code and batch; design bails |
| `ready` | Present; do not auto-fix MINOR/OBS | Continue |
| `escalate` | Show `cause`; offer grant, accept, or stop (code: `changes-requested`; design: stays unapproved) | Code/batch with cause `recurrence` or `cap`: one grant, diagnosis, then rewrite if still blocking, then stop. Other causes: stop. Design: bail |

`MAX_REPAIR_ATTEMPTS` bounds gate repair only, never reviews.

- **grant** — `review grant <id> --loop <loop> --by lead` resets the counts and
  carries on. Autopilot uses `--by auto`, which the helper allows once per code or
  batch loop and only for a recurrence or a cap. Autopilot never accepts.
- **accept** — only the lead: `review accept <id> --loop <loop> <content-id>` takes
  the current content as it is and retires the open findings.
- **peek** — `review next <id> --loop <loop> --peek` reports the action without
  writing anything.

`escalate` causes: `recurrence` (a resolved finding returned), `cap`
(`[review] max_rounds` in the committed `.harness.toml`, default 6, minimum 2,
rounds without a clean one), `rejected` (two rejected records since the last
round), `unchanged` (two repairs that changed nothing).

A clean merge or rebase of the base keeps a reviewed change `ready`; a conflict or
a moved block does not. `ticket approve` refuses unless the design loop is
`ready`; `ticket deliver-commit` and batch delivery refuse unless the branch being
delivered is. A ticket with no record refuses until the lead accepts it once.

Records (`review-record.json`, `review-batch.json`) are written by the helper
only, which also commits or publishes them; never edit them. They catch an omitted
review, not a deceitful agent: anything with a shell can forge one. Rejected
reports are kept under `.harness/review/`.

## Multi-Agent Critique

The critic subagent (`critic`) is read-only. It loads expert panels by file scope — or, when its brief carries a `Panels:` field, exactly the panels that field names (`context/critic-brief.md` Step 1) — and produces structured BLOCKER / MAJOR / MINOR / OBS findings with `file:line` references — the same 4-tier vocabulary the `critique` and `review` skills use, ensuring one severity model across every review path in the harness.

The critic runs **automatically at both SDLC checkpoints**:

- **Pre-build / design phase**: `/problem` Phase 5 resolves the active panels itself (`panel_detect.py --design`), then spawns the critic with `Phase: design` and a `Panels:` field against the three design artifacts. With fewer than 2 active non-Core panels that is one agent carrying the whole list; with 2 or more it is one agent per panel, spawned in parallel. Every report is verified for presence and panel scope — announced and findings-evidenced — before it is recorded. A fan-out is one round, however many agents it spawns. `/replan`, `/refine`, and autopilot spec remediation send their edits through the same design loop.
- **Post-build / code phase**: `/build` Step 7 runs the code loop ("Review Loop" above) against the worktree, using `problem.md` / `requirements.md` / `solution.md` as the ticket baseline. BLOCKER **and** MAJOR findings are must-fix: `/build` repairs them and reviews again until the helper says `ready`. Only an `escalate` consults the lead. MINOR / OBS findings are never auto-fixed — they are listed for the lead. The manual `/review` skill is the conversational re-review path.

Optional manual review paths after the post-build critic:

- `/review XXXX` — same panel-aware machinery as the critic's `Phase: code` mode, but **interactive** (findings stream in the conversation, lead can ask follow-up questions). Use to re-review after fixing BLOCKERs, drive the review conversationally, or review a ticket whose `/build` happened in a previous session.
- `/critique <files>` — comprehensive on-demand panel critique against arbitrary files, code or design artifacts. Free-form scope; not tied to a ticket.

### Severity tiers

Canonical 4-tier vocabulary, worded to be usable verbatim by design review, code review, and standalone diff critique — the same tiers `critique`, `review`, and the critic subagent all apply:

- **BLOCKER** — serious design problem likely to cause bugs, maintenance failure, or security issues. Blocks the next checkpoint (design approval or merge).
- **MAJOR** — clear violation of a principle with meaningful consequences. Fix now, or open a new ticket if the effort is large.
- **MINOR** — improvement opportunity. Fix if the code is being touched anyway; otherwise logged.
- **OBS** — observation worth noting. May reflect a legitimate tradeoff. Logged only.

Must-fix vs. optional differs by review path:

- **`/build` post-build critic** — BLOCKER **and** MAJOR are must-fix (Step 7); `changes-requested` fires when the lead stops at an `escalate` or autopilot cannot clear one. MINOR / OBS are optional — listed for the lead, never auto-fixed.
- **`review` skill (interactive)** — `changes-requested` fires on BLOCKER findings; MAJOR / MINOR / OBS appear in the report for the lead to decide on.

### Critic findings file (`critic-findings.md`)

The post-build critic's report is not only displayed — it is **persisted** to a
per-ticket `critic-findings.md`, the durable sibling of `gate-findings.md`, at
`<ticket-dir>/critic-findings.md`.

- **Append-only, per-round sections.** Every recorded round of the code loop
  (`build-ticket.md` Step 7) appends its structured report to the file, each
  section headed by its round number and date (e.g. `## Round 2 — 2026-07-06`).
  `repair-escalation.md` appends the diagnostic subagent's output (root cause,
  fix strategy, target locations) as its own section. Nothing is ever rewritten
  or truncated in place — the file is the run's durable critic history. It is
  never read back as state: readiness comes only from the review loop's record.
- **Committed on the branch with each round.** Each append is committed inside the
  worktree alongside the repair commit for that round; it never touches `main`
  until the delivery squash archives it with the rest of the ticket.
- **Consumed downstream.** `/deliver` Step 5 scans it (alongside `gate-findings.md`)
  for candidate learnings; the `review` and `debug` skills read it when present and
  cite prior rounds instead of re-deriving them.
- The machine-readable counterpart is `.harness/memory.db`: escalated repair loops
  and escalation diagnoses are also recorded via `memory(action="record", ...)`
  under gate `"critic"` (diagnosis) or outcome `"escalated"` (exhausted loop), so
  BM25 retrieval can warn a future repair away from an approach that already failed.

**Canonical persistence pattern.** Every call site that writes to this file — a
critic round (`## Round N — <date>`) or an escalation diagnosis
(`### Escalation diagnosis — <date>`, level-3 — see `repair-escalation.md` Phase 1
for why) — follows the same two-step mechanics:
append the content as a new section headed by `<section-heading>`, then commit
it on the branch with a scoped add, never touching `main`:

```
python3 "${CLAUDE_PLUGIN_ROOT}/lib/ticket.py" publish XXXX --message "<commit-message>"
```

A call site states only what varies — its `<section-heading>` and
`<commit-message>` — and points back here for the append/commit mechanics
rather than restating them. Body-content shape (the diagnosis's three-field
Root cause / Fix strategy / Target locations vs. a critic round's verbatim
structured report) is covered by the prose above, not by this template.

### Incremental critic rounds (ticket 0067)

A `full` scope — the first review, every design review, and any review after a
design document changed or the reviewed commit stopped being an ancestor — reads
the whole worktree (or all three artifacts). *Artifact* scope is what is full
here; *panel assignment* still comes from the token.

A `since` scope gets an **incremental brief** from the helper
(`gates/incremental_scope.format_open_findings`): `Mode: incremental`, the open
findings under their ids, and the diff since the last reviewed commit (never a
diff against `main`). Panel loading and *new*-finding evaluation scope to the
diff's touched files. Two things never shrink to the diff:

- **Prior-finding re-verification is never diff-scoped.** The critic reads each
  open finding's actual current location, whether or not that file is in the
  diff, and marks it `Still:` or `Resolved:`.
- **The weakened/deleted-tests check (Step 2.5) stays active**, scoped to the
  diff's touched test files, with Read access to `solution.md`'s Test Plan.

---

## Craft Polish Pass

After functional acceptance — the critic's BLOCKER/MAJOR must-fix loop has cleared (or there were none) — `/build` runs a **craft polish pass** (`build-ticket.md` Step 7b.5). It is **ticket-mode only**: spec/standalone mode has no critic loop and is out of scope. It improves craft (naming, decomposition, restraint, load-bearing comments) **without changing behaviour**, and enforces that mechanically.

- **The `craft` subagent** (`agents/craft.md`) is read-only-reasoning, modeled on the critic (asymmetric exposure — no implementer reasoning framing). It emits structured JSON — `reasoning`, `improvements[]` (`{category, location_hint, rationale}`), `polished_implementation`, `polished_tests` — where every improvement falls into exactly one of a bounded nine-value taxonomy (`rename | extract | inline | comment | delete | simplify | error_handling | consistency | restraint`) and cites a specific identifier or line. It never proposes behaviour changes: **behaviour must not change.**
- **Gate-lock (behaviour preservation).** Before the loop, the pass pins the pre-polish HEAD SHA and the pre-polish test files. Each round: spawn the subagent, apply its output, then (a) re-run `gate_run_on_dir(worktree, "auto", project_root)` — reverting the round on any new failure or 0041 baseline regression — and (b) run the **pinned pre-polish tests** against the polished implementation (the `CRAFT_REQUIRE_TEST_SURVIVAL` anti-cheat guard) — reverting the round if any pinned test fails. This blocks the polisher from weakening a test to pass the gate, which the critic already treats as a BLOCKER. Reuses the existing gate machinery — no new gate runner.
- **Per-round commits.** Each accepted round is its own commit (`polish: craft round N`), so the lead sees craft changes as a distinct, revertable slice in the Step 7c diff, never entangled with the functional implementation.
- **Config.** `CRAFT_MAX_ITERATIONS` (default 3; `0` disables the pass — worktree returned unchanged) and optional `CRAFT_REQUIRE_TEST_SURVIVAL` (default true) live in `.harness/config.py`, declared alongside `MAX_REPAIR_ATTEMPTS`.
- **Terminal statuses.** The loop ends with `final_status` = `converged` (subagent returned empty `improvements`), `max_iterations_reached` (hit `CRAFT_MAX_ITERATIONS` still proposing), or `disabled` (`CRAFT_MAX_ITERATIONS == 0`).
- **Report.** A `CraftPolishReport` (`iterations_run`, `improvements_applied[]`, `improvements_rejected[]`, `final_status`) is written to `.harness/craft/<ticket>.json` — the transient, git-ignored sibling of `.harness/results/` and `.harness/critiques/`. The `craft.*` instrumentation is emitted as deterministic status lines (`started` / `iteration` / `improvement_applied` / `improvement_rejected` / `completed`), not an event bus.

---

## Progress checklist

Every multi-stage flow (one that runs more than one named stage before returning to the lead) shows its progress as a live checklist so the lead can always see where the run is. The mechanism is **instruction-based** — there is no hook that injects it; reliability comes from making it the flow's first action.

Convention:

- **First action.** Before executing the flow's first step, call `TodoWrite` to create a checklist with exactly one item per stage the flow declares in its own "Progress checklist" block (the labels after the `<!-- progress-checklist -->` sentinel).
- **One `in_progress`.** Mark a stage `in_progress` when you start it and `completed` when you finish it. Keep exactly one item `in_progress` at a time.
- **Short labels.** Use the flow's declared labels verbatim — they are kept to a few words so they survive UI truncation. Do not paraphrase or expand them.
- **True state on early exit.** If the flow stops early (escalation, a blocking question, an error), leave the checklist reflecting the true state — the stage that was running stays `in_progress`, later stages stay pending. Never mark `completed` work that did not finish.
- **One list per run.** A flow entered as a **sub-flow** under a parent flow does **not** create its own checklist. The parent already declared the full run's stages and created the list; the sub-flow adopts that existing list and advances the stages it owns. Concretely, `build-ticket.md` and `deliver-ticket.md` run as sub-flows under `/autopilot` — under autopilot they advance the autopilot run's checklist rather than creating a second one. The observable trigger is simply whether a checklist already exists for this run.

Each multi-stage flow carries its own "Progress checklist" block at the top (before its first step), opening with the `<!-- progress-checklist -->` sentinel, declaring its stage labels, and pointing back to this convention. Labels shared across flows are byte-identical so a sub-flow's stages line up with the parent's.
