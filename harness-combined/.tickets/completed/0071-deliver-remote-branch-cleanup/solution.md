# Solution

**Ticket**: 0071
**Title**: Deliver squash-merge must delete the remote ticket branch, not just the local one

## Approach

Add a delivery-specific remote cleanup instead of reusing cancel/abandon's unconditional delete. Delivery deletes the branch on origin only when origin holds no commits outside the local tip being discarded. For a solo delivery that tip is what was squashed onto main. For a batch member, whose `ticket/<slug>` branch is vestigial, it is the branch being dropped. Before the local branch is removed, `_delete_delivered_remote(repo, branch, local_tip)` reads origin's SHA with `ls-remote`. It deletes only if that SHA is an ancestor of the delivered local tip, and the delete carries `--force-with-lease` pinned to the SHA it checked. Every other outcome is a stderr `warning:` line (the module's existing reporting convention) and never an exception. `deliver_publish()` and `deliver_squash_batch()` call it at their existing cleanup positions, after the fail-closed `push_current_branch()` check.

## Components

| Component | Change |
|-----------|--------|
| `lib/ticket.py::_delete_delivered_remote(repo, branch, local_tip) -> str \| None` (new) | Every git call uses `check=False`. Steps: (1) no remote → `None`. (2) `ls-remote origin refs/heads/<branch>`: non-zero exit → warning with stderr; only the line whose ref is exactly `refs/heads/<branch>` counts, none → `None`, unparseable → warning, no delete; if `local_tip` is `None`, a remote branch is present → warning "kept origin/<b>: no local tip to compare". (3) Remote SHA missing locally (`cat-file -e`) or not `merge-base --is-ancestor` of `local_tip` → warning "kept origin/<b>: <remote> not contained in delivered <local>". (4) `gitio.push(repo, "origin", f"--force-with-lease=refs/heads/{b}:{remote}", "--delete", b)`. A non-zero exit → warning with stderr. `PushVetoed` → warning. Returns the warning text. |
| `lib/ticket.py::_cleanup_delivered(repo, branch)` (new) | Captures `rev-parse --verify --quiet <branch>` (`check=False`; a missing branch gives `None`) before local cleanup, calls `_remove_worktree_and_branch`, then `_delete_delivered_remote`. Prints any warning as `warning: …` to stderr, with both SHAs and the manual command `git push origin --delete <branch>`. |
| `deliver_publish`, `deliver_squash_batch` | The three `_remove_worktree_and_branch(...)` calls become `_cleanup_delivered(...)`, in the same positions. |
| `_remove_branch_and_worktree` | Unchanged and not moved (cancel/abandon semantics, NFR-2). |
| `context/flows/deliver-ticket.md` | Step 3 preview: add `git push origin --delete <branch>   (only if origin has nothing beyond the delivered tip)`. Update the note under the preview, the Step 4 "deferred to Step 4c" sentence, Step 4c, and Step 3.5 (`--pr` PR is closed by GitHub). |
| `context/flows/autopilot-batch.md` | The batch cleanup paragraph names the conditional remote delete, stating its guarantee as "origin holds no commits outside the local tip being discarded". |

## Tech Choices

| Choice | Rationale |
|--------|-----------|
| Ancestor check plus lease, not a lease on the local tip | A remote that is *behind* the local tip (pushed earlier, not since) is safe and common, and a local-tip lease would refuse it. The ancestor check decides safety; the lease closes the race. Verified: git refuses a lease-mismatched `--delete`. |
| stderr warnings, not a changed return type | Matches `ticket.py`'s existing `warning:` lines. Keeps `deliver_squash_batch`'s subject list contract for its CLI and tests. |
| Close the `--pr` PR rather than skip the delete | A local squash never makes GitHub mark the PR merged, so it otherwise stays open forever. Closing at delivery is the truthful end state; documented in Step 3.5. |

## Test Plan

| Requirement | Test Type | Scenario(s) |
|-------------|-----------|-------------|
| FR-1 | Unit | Push the ticket branch to bare origin; `deliver_commit()` + `deliver_publish()` → absent from `ls-remote`; no stderr warning. Second case: origin behind local tip (older push) → still deleted. |
| FR-2 | Unit | Batch with pushed batch and member branches → all gone. Batch branch never pushed, members pushed → members gone, no warning. |
| FR-3 | Unit | New test: branch pushed, `main` push rejected → `origin/<b>` still present. The NFR-3 tests stay untouched. |
| FR-4 | Unit | Origin branch has an extra commit from a second clone → kept; stderr names branch and SHAs. |
| FR-5 | Unit | Inject a push guard (`monkeypatch` on `gitio._consult_backend`) that pushes a new commit to `origin/<b>` from a second clone, then returns. The lease really fails → branch kept, warning printed. |
| FR-6 | Unit | No remote, solo and batch: no `--delete` in a `gitio.push` spy, empty stderr. Branch absent on origin → same. |
| FR-7 | Unit | Same guard seam raising `PushVetoed` on delete → delivery returns normally, ledger has `delivered`, warning printed. Remote named `upstream` only (`ls-remote origin` fails) → warning, no raise. |
| FR-9 | Unit | Batch whose member branches exist on origin but not locally → delivery returns normally, origin branches kept, one warning each. Members on neither → no warning. Solo retry after the local branch was deleted → returns normally. |
| FR-8 | Doc test | One assertion per location named in FR-8 (five in `deliver-ticket.md`, one in `autopilot-batch.md`). |

## Tradeoffs

- **Chose a separate delivery helper over parametrising `_remove_branch_and_worktree`**: discard-by-intent (cancel) and discard-because-merged (deliver) need different safety rules; one flag would blur them.
- **Accepting**: one extra `ls-remote` round-trip per delivered branch.

## Risks

- Cleanup must never run before the `main` push succeeds. Mitigated: call positions are unchanged, and FR-3 plus the untouched regression tests guard it.

## Implementation Order

1. Red tests for FR-1 to FR-9.
2. Add `_delete_delivered_remote`, then `_cleanup_delivered`.
3. Switch the three delivery call sites.
4. Update both flow docs.
5. Run `tests/`; compare any failures against `main`.
