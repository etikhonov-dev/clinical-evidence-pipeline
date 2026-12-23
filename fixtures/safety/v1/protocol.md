# Day 5 safety regressions

These 28 visible, invented cases were specified before the repairs. They stay
separate from the 76 original synthetic challenges and the locked pathology
evaluation. The [tests](../../../tests/test_safety.py) pin the case bytes.

* **SAFE01–08** check the part, organ, finding and assertion. A hepatic
  flexure belongs to the bowel. A lowercase part label starts a new block.
  If ownership is unclear, stop before inheriting the last organ.
* **SAFE09–11** separate local margin and node statements from primary tumor
  assertions. Unassessable margins require review. A cancer name that describes
  involvement supplies evidence for the local finding only.
* **SAFE12–19** interpret an immediately attached parenthesized node fraction
  as involved nodes over examined nodes. Require a positive denominator,
  a numerator within bounds and agreement with the stated polarity. Withhold
  malformed or inconsistent findings. Other reporting conventions require
  separate validation.
* **Nine privacy examples** use invented names, a seven-day shift and an empty
  forbidden-string inventory. A string specifies the exact verified result.
  A null expectation requires the independent verifier to block the derivative.
  Split identifiers can trigger conservative blocks near unrelated numbers.

Run from the checkout root. Set `TEST_NER_DIR` to the pinned checkpoint to
exercise the same pathology cases with hybrid recognition.

```sh
(cd fixtures/safety/v1 && shasum -a 256 -c SHA256SUMS)
.venv/bin/python -m pytest -q tests/test_safety.py
```

Other tests inject faults at the [publication](../../../tests/test_release_guard.py),
[lab](../../../tests/test_demo.py), [drift](../../../tests/test_drift.py),
[benchmark](../../../tests/test_benchmark.py) and
[capacity](../../../tests/test_capacity.py) boundaries. A blocked release must
leave its verified predecessor readable.
