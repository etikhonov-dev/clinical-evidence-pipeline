from datetime import date

import pytest

from clinical_evidence.demos.reconciliation_demo import load_inputs
from clinical_evidence.reconciliation.reconcile import reconcile


@pytest.mark.parametrize(
    "kind,old,new",
    [
        ("lab", b'"9.8"', b'"98","value":"9.8"'),
        ("lab", b'"9.8"', b"9.80000000000000001"),
        ("lab", b'"9.8"', b'"-0.0"'),
        ("lab", b'"9.8"', b'"9.8e0"'),
        ("lab", b'"9.8"', b'"9.8000"'),
        ("seg", b'"5":"0.024"', b'"5":"2","5":"0.024"'),
        ("seg", b'"segments":', b'"segments":{},"segments":'),
    ],
)
def test_bad_value_is_reviewed_without_losing_other_records(kind, old, new):
    data = load_inputs()
    row = data.documents[kind]
    assert old in row.payload
    altered = row.model_copy(update={"payload": row.payload.replace(old, new)})
    s = reconcile([altered, data.documents["mar"]], date(2025, 1, 19), data.crosswalk)
    assert [e.kind for e in s.events] == ["mar"]
    assert [r.reason for r in s.reviews] == ["unsupported_" + kind]


@pytest.mark.parametrize("value", [b"9.8", b'"9.800"', b"0"])
def test_exact_decimal_values_still_supported(value):
    data = load_inputs()
    row = data.documents["lab"]
    row = row.model_copy(update={"payload": row.payload.replace(b'"9.8"', value)})
    s = reconcile([row], date(2025, 1, 19), data.crosswalk)
    assert len(s.events) == 1 and not s.reviews
