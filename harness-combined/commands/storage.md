Choose or change where tickets are stored (`/storage`).

> `ticket <verb>` means `python3 "${CLAUDE_PLUGIN_ROOT}/lib/ticket.py" <verb>`: see "Ticket storage" in `${CLAUDE_PLUGIN_ROOT}/context/harness-reference.md`.

| Mode | Ticket files | Shared with the team |
|---|---|---|
| `committed` (default) | tracked, delivered with the code | yes |
| `local` | untracked, in this clone only | no: documents never leave the machine; titles, slugs, and lead-approved learnings still do |

Run every command from the main project root. Always show its full output to the lead, including every colliding or refused ticket.

## Migrate the project

1. Dry run (changes nothing): `ticket migrate-storage --to <mode>`. Show the plan, the refusals, and the warnings, then ask the lead to confirm.
2. Apply: `ticket migrate-storage --to <mode> --apply`. Leaving `local` also needs `--confirm`, after the lead accepts that other clones' local tickets are not copied.
3. A refusal for duplicate numbers: show them, and only if the lead agrees add `--leave-colliding`, which sets them aside in a read-only local archive. Numbers are never renumbered.
4. Tell the lead every clone needs this harness version, and to `git pull`.

It refuses while any ticket is in flight, with uncommitted or unrecognized files, or when `main` differs from its remote. Re-running after an interruption resumes it.

- **Another clone's local tickets**, once the project is `committed`: `ticket migrate-storage --to committed --import-local --apply` in that clone.
- **A lost or abandoned run** (its marker blocks everyone): `ticket migrate-storage --recover` shows what would happen and what the lost clone held; add `--confirm` to do it.

## This clone only

`ticket migrate-storage --to local --this-clone --apply` keeps this clone's tickets local while the project stays `committed`; `--to committed --this-clone` returns. Nothing shared is written or removed. Never edit `.harness/local.toml` by hand to change modes.
