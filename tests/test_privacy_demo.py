import os
import shutil

import pytest

from clinical_evidence.demos.privacy_demo import ROOT, check_freeze, evaluate, score
from clinical_evidence.privacy.privacy import Blocked, detect, merge


def test_freeze_is_enforced_before_demo(tmp_path):
    for f in ROOT.iterdir():
        shutil.copy(f, tmp_path)
    check_freeze(tmp_path)
    for name in ("inputs.json", "answers.json", "protocol.md", "SHA256SUMS"):
        p = tmp_path / name
        original = p.read_bytes()
        p.write_bytes(original + b" ")
        with pytest.raises(Blocked):
            check_freeze(tmp_path)
        p.write_bytes(original)


def test_partial_or_mistyped_intervals_are_separate_from_coverage():
    spans = merge(detect("MRN: 12345"), 10)
    assert score(spans, [[5, 10, "ID", "12345"]]) == (0, 1, 1, 1)
    assert score(spans, [[5, 11, "MRN", "123456"]]) == (0, 1, 1, 0)


@pytest.mark.skipif(
    os.getenv("TEST_OCR") != "1", reason="requires Poppler and English OCR"
)
def test_full_demo_no_canaries_or_raw_text(capsys):
    result = evaluate()
    assert result["accepted"] == 10 and result["quarantined"] == 2
    assert result["ocr_miss_protected"] == 1
    assert result["rules"]["exact"] == 16
    assert result["rules"]["extra"] == result["rules"]["missed"] == 0
    captured = str(result) + str(capsys.readouterr())
    for value in ("Jamie", "Example", "LAB-", "Michael", "AUTHOR-", "HIDDEN-", "MRN-"):
        assert value not in captured


def test_cli_validates_freeze_before_loading_weights(monkeypatch):
    from unittest.mock import Mock

    from clinical_evidence.demos import privacy_demo
    from clinical_evidence.privacy import phi_model

    monkeypatch.setattr("sys.argv", ["demo", "--model", "unused"])
    load = Mock()
    monkeypatch.setattr(phi_model.LocalPHI, "load", load)
    monkeypatch.setattr(
        privacy_demo, "check_freeze", Mock(side_effect=Blocked("changed_manifest"))
    )
    with pytest.raises(SystemExit):
        privacy_demo.main()
    load.assert_not_called()
