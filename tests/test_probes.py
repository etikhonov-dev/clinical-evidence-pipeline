import pytest

from clinical_evidence.evaluation.probes import summarize


def test_missing_values_never_become_numeric_results():
    rows = [("a", -999, 1, 0), ("b", None, 0, 1), ("c", 0, None, 1)]
    report = summarize(rows)
    assert report["unique_cases"] == 3
    assert report["cea"] == {"sentinel": 1, "blank": 1, "numeric_without_unit": 1}
    assert report["chemo"] == {"yes": 1, "no": 1, "blank": 1}


@pytest.mark.parametrize(
    "bad",
    [
        [("a", 1, 1, 1), ("a", 2, 1, 1)],
        [(None, 1, 0, 1)],
        [("a", -3, 0, 1)],
        [("a", 1, 9, 1)],
    ],
)
def test_unexpected_workbook_content_fails(bad):
    with pytest.raises(ValueError):
        summarize(bad)
