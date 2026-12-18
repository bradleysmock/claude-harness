Panels active: Python

**BLOCKER** · Python / Dimension 10 / Stdlib first · `store.py:5`
`find_user` builds its SQL by `%`-interpolating `name` into a quoted literal. A name containing a quote breaks the query, and a crafted value such as `' OR '1'='1` returns every user. Use the driver's parameter binding: `db.execute("SELECT * FROM users WHERE name = ?", (name,))`.

**MAJOR** · Python / Dimension 10 / Pythonic Design · `store.py:8`
`add` uses a mutable default, `bucket=[]`. The list is created once at definition time, so every call that omits `bucket` appends to the same list, and items leak between unrelated callers, who also receive aliases of it. Default to `None` and create a new list inside the function (`if bucket is None: bucket = []`).

**MINOR** · Python / Dimension 10 / Type annotation completeness · `store.py:8`
The public function `add` has no parameter or return annotations, and `find_user` (line 4) returns a bare `list` with no element type. Annotate `add` generically, for example `item: T, bucket: list[T] | None = None` returning `list[T]`, and give `find_user` a concrete row type such as `list[tuple[object, ...]]`.

Findings: BLOCKER=1 MAJOR=1 MINOR=1 OBS=0
