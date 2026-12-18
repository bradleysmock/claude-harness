Panels active: Core

Review: code phase, ticket 9999-sample, round 1

**BLOCKER** · Core / Dimension 8 / McGraw (SQL injection) · `store.py:5`
`find_user` interpolates `name` into the SQL text with `%`. A value such as `' OR '1'='1` returns every user row, and a crafted `UNION SELECT` can read other tables. A legitimate name containing an apostrophe also breaks the query. Bind the value instead: `db.execute("SELECT * FROM users WHERE name = ?", (name,))`. Add a test that passes a quote-bearing name and a tautology payload.

**MAJOR** · Core / Dimension 5 / Code Smells (shared mutable default) · `store.py:8`
`bucket=[]` is created once, when the function is defined, so every call that omits `bucket` appends to the same list. Items leak between unrelated callers, and a previously returned list changes under its holder. Default to `None` and create a new list inside the function (`if bucket is None: bucket = []`). Add a test showing that two calls without `bucket` return independent lists.

**MINOR** · Core / Dimension 4 / Documentation · `store.py:4`
Neither public function documents its contract. `find_user` returns a bare `list` that does not say what a row contains, how no match is represented, or that several users can match despite the singular name. `add` (line 8) has no type hints and does not say that it mutates the caller's `bucket` and returns that same object. Add short docstrings and precise types, and either rename to `find_users` or enforce and document uniqueness.

Findings: BLOCKER=1 MAJOR=1 MINOR=1 OBS=0
