"""Integrity checks are independent of detectors and the renderer."""

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "fixtures/privacy/v1"


def test_privacy_freeze():
    names = ("inputs.json", "answers.json", "protocol.md")
    assert (ROOT / "SHA256SUMS").read_text().splitlines() == [
        f"{hashlib.sha256((ROOT / name).read_bytes()).hexdigest()}  {name}"
        for name in names
    ]
    rows, gold = [json.loads((ROOT / name).read_bytes()) for name in names[:2]]
    assert (
        [r["id"] for r in rows]
        == [r["id"] for r in gold]
        == [f"P{i:02}" for i in range(1, 13)]
    )
    for row, answer in zip(rows, gold, strict=True):
        assert not {"expected", "decision", "spans"} & row.keys()
        for start, end, kind, token in answer.get("spans", []):
            assert kind and token and row["text"][start:end] == token
        assert answer["decision"] in {"accept", "quarantine"}
    assert gold[5]["expected"] == rows[5]["text"]
    assert gold[-1]["decision"] == gold[-2]["decision"] == "quarantine"
