<!-- test-harness-artifact: seam-map/1 -->
Target: src/pay

| unit | collaborator | dependency class | seam type | substitution | refactor cost | enabling point |
|---|---|---|---|---|---|---|
| src/pay/ledger.py::rebate | - | PURE | - | - | none | no |
| src/pay/ledger.py::post | db.session | IO | MODULE-MOCKABLE | patch a \| b | low | no |
| src/pay/ledger.py::post | datetime.now | HIDDEN | REQUIRES-REFACTOR | inject a clock | medium | yes |
| src/pay/api.py::handler | ledger.post | IO | INJECTABLE | pass a fake | none | no |

Techniques: dependency injection, monkeypatch.
