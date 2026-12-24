from datetime import date

import pytest

from clinical_evidence.demos.reconciliation_demo import journey, load_inputs
from clinical_evidence.reconciliation.journey_store import write
from clinical_evidence.reconciliation.reconcile import history


@pytest.mark.parametrize(
    "damage",
    ["stale", "late", "early", "lost", "missing", "replays", "scope", "predecessor"],
)
def test_invalid_history_never_opens_store(tmp_path, damage):
    snapshots = journey()
    first, second = snapshots["R1"], snapshots["R2"]
    if damage == "stale":
        bad = first.model_copy(
            update={"as_of": second.as_of, "revisions": second.revisions}
        )
    elif damage in ("scope", "predecessor"):
        change = {"scope": ("A", "B")} if damage == "scope" else {"predecessor": 7}
        bad = second.model_copy(
            update={
                "revisions": tuple(
                    r.model_copy(update=change) if r.status == "amended" else r
                    for r in second.revisions
                )
            }
        )
    else:
        changes = {
            "late": {"first_qualified": date(2025, 1, 18)},
            "early": {"first_qualified": date(2025, 1, 12)},
            "lost": {"lost_support": ("bogus",)},
            "missing": {"lost_support": ()},
            "replays": {"replays": -5},
        }
        bad = second.model_copy(update=changes[damage])
    with pytest.raises(ValueError):
        write({"invalid": bad}, tmp_path / "store")
    assert not (tmp_path / "store").exists()


def test_preserve_earlier_qualification_after_later_quarantine():
    data = load_inputs()
    s = history(data.select(["path", "unclear"]), date(2025, 1, 18), data.crosswalk)
    assert s.reviews and not s.eligible and s.first_qualified == date(2025, 1, 15)
    assert s.lost_support == ("SYN/PATH-101/A",)


def test_same_day_replacement_never_supported_at_daily_resolution():
    data = load_inputs()
    first, patch = data.select(["path", "amend"])
    first = first.model_copy(
        update={"available": patch.available, "received": patch.available}
    )
    s = history([first, patch], patch.available, data.crosswalk)
    assert not s.eligible and not s.lost_support and s.first_qualified is None


def test_review_does_not_authorize_stale_part(tmp_path):
    from clinical_evidence.reconciliation.journey import Review

    snapshots = journey()
    first, second = snapshots["R1"], snapshots["R2"]
    stale = first.model_copy(
        update={
            "revisions": second.revisions,
            "as_of": second.as_of,
            "reviews": (
                *first.reviews,
                Review(target="SYN/PATH-101", reason="ambiguous_scope"),
            ),
        }
    )
    with pytest.raises(ValueError):
        write({"stale": stale}, tmp_path / "store")


@pytest.mark.parametrize("source", ["AAA", "ZZZ"])
def test_citation_must_resolve_directly_to_pathology(source):
    data = load_inputs()
    report, citation = data.select(["path", "copy"])
    indirect = citation.model_copy(
        update={"source": source, "parent": citation.source, "part": "citation"}
    )
    s = history([indirect, citation, report], citation.available, data.crosswalk)
    assert [(r.target, r.reason) for r in s.reviews] == [
        (indirect.report, "missing_parent")
    ]
    assert sum(link.role == "dependent_copy" for link in s.links) == 1
    assert s.qualifying == ("SYN/PATH-101/A",)


def test_history_rejects_timestamp_before_date_comparison():
    from datetime import datetime

    data = load_inputs()
    with pytest.raises(ValueError, match="invalid_cutoff"):
        history(data.select(["path"]), datetime(2025, 1, 18), data.crosswalk)
