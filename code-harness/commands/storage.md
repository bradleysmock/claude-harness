Choose or change where tickets are stored (`/storage`).

> `ticket <verb>` means `python3 "${CLAUDE_PLUGIN_ROOT}/lib/ticket.py" <verb>`: see "Ticket storage" in `${CLAUDE_PLUGIN_ROOT}/context/harness-reference.md`.

| Mode | Ticket files | Shared with the team |
|---|---|---|
| `committed` (default) | tracked, delivered with the code | yes |
| `local` | untracked, in this clone only | no: documents never leave the machine; titles, slugs, and lead-approved learnings still do |
| `github` | one issue per ticket; a gitignored cache here | yes: through the issues, and control records on `harness-tickets` |

A project with no `[tickets]` setting whose ignore rules cover `.tickets/`, with nothing under it tracked, is `local` without a migration: ticket files sit under `.tickets/local/` in the main project dir, and stay there.

Run every command from the main project root. Always show its full output to the lead, including every colliding or refused ticket.

## Migrate the project

1. Dry run (changes nothing): `ticket migrate-storage --to <mode>`. Show the plan, the refusals, and the warnings, then ask the lead to confirm.
2. Apply: `ticket migrate-storage --to <mode> --apply`. Leaving `local` also needs `--confirm`, after the lead accepts that other clones' local tickets are not copied.
3. A refusal for duplicate numbers: show them, and only if the lead agrees add `--leave-colliding`, which sets them aside in a read-only local archive. Numbers are never renumbered.
4. Tell the lead every clone needs this harness version, and to `git pull`.

It refuses while any ticket is in flight, with uncommitted or unrecognized files, or when `main` differs from its remote. Re-running after an interruption resumes it.

- **Another clone's local tickets**, once the project is `committed`: `ticket migrate-storage --to committed --import-local --apply` in that clone.
- **A lost or abandoned run** (its marker blocks everyone): `ticket migrate-storage --recover` shows what would happen and what the lost clone held; add `--confirm` to do it.

## `github`

- Into it: add `--repo <owner/name>` (and `--host <host>` if not github.com). Every run that publishes (dry run, apply, resume, `--import-local`) checks visibility; add `--confirm-public` only when the lead accepts that tickets and gate findings become readable beyond the team, or that `origin`'s visibility cannot be checked. Files that are not UTF-8, contain NUL, or have no place on an issue are listed and must be fixed first.
- Out of it: the issues and control records stay on GitHub with their history. Say so.
- Moving back in later creates new issues.
- A run that hits a rate limit or loses a response is safe to re-run.
- Issue text no longer matching its manifest (a web edit, an extra or missing comment) blocks reads, builds, and publishes: `ticket adopt XXXX` shows it with its authors; run the printed `--confirm` only after the lead has read it. Then `ticket approve XXXX` again. Text typed into a new issue before `problem.md` was published is adopted the same way, as `problem.md`; if there is also a local draft, `sync` refuses to overwrite it, so move the draft aside, `sync`, merge the two, and publish.
- The autopilot watcher does not support `github`.

## This clone only

`ticket migrate-storage --to local --this-clone --apply` keeps this clone's tickets local while the project stays `committed`; `--to committed --this-clone` returns. Nothing shared is written or removed. Never edit `.harness/local.toml` by hand to change modes.
