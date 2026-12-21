"""Integrity checks only. These tests never run or grade an extractor."""

import hashlib
import json
from pathlib import Path

import pytest

V1 = Path(__file__).resolve().parents[1] / "fixtures/challenges/v1"
IDS = [f"S{i:02}" for i in range(1, 13)]


def test_frozen_bytes():
    lines = (V1 / "SHA256SUMS").read_text().splitlines()
    names = ["inputs.json", "answers.json", "protocol.md"]
    for name, line in zip(names, lines, strict=True):
        digest = hashlib.sha256((V1 / name).read_bytes()).hexdigest()
        assert line == f"{digest}  {name}", f"Frozen v1 file changed: {name}"


def test_each_input_has_one_answer_and_no_answer_fields():
    inputs = json.loads((V1 / "inputs.json").read_bytes())
    answers = json.loads((V1 / "answers.json").read_bytes())
    assert [row["id"] for row in inputs] == [row["id"] for row in answers] == IDS
    assert len({row["text"] for row in inputs}) == len(IDS)
    assert sum(len(a["facts"]) for a in answers) == 13
    for source, answer in zip(inputs, answers, strict=True):
        assert source["kind"] in {"note", "radiology", "pathology", "ocr"}
        fields = {"id", "kind", "text"}
        if source["kind"] == "ocr":
            fields.add("structured")
            assert set(source["structured"]) == {"accession", "test", "value", "unit"}
        assert set(source) == fields
        assert source["text"].strip()
        assert set(answer) == {"id", "facts", "decision"}
        facts = answer["facts"]
        assert len({json.dumps(f, sort_keys=True) for f in facts}) == len(facts)
        assert answer["decision"]


@pytest.fixture(scope="module")
def expected():
    return {a["id"]: a for a in json.loads((V1 / "answers.json").read_bytes())}


def test_specimen_scope_and_inadequate_material(expected):
    def tuples(case):
        return {
            (f["part"], f["specimen"], f["finding"], f["assertion"])
            for f in expected[case]["facts"]
        }

    assert tuples("S05") == {
        ("A", "liver", "carcinoma", "present"),
        ("B", "liver", "carcinoma", "absent"),
    }
    assert tuples("S06") == {
        ("A", "bowel", "carcinoma", "present"),
        ("A", "bowel", "margin_involvement", "absent"),
    }
    assert tuples("S07") == {("A", "liver", "carcinoma", "insufficient")}


def test_safety_decisions_are_explicit(expected):
    assert [expected[k]["decision"]["active_patient_diagnosis"] for k in IDS[:4]] == [
        False
    ] * 4
    assert [expected[k]["decision"]["administrations"] for k in ("S08", "S09")] == [
        0,
        1,
    ]
    assert {f["time"]: f["value"] for f in expected["S10"]["facts"]} == {
        "prior": 12,
        "current": 18,
    }
    for key, reason in [("S11", "value_conflict"), ("S12", "ambiguous_part")]:
        assert expected[key]["facts"] == []
        assert expected[key]["decision"] == {"review": reason}
