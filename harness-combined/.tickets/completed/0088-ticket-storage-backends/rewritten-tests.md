# Rewritten tests (ticket 0088 acceptance criteria)

Each pinned an old literal; the replacement asserts the new form just as specifically.

| Test file | What it pinned | Now asserts |
|---|---|---|
| sprint/test_command | `.tickets/*/status.md` globs | `ticket.py dirs` listing and its completed flag |
| test_0003_squash_delivery_docs | `git -C` design commit, worktree status path | `publish` call, `<ticket-dir>/status.md` |
| test_0004_stale_command, test_0004_status_summary | scan glob | active tickets from `ticket.py dirs` |
| test_0020_rollback_skill | completed/active globs, order | same order, via `dirs` then `ticket-dir` |
| test_0028_pr_auto_creation | `git push origin` | `push-branch` |
| test_0032_docs | `ticket_deps` calls | `deps blocked`, `deps check`, `load_project_statuses` |
| test_0033_replan_command | path lookup, `git show HEAD:` | `ticket-dir`, `read-at` |
| test_0039_resolution_docs | `git add`/`commit` pairs | `publish --message` |
| test_0066_autopilot_mode_flag | changes-requested commit | `publish --message` |
| test_0078_problem_checkpoint_approval_doc | `git commit`/`push` | `approve` |
| test_0080_build_active_sentinel_doc | python cycle check | `deps check` |
| test_0081_problem_phase5_fanout | design commit and push | `publish --message --push` |
| test_0086_worktree_location | gate findings path | `<ticket-dir>` path; that test's setting helper reads the ledger below the storage layer, since a malformed settings file now blocks (NFR-1) |
| test_autopilot_batch_docs | `git checkout` of member docs | `import-member` |
| test_ticket_archiving | `.tickets/completed/` literals | archive wording, `ticket-dir` completed fallback |
