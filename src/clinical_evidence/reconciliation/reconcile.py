"""One trusted synthetic patient per batch. Source clock, before release shifting."""

from collections import defaultdict
from datetime import date
from hashlib import sha256
from typing import Literal, Self

from pydantic import Field, model_validator

from ..extraction.clinical import Key, Record
from ..publication.demo import MAP
from .journey import Event, Evidence, Ledger, Review
from .journey_measurements import lab_key, laboratory, segmentation
from .journey_text import dependent_copy, narrative


class Delivery(Record):
    issuer: Key
    subject: Key = Field(repr=False, exclude=True)
    source: Key
    revision: int = Field(ge=1)
    kind: Literal[
        "lab", "ocr", "pathology", "copy", "note", "radiology", "mar", "code", "seg"
    ]
    clinical: date
    issued: date
    available: date
    received: date
    payload: bytes = Field(repr=False, exclude=True, min_length=1)
    status: Literal["final", "amended", "preliminary"] | None = None
    predecessor: int | None = Field(default=None, ge=1)
    scope: tuple[Key, ...] = ()
    accession: str | None = Field(
        default=None, pattern=r"^[A-Za-z0-9][A-Za-z0-9-]{0,63}$"
    )
    specimen: Key | None = None
    result: Key | None = None
    parent: Key | None = None
    parent_revision: int | None = Field(default=None, ge=1)
    part: Key | None = None

    @property
    def digest(self):
        return sha256(self.payload).hexdigest()

    @property
    def report(self):
        return f"{self.issuer}/{self.source}"

    @property
    def key(self):
        return f"{self.report}/{self.revision}"

    @model_validator(mode="after")
    def valid(self) -> Self:
        if not self.clinical <= self.issued <= self.available <= self.received:
            raise ValueError("invalid_source_clock")
        groups = [
            (self.kind in ("lab", "ocr"), (self.accession, self.specimen, self.result)),
            (self.kind == "copy", (self.parent, self.parent_revision, self.part)),
            (self.kind == "pathology", (self.status,)),
        ]
        for needed, fields in groups:
            if any((v is not None) != needed for v in fields):
                raise ValueError("invalid_source_identity")
        if self.status != "amended" and (self.scope or self.predecessor is not None):
            raise ValueError("unexpected_patch")
        return self


class Crosswalk(Record):
    patient: Key
    entries: tuple[tuple[Key, Key, Key], ...] = Field(repr=False, exclude=True)


def select(deliveries, as_of, crosswalk):
    """Quarantine the whole report on an identity or revision collision."""
    if type(as_of) is not date:
        raise ValueError("invalid_cutoff")
    walk = Crosswalk.model_validate(crosswalk)
    aliases = defaultdict(set)
    for issuer, local, patient in walk.entries:
        aliases[issuer, local].add(patient)
    groups = defaultdict(list)
    for item in deliveries:
        row = Delivery.model_validate(item)
        if row.available <= as_of:
            groups[row.report].append(row)
    visible = []
    reviews = []
    replays = 0
    for report, rows in sorted(groups.items()):
        # A retained replay attests to first availability. Count subsequent
        # transport deliveries only once their receipt is visible.
        delivered = [r for r in rows if r.received <= as_of]
        observed = {r.revision for r in delivered}
        # If only archived replays survive, require agreement on the original.
        rows = delivered + [r for r in rows if r.revision not in observed]
        if any(aliases[r.issuer, r.subject] != {walk.patient} for r in rows):
            reviews.append(Review(target=report, reason="identity_conflict"))
            continue
        versions = {}
        for r in sorted(rows, key=lambda x: (x.revision, x.received)):
            first = versions.setdefault(r.revision, r)
            if first != r.model_copy(update={"received": first.received}):
                reviews.append(Review(target=report, reason="revision_collision"))
                break
        else:
            replays += len(delivered) - len(observed)
            visible.extend(versions.values())
    return tuple(visible), replays, tuple(reviews)


def coded(row, ledger):
    code = row.kind == "code"
    mapping = MAP["ICD10CM" if code else "RxNorm"]
    if row.payload != mapping["code"].encode():
        return ledger.review(row.report, "unsupported_code")
    event = Event(
        key=f"{row.report}/{row.kind}",
        kind=row.kind,
        clinical=row.clinical,
        concept=mapping["code"],
        state=mapping["code"] if code else "administered",
    )
    ledger.record(
        Evidence(
            key=f"{row.key}/code",
            revision=row.key,
            claim=event,
            extractor="structured-v1",
            locator="/code",
        )
    )
    if mapping["status"] != "standard":
        ledger.review(event.key, mapping["status"])


def reconcile(deliveries, as_of, crosswalk):
    sources, replays, reviews = select(deliveries, as_of, crosswalk)
    ledger = Ledger(reviews)
    reports = defaultdict(list)
    for row in sources:
        reports[row.report].append(row)
    copies = []
    labs = defaultdict(list)
    for report, rows in reports.items():
        row = rows[0]
        if len({s.kind for s in rows}) != 1 or (
            row.kind != "pathology" and (len(rows) > 1 or row.revision != 1)
        ):
            ledger.review(report, "unsupported_revision")
        elif row.kind in ("pathology", "radiology", "note"):
            narrative(rows, ledger)
        elif row.kind == "copy":
            copies.append(row)
        elif row.kind in ("code", "mar"):
            coded(row, ledger)
        elif row.kind in ("lab", "ocr"):
            labs[lab_key(row)].append(row)
        elif row.kind == "seg":
            segmentation(row, ledger)
    for group in labs.values():
        laboratory(group, crosswalk.patient, ledger)
    by_key = {r.key: r for r in sources}
    for row in copies:
        dependent_copy(row, ledger, by_key)
    return ledger.finish(crosswalk.patient, as_of, sources, replays)


def history(deliveries, as_of, crosswalk):
    """Small-batch reconstruction at every visible delivery day, including gaps."""
    from .journey import History

    if type(as_of) is not date:
        raise ValueError("invalid_cutoff")
    rows = tuple(Delivery.model_validate(r) for r in deliveries)
    days = sorted({d for r in rows for d in (r.available, r.received) if d < as_of})
    previous = {}
    for day in [*days, as_of]:
        snapshot = reconcile(rows, day, crosswalk)
        for key in snapshot.qualifying:
            previous.setdefault(key, day)
    return History(
        **dict(snapshot),
        first_support=tuple(sorted(previous.items())),
        first_qualified=min(previous.values(), default=None),
        lost_support=tuple(sorted(previous.keys() - set(snapshot.qualifying))),
    )
