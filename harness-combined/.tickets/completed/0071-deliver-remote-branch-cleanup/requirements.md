# Requirements

**Ticket**: 0071
**Title**: Deliver squash-merge must delete the remote ticket branch, not just the local one

## Functional Requirements

1. After a successful `deliver_publish()`, the system must delete `origin/<branch>` when origin holds no commits outside the local branch tip being discarded.
2. After a successful `deliver_squash_batch()`, the system must apply FR-1 to the batch branch and to every member branch.
3. The system must attempt no remote delete when the push of `main` is rejected. The remote branch, local branch and worktree stay intact.
4. The system must not delete `origin/<branch>` when its tip is not an ancestor of the delivered local tip (for example, PR fixups pushed from elsewhere). The branch is kept and a warning naming it and both SHAs is written to stderr.
5. The delete must be atomic against a concurrent push. It must use `--force-with-lease` pinned to the remote SHA the FR-4 check inspected, so a branch that moves between the check and the delete is kept and reported as in FR-4.
6. When the repository has no remote, or `ls-remote` succeeds and shows `origin` has no such branch (the usual case for a never-pushed batch branch), the system must issue no delete and print no warning.
7. A rejected delete, a failing `ls-remote` (non-zero exit, for example network, auth or no `origin` remote), or a `gitio.PushVetoed` raised by the push guard must not raise out of delivery. It is reported as a stderr warning, and `main`, the ledger `delivered` event and local cleanup stay as they are.
8. `context/flows/deliver-ticket.md` (the Step 3 confirmation preview, the note after it, the Step 4 "deferred to Step 4c" sentence, and Step 4c) and `context/flows/autopilot-batch.md` (the batch cleanup paragraph) must describe the conditional remote delete. Step 3.5 must state that deleting the head branch makes GitHub close a `--pr` pull request, which a local squash never marks as merged.
9. When the local branch does not exist at cleanup time (a batch whose member branches were never created locally, or a retried delivery), the system must issue no remote delete and must not raise. If `origin` still has the branch, a warning names it, because containment cannot be shown without a local tip.

## Non-Functional Requirements

1. No new dependencies. All pushes go through `gitio.push()` and its storage guard.
2. Cancel and abandon behaviour is unchanged: `_remove_branch_and_worktree()` keeps its unconditional delete.
3. These regression guards pass unmodified: `test_deliver_squash_preserves_branch_and_worktree_on_rejected_push`, `test_deliver_publish_raises_and_preserves_on_rejected_push`, `test_batch_rejected_push_leaves_everything_intact`.

## Test Strategy

| Type | Rationale |
|------|-----------|
| Unit | Real bare-repo `origin` fixtures that push the ticket/batch/member branches before delivery, driven through `deliver_commit()` + `deliver_publish()` (the Step 4c path) and `deliver_squash_batch()`. |
| Unit | Safety cases: origin ahead of the local tip, lease race, rejected delete, vetoing guard, no remote, branch absent on origin. |
| Doc  | Flow text describes the conditional delete and the `--pr` consequence. |

## Acceptance Criteria

- After a solo or batch delivery, `git ls-remote origin` lists none of the delivered branches that were fully contained in the squash.
- A remote branch carrying commits the squash did not include survives delivery, and a stderr warning names it.
- A rejected `main` push leaves the remote branch in place.
- No remote, or a branch missing on origin, leaves delivery output unchanged.
- The full `tests/` suite passes, apart from failures that also occur on `main`.

## Open Questions

None.
