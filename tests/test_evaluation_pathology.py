"""Private-run controls exercised exclusively on invented documents."""

import json

import pytest

from clinical_evidence.evaluation import annotation as ann
from clinical_evidence.evaluation import evaluation_pathology as ep
from clinical_evidence.extraction.clinical import OCRBox
from clinical_evidence.modalities.alignment import (
    OCRPage,
    OCRWord,
    PixelBox,
    reconstruct,
)

BOX = OCRBox(page=1, left=0, top=0, right=1000, bottom=1000)


class NoVotes:
    def predict_batch(self, texts):
        from clinical_evidence.extraction.inference import Prediction

        return [Prediction((), (), (), ()) for t in texts]


def fake_page():
    words = tuple(
        OCRWord(
            text=t,
            confidence=95,
            order=(1, 1, 1, j),
            box=PixelBox(left=j * 100, right=j * 100 + 80, top=20, bottom=40),
        )
        for j, t in enumerate(["A.", "Liver", "biopsy:", "Carcinoma."], 1)
    )
    return reconstruct(OCRPage(page=1, width=1000, height=1000, dpi=300, words=words))


def test_same_transcript_separate_variants(monkeypatch):
    calls = []

    def read(pdf, box, **kwargs):
        calls.append((pdf, box, kwargs))
        return fake_page()

    monkeypatch.setattr(ep, "read_page", read)
    out, trace = ep.extract(b"test", [BOX], NoVotes())
    assert calls == [(b"test", BOX, {"dpi": 300, "psm": 6})]
    assert out["rules"] == out["hybrid"]
    assert out["rules"]["facts"] == [("A", "liver", "carcinoma", "present")]
    assert trace[0]["page"] == 1
    with pytest.raises(TypeError):
        ep.extract(b"test", [BOX], NoVotes(), facts=[])
    with pytest.raises(ValueError):
        ep.extract(b"test", [BOX], None)


def test_no_fallback_or_exception_text(monkeypatch):
    class Broken:
        def predict_batch(self, texts):
            raise RuntimeError("PRIVATE")

    monkeypatch.setattr(ep, "read_page", lambda *a, **kw: fake_page())
    out, trace = ep.extract(b"test", [BOX], Broken())
    assert out["rules"]["facts"] and not out["hybrid"]["facts"]
    assert out["hybrid"]["failed_pages"] == 1
    assert "PRIVATE" not in repr(trace)


@pytest.fixture
def local(tmp_path, monkeypatch):
    root = tmp_path
    folder = root / ".local/annotation-v1"
    folder.mkdir(parents=True)
    (root / "docs").mkdir()
    (root / "docs/annotation.md").write_text("invented")
    inputs = {k: (root / ".local" / f"{k}.pdf", ann.sha(k.encode())) for k in ann.PAGES}
    for key, (path, _) in inputs.items():
        path.write_bytes(key.encode())
    monkeypatch.setattr(ann, "sources", lambda _: inputs)
    study = ann.Study.empty()
    for case in study.reports.values():
        case.status = "labeled"
        case.regions = [ann.Region(page=1, box=[0, 0, 1000, 1000])]
        case.facts = [
            ann.Fact(
                page=1,
                part="A",
                specimen="liver",
                finding="carcinoma",
                assertion="present",
            )
        ]
    study.reports["H2"] = ann.Case(status="unreadable")
    ann.freeze(folder, study, ann.protocol(root))
    monkeypatch.setattr(ep, "environment", lambda root: {"version": "frozen"})
    monkeypatch.setattr(ep.ev, "contract", lambda root: {})
    return root


def test_dev_cannot_read_holdout_or_leak_data(local, monkeypatch):
    (local / ".local/H1.pdf").unlink()

    def fail(pdf, box, **kwargs):
        assert pdf == b"DEV"
        raise RuntimeError("SECRET")

    monkeypatch.setattr(ep, "read_page", fail)
    folder = ep.run(local, NoVotes(), primary=False)
    score = json.loads((folder / "scores.json").read_bytes())
    assert score["rules"]["pooled"]["fn"] == 1
    assert score["hybrid"]["pooled"]["failed_pages"] == 1
    assert set(score["rules"]["reports"]) == {"DEV"}
    for file in folder.iterdir():
        assert not file.stat().st_mode & 0o077
        assert b"SECRET" not in file.read_bytes()
    assert not folder.stat().st_mode & 0o077


def test_lock_before_primary_exclusions_and_no_overwrite(local, monkeypatch):
    calls = []

    def read(pdf, box, **kwargs):
        calls.append(pdf)
        return fake_page()

    monkeypatch.setattr(ep, "read_page", read)
    with pytest.raises(FileNotFoundError):
        ep.run(local, NoVotes(), primary=True)
    ep.lock(local)
    assert not calls
    with pytest.raises(FileExistsError):
        ep.lock(local)
    folder = ep.run(local, NoVotes(), primary=True)
    assert calls == [b"H1", b"H3"]
    score = json.loads((folder / "scores.json").read_bytes())
    assert score["rules"]["pooled"]["tp"] == 2
    assert score["excluded_reports"] == {"unreadable": 1}
    with pytest.raises(FileExistsError):
        ep.run(local, NoVotes(), primary=True)
    assert len(calls) == 2


@pytest.mark.parametrize("change", ["tool", "pdf", "reference"])
def test_drift_stops_before_ocr(local, monkeypatch, change):
    ep.lock(local)
    if change == "tool":
        monkeypatch.setattr(ep, "environment", lambda _: {"version": "changed"})
    elif change == "reference":
        path = local / ".local/annotation-v1/frozen.json"
        path.write_bytes(path.read_bytes().replace(b"present", b"absent"))
    else:
        (local / ".local/H3.pdf").write_bytes(b"changed")
    monkeypatch.setattr(ep, "read_page", lambda *a, **kw: pytest.fail("ran OCR"))
    with pytest.raises(ValueError):
        ep.run(local, NoVotes(), primary=True)


def test_primary_requires_explicit_confirmation(monkeypatch):
    from clinical_evidence.demos import evaluation_demo as demo

    monkeypatch.setattr(demo, "load_model", lambda *a: pytest.fail("loaded model"))
    with pytest.raises(SystemExit) as exc:
        demo.main(["holdout"])
    assert exc.value.code == 2


def test_private_cli_no_score_to_stdout(local, monkeypatch, capsys):
    from clinical_evidence.demos import evaluation_demo as demo

    monkeypatch.setattr(ep.ev, "ROOT", local)
    monkeypatch.setattr(demo, "load_model", lambda *a: NoVotes())
    monkeypatch.setattr(ep, "read_page", lambda *a, **kw: fake_page())
    demo.main(["dev"])
    out = capsys.readouterr()
    assert "dev-" in out.out
    assert "Liver" not in out.out + out.err and "tp" not in out.out
