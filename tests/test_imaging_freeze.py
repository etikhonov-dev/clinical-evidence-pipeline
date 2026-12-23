"""Public contract remains testable without the imaging extras."""

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "fixtures/imaging/v1"


def test_imaging_freeze():
    files = ("inputs.json", "answers.json", "protocol.md")
    manifest = (ROOT / "SHA256SUMS").read_bytes()
    assert manifest.decode().splitlines() == [
        f"{hashlib.sha256((ROOT / name).read_bytes()).hexdigest()}  {name}"
        for name in files
    ]
    cases = json.loads((ROOT / files[0]).read_bytes())["cases"]
    answers = json.loads((ROOT / files[1]).read_bytes())
    assert list(cases) == list(answers) == [f"I{i:02}" for i in range(1, 15)]
    assert len(set(cases.values())) == 14
    assert (
        hashlib.sha256(manifest).hexdigest()
        == "dfda5304d55160a256b838ec88bdd283759116e12a58fe0b52b471c3e3183b45"
    )
