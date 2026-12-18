Panels active: Core

Code review · Ticket 9999-sample · Round 3

**BLOCKER** · Core / Dimension 8 / McGraw · `store.py:5`
SQL injection: `find_user` interpolates `name` into the query with `%`, so a quote in the value can change the query and, for example, return every user. Bind it instead: `db.execute("SELECT * FROM users WHERE name = ?", (name,))`.
Recurs: F1

**MAJOR** · Core / Dimension 6 / Hidden shared state · `store.py:8`
The `bucket=[]` default is created once and shared by every call that omits `bucket`. Items therefore accumulate across unrelated callers, and each caller gets a reference to the same list. Use `bucket=None` and create a new list inside the function when it is `None`.

**MINOR** · Core / Dimension 4 / Contract documentation · `store.py:4`
Neither public function (`find_user` here, `add` at line 8) documents its contract. `find_user` does not say what shape its rows have or that it can return several matches. `add` does not say that it mutates the supplied `bucket` and returns that same object. Add short docstrings stating these points.

Findings: BLOCKER=1 MAJOR=1 MINOR=1 OBS=0
