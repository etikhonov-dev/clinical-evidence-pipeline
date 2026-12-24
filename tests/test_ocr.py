"""No clinical files or optional binaries needed for the adapter unit tests."""

import subprocess

import pytest

from clinical_evidence.extraction.clinical import OCRBox

HEADER = b"level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
ROOT = b"1\t1\t0\t0\t0\t0\t0\t0\t5\t2\t-1\t\n"
ROW = b"5\t1\t1\t1\t1\t1\t1\t0\t4\t2\t96.8\tCEA\n"
PGM = b"P5\n10 4\n255\n" + bytes(range(40))
REGION = OCRBox(page=3, left=200, top=250, right=700, bottom=750)


def run(monkeypatch, tsv=HEADER + ROOT + ROW, pgm=PGM, warning=b"private warning"):
    from clinical_evidence.modalities.ocr import read_page

    calls = []

    def mock(cmd, **kw):
        assert kw["timeout"] <= 30 and kw["capture_output"]
        calls.append((cmd, kw["input"]))
        if cmd[0] == "pdftoppm":
            return subprocess.CompletedProcess(cmd, 0, pgm, warning)
        assert kw["env"]["OMP_THREAD_LIMIT"] == "1"
        return subprocess.CompletedProcess(cmd, 0, tsv, b"")

    monkeypatch.setattr(subprocess, "run", mock)
    return read_page(b"%PDF-1.4", REGION), calls


def test_only_crop_sent_to_engine_and_local_page_one_is_source_page_three(monkeypatch):
    result, calls = run(monkeypatch)
    assert calls[0][0][1:5] == ["-f", "3", "-l", "3"]
    assert calls[1][1] == b"P5\n5 2\n255\n" + bytes(
        [12, 13, 14, 15, 16, 22, 23, 24, 25, 26]
    )
    assert result.page.page == 3 and result.page.render_warning
    assert result.page.words[0].box.left == 3
    assert result.page.words[0].box.top == 1
    assert result.page.words[0].confidence == 96.8
    assert result.text == "CEA"
    assert "private" not in repr(result)


@pytest.mark.parametrize(
    "bad",
    [
        b"",
        HEADER + ROOT,
        HEADER + ROW,
        HEADER + ROOT + ROW * 2,
        HEADER + ROOT + ROW.replace(b"5\t1", b"5\t2"),
        HEADER + ROOT.replace(b"5\t2", b"6\t2") + ROW,
        HEADER + ROOT + ROW.replace(b"\t4\t2", b"\t5\t2"),
        HEADER + ROOT + ROW.replace(b"96.8", b"nan"),
        HEADER + ROOT + ROW.replace(b"96.8", b"101"),
        HEADER + ROOT + ROW.replace(b"96.8", b"-1"),
        HEADER + ROOT + ROW.replace(b"CEA", b"private\tname"),
        HEADER + ROOT + ROW.replace(b"CEA", b"\xff"),
    ],
)
def test_bad_tsv_no_silent_recovery_or_echo(monkeypatch, bad):
    with pytest.raises(ValueError, match="OCR") as e:
        run(monkeypatch, bad)
    assert "private" not in str(e.value)


@pytest.mark.parametrize(
    "bad",
    [
        b"",
        PGM[:-1],
        PGM + b" ",
        PGM.replace(b"255", b"15"),
        b"P5\n5001 1\n255\n" + b"a" * 5001,
    ],
)
def test_render_corruption_or_dimension_limit(monkeypatch, bad):
    with pytest.raises(ValueError, match="raster"):
        run(monkeypatch, pgm=bad)


@pytest.mark.parametrize(
    "error",
    [
        FileNotFoundError("private"),
        subprocess.TimeoutExpired("private", 30),
        subprocess.CalledProcessError(1, "private"),
    ],
)
def test_execution_failure_has_sanitized_error(monkeypatch, error):
    from clinical_evidence.modalities.ocr import read_page

    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(subprocess, "run", fail)
    with pytest.raises(RuntimeError, match="render") as e:
        read_page(b"%PDF-", REGION)
    assert "private" not in str(e.value)


@pytest.mark.parametrize("options", [{"dpi": 999}, {"psm": 11}, {"dpi": True}])
def test_unsupported_configuration(options):
    from clinical_evidence.modalities.ocr import read_page

    with pytest.raises(ValueError):
        read_page(b"%PDF-", REGION, **options)


def test_private_input_identity_and_recipe(monkeypatch):
    from hashlib import sha256

    result, _ = run(monkeypatch)
    pin = sha256(b"%PDF-1.4").hexdigest()
    assert result.page.pdf_sha256 == pin and pin not in repr(result)
    assert (
        result.page.region == REGION and result.page.psm == 6 and result.page.dpi == 300
    )


STREAM = b"Syntax Error (123): Missing 'endstream' or incorrect stream length\n"


@pytest.mark.parametrize(
    ("stderr", "kind"),
    [
        (b"", None),
        (STREAM * 3, "stream_length"),
        (b"Syntax Error (72): Bad JPEG data\n", "image_decode"),
        (b"PRIVATE\xff", "unknown"),
        (STREAM + b"PRIVATE", "unknown"),
    ],
)
def test_render_diagnostics_are_closed_and_observational(monkeypatch, stderr, kind):
    result, calls = run(monkeypatch, warning=stderr)
    assert result.page.render_issue == kind
    assert result.page.render_warning is bool(stderr)
    assert not result.page.ocr_warning
    assert "PRIVATE" not in result.page.model_dump_json()
    assert result.text == "CEA" and len(calls) == 2
