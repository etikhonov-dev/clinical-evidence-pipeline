"""Private reference labels. No OCR, model predictions or clinical free text."""

import hashlib
import json
import os
from datetime import UTC, datetime
from tempfile import NamedTemporaryFile
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

PAGES = {"DEV": 1, "H1": 4, "H2": 5, "H3": 2}
DEV_SHA = "37b185c6f0361dd9456f9b4e2362558287237eef5c09a5a66eafabd83a42876b"
PARTS = ["unmarked", *"ABCDEFGHIJKLMNOPQRSTUVWXYZ", *(str(n) for n in range(1, 27))]
Point = Annotated[int, Field(ge=0, le=1000)]


class Label(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True, strict=True)


class Region(Label):
    page: int = Field(ge=1)
    box: list[Point] = Field(min_length=4, max_length=4)

    @model_validator(mode="after")
    def positive_area(self):
        left, top, right, bottom = self.box
        if left >= right or top >= bottom:
            raise ValueError("Draw a nonempty rectangle.")
        return self


class Fact(Label):
    page: int = Field(ge=1)
    part: str = Field(pattern=r"^(unmarked|[A-Z]|[1-9]|1[0-9]|2[0-6])$")
    specimen: Literal["bowel", "liver", "node", "margin", "other", "unspecified"]
    finding: Literal["carcinoma", "nodal_spread", "margin_involvement"]
    assertion: Literal[
        "present", "absent", "uncertain", "insufficient", "reviewer_unclear"
    ]

    def key(self):
        return self.part, self.specimen, self.finding, self.assertion


class Case(Label):
    regions: list[Region] = []
    facts: list[Fact] = []
    status: Literal["draft", "labeled", "no_target", "no_section", "unreadable"] = (
        "draft"
    )

    @model_validator(mode="after")
    def consistent(self):
        pages = {r.page for r in self.regions}
        if len(pages) != len(self.regions):
            raise ValueError("Use one diagnosis rectangle per page.")
        if any(f.page not in pages for f in self.facts):
            raise ValueError("Mark the section on the evidence page first.")
        if len({f.key()[:3] for f in self.facts}) != len(self.facts):
            raise ValueError(
                "Use one assertion per part, specimen and finding. Remove the old row to revise it."
            )
        if self.status == "labeled" and not self.facts:
            raise ValueError("Add at least one fact or choose no_target.")
        if self.status == "no_target" and (not pages or self.facts):
            raise ValueError("A no_target section needs a region and no facts.")
        if self.status in {"no_section", "unreadable"} and pages:
            raise ValueError("Excluded reports cannot have selected regions.")
        return self


class Study(Label):
    reports: dict[str, Case]

    @classmethod
    def empty(cls):
        return cls(reports={key: Case() for key in PAGES})

    @model_validator(mode="after")
    def split(self):
        if self.reports.keys() != PAGES.keys():
            raise ValueError("Expected DEV and H1–H3 exactly once.")
        for key, case in self.reports.items():
            if any(r.page > PAGES[key] for r in case.regions):
                raise ValueError("Page outside report.")
        return self

    def complete(self):
        if any(c.status == "draft" for c in self.reports.values()):
            raise ValueError("Finish all four reports before freezing.")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def sources(root):
    entries = (root / "docs/holdout.sha256").read_text().splitlines()
    result = {"DEV": (root / ".local/dev.pdf", DEV_SHA)}
    for key, line in zip(list(PAGES)[1:], entries, strict=True):
        digest, name = line.split()
        result[key] = (root / ".local/holdout" / name, digest)
    return result


def check_sources(inputs):
    for key, (path, expected) in inputs.items():
        if sha(path.read_bytes()) != expected:
            raise ValueError(f"{key} input checksum mismatch.")


def protocol(root):
    inputs = sources(root)
    check_sources(inputs)
    return sha(
        (root / "docs/annotation.md").read_bytes()
        + encode({key: [pin, PAGES[key]] for key, (_, pin) in inputs.items()})
    )


def encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()


def load_draft(folder, pin):
    path = folder / "draft.json"
    if not path.exists():
        return Study.empty()
    draft = json.loads(path.read_bytes())
    if draft["protocol_sha256"] != pin:
        raise ValueError("Draft protocol changed. Preserve the existing review.")
    return Study.model_validate(draft["study"])


def save_draft(folder, study, pin):
    if (folder / "frozen.json").exists():
        raise FileExistsError("Reference already frozen.")
    tmp = folder / "draft.tmp"
    tmp.write_bytes(encode({"protocol_sha256": pin, "study": study.model_dump()}))
    tmp.replace(folder / "draft.json")


def freeze(folder, study, pin):
    study = Study.model_validate(study.model_dump())
    study.complete()
    payload = {
        "protocol_sha256": pin,
        "reviewed_utc": datetime.now(UTC).isoformat(),
        "study": study.model_dump(),
    }
    digest = sha(encode(payload))
    # A hard link publishes a fully written file, refusing to replace a prior freeze.
    with NamedTemporaryFile(
        dir=folder, prefix="reference-", delete_on_close=False
    ) as file:
        file.write(encode(dict(payload, sha256=digest)))
        file.close()
        os.link(file.name, folder / "frozen.json")
    return digest


def verify(folder, pin):
    payload = json.loads((folder / "frozen.json").read_bytes())
    digest = payload.pop("sha256")
    if payload["protocol_sha256"] != pin or sha(encode(payload)) != digest:
        raise ValueError("Reference or protocol changed.")
    Study.model_validate(payload["study"]).complete()
    return digest


def normalized_box(start, end, size):
    """Top-left origin, thousandths of the displayed page. Allow reverse drags."""
    axes = [
        sorted(round(1000 * min(limit, max(0, v)) / limit) for v in (a, b))
        for a, b, limit in zip(start, end, size, strict=True)
    ]
    return [axes[0][0], axes[1][0], axes[0][1], axes[1][1]]
