"""Build both public projections from a single closed synthetic input boundary."""

import json
from datetime import date
from hashlib import sha256
from typing import Literal

from ..demos.reconciliation_demo import load_inputs
from ..extraction.clinical import Record
from ..reconciliation.journey import Event, Review
from ..reconciliation.reconcile import Delivery, history
from .demo import DEMO_SHIFT, HERE, MAP, Lab

MAPPING_PIN = "204c8ed47cda304f58a4b18b5aca5e2cfd07c0fa8749e70f4616d0b5f77f891f"

# Assigned once for this fictional cohort. IDs never depend on sorting, result or revision.
EVENT_IDS = {
    "SYN/lab/LAB-234/S1/CEA1/2039-6": 1,
    "SYN/lab/LAB-234/S2/CEA1/2039-6": 2,
    "SYN/CT-1/finding": 3,
    "SYN/NOTE-1/finding": 4,
    "SYN/NOTE-1/plan": 5,
    "SYN/MAR-1/mar": 6,
    "SYN/EHR-1/code": 7,
    "SYN/PATH-101/A": 8,
    "SYN/PATH-101/B": 9,
    "SYN/PATH-202/A": 10,
    "SYN/SEG-1/STUDY-1/5/volume": 11,
    "SYN/SEG-1/STUDY-1/7/volume": 12,
}
SOURCES = (
    "lab",
    "other_lab",
    "scan",
    "ct",
    "note",
    "mar",
    "code",
    "path",
    "independent",
    "copy",
    "seg",
)
ALLOWED = (*SOURCES, "decimal_error", "amend", "replay")


class Support(Record):
    key: str
    source: str
    revision: int
    kind: str
    status: str | None
    clinical: date
    issued: date
    available: date
    origin: str
    extractor: str
    locator: str
    claim: Event
    role: str
    related: str | None


class Projection(Record):
    event: str
    format: Literal["omop", "fhir"]
    disposition: Literal["projected", "review", "lineage_only", "excluded_by_policy"]
    target: str | None
    report: str | None = None
    status: str | None = None


class Mapping(Record):
    event: str
    system: str
    edition: str
    code: str
    source_id: int
    targets: tuple[int, ...]
    domain: str
    status: str


class Registry(Record):
    policy: str
    eligible: bool
    qualifying: tuple[str, ...]
    lost_support: tuple[str, ...]
    first_qualified: date | None
    refuted: Literal[False]


class Plan(Record):
    patient: Literal["syn-001"]
    birth_year: int
    start: date
    end: date
    events: tuple[Event, ...]
    evidence: tuple[Support, ...]
    projections: tuple[Projection, ...]
    mappings: tuple[Mapping, ...]
    registry: Registry
    reviews: tuple[Review, ...]
    replays: int


def trusted(rows):
    data = load_inputs()
    aliases = []
    for row in rows:
        row = Delivery.model_validate(row)
        name = next((k for k in ALLOWED if data.documents[k] == row), None)
        if not name:
            raise ValueError("untrusted_source")
        aliases.append(name)
    if not aliases:
        raise ValueError("empty_batch")
    return data, tuple(sorted(aliases))


def _event_id(key):
    return f"e{EVENT_IDS[key]}"


def _shift(event):
    return event.model_copy(
        update={
            "key": _event_id(event.key),
            "clinical": event.clinical + DEMO_SHIFT,
            "part": event.part if event.kind in ("pathology", "seg") else None,
        }
    )


def _supports(snapshot, data):
    sources = {
        data.documents[name].report: f"s{i}" for i, name in enumerate(SOURCES, 1)
    }
    revs = {r.key: r for r in snapshot.revisions}
    links = {link.evidence: link for link in snapshot.links}
    ids = {}
    for e in snapshot.evidence:
        report, revision = e.revision.rsplit("/", 1)
        ids[e.key] = f"{sources[report]}-v{revision}-{_event_id(e.claim.key)}"
    if len(set(ids.values())) != len(ids):
        raise ValueError("evidence_collision")
    for e in snapshot.evidence:
        r = revs[e.revision]
        link = links[e.key]
        report, revision = r.key.rsplit("/", 1)
        yield Support(
            key=ids[e.key],
            source=sources[report],
            revision=int(revision),
            kind=r.kind,
            status=r.status,
            clinical=r.clinical + DEMO_SHIFT,
            issued=r.issued + DEMO_SHIFT,
            available=r.available + DEMO_SHIFT,
            origin=e.origin,
            extractor=e.extractor,
            locator=e.locator,
            claim=_shift(e.claim),
            role=link.role,
            related=ids[link.related] if link.related else None,
        )


def _project(e, evidence):
    omop = {"lab": "measurement", "mar": "drug_exposure"}.get(e.kind)
    fhir = {
        "lab": "Observation",
        "mar": "MedicationAdministration",
        "code": "Condition",
        "pathology": "Observation",
    }.get(e.kind)
    status = {"lab": "final", "mar": "completed"}.get(e.kind)
    report = None
    if e.kind == "pathology":
        (owner,) = (s for s in evidence if s.role == "supports" and s.claim == e)
        report = f"DiagnosticReport/{owner.source}"
        status = owner.status
    fallback = "excluded_by_policy" if e.kind == "plan" else "lineage_only"
    yield Projection(
        event=e.key,
        format="omop",
        disposition="projected" if omop else "review" if e.kind == "code" else fallback,
        target=f"{omop}/{e.key[1:]}" if omop else None,
    )
    yield Projection(
        event=e.key,
        format="fhir",
        disposition="projected" if fhir else fallback,
        target=f"{fhir}/{e.key}" if fhir else None,
        report=report,
        status=status,
    )


def _mappings(events):
    systems = {"lab": ("LOINC", "UCUM"), "code": ("ICD10CM",), "mar": ("RxNorm",)}
    for e in events:
        for system in systems.get(e.kind, ()):
            row = MAP[system]
            if row["code"] != (e.unit if system == "UCUM" else e.concept):
                raise ValueError("unsupported_mapping")
            yield Mapping(
                event=e.key, system=system, **dict(row, targets=tuple(row["targets"]))
            )


def prepare(rows, as_of):
    raw = (HERE / "mappings.json").read_bytes()
    if sha256(raw).hexdigest() != MAPPING_PIN or json.loads(raw) != MAP:
        raise ValueError("mapping_drift")
    data, names = trusted(rows)
    lab = Lab.from_bytes(data.documents["lab"].payload)
    h = history(data.select(names), as_of, data.crosswalk)
    if any(
        r.reason not in ("review_multiple_targets", "value_conflict") for r in h.reviews
    ):
        raise ValueError("unsupported_review")
    end = min(as_of, lab.coverage_end)
    if end < lab.coverage_start or any(
        not lab.coverage_start <= r.clinical <= end for r in h.revisions
    ):
        raise ValueError("outside_coverage")
    events = tuple(map(_shift, h.events))
    evidence = tuple(_supports(h, data))
    return Plan(
        patient=h.patient,
        birth_year=lab.birth_year,
        start=lab.coverage_start + DEMO_SHIFT,
        end=end + DEMO_SHIFT,
        events=events,
        evidence=evidence,
        projections=tuple(p for e in events for p in _project(e, evidence)),
        mappings=tuple(_mappings(events)),
        registry=Registry(
            policy=h.policy,
            eligible=h.eligible,
            qualifying=tuple(map(_event_id, h.qualifying)),
            lost_support=tuple(map(_event_id, h.lost_support)),
            first_qualified=h.first_qualified + DEMO_SHIFT
            if h.first_qualified
            else None,
            refuted=h.refuted,
        ),
        reviews=tuple(
            Review(target=_event_id(r.target), reason=r.reason) for r in h.reviews
        ),
        replays=h.replays,
    )
