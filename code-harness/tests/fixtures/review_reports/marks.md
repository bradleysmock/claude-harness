Panels active: Core, Python

Round: 2

Resolved: F1
Still: F2

**MINOR** · Python / Dimension 10 / Type annotations · `store.py:9`
The public function `add` has no parameter or return annotations and no docstring, so callers cannot tell whether it mutates the supplied `bucket` or returns a copy. Annotate `item`, `bucket` and the return type, and document that the bucket is mutated and returned.

**MINOR** · Core / Dimension 6 / Information hiding · `store.py:6`
`find_user` returns raw positional rows from `SELECT *` behind a bare `-> list` annotation (line 4), so callers depend on the column order of the `users` table and a schema change can silently break them. Select explicit columns and annotate the row type, or map the rows to a `NamedTuple` or dataclass.

Findings: BLOCKER=0 MAJOR=0 MINOR=2 OBS=0
