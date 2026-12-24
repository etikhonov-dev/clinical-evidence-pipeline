"""Restricted, immutable reconciliation records. Keys are local to one patient."""

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import Field, model_validator

from ..extraction.clinical import Assertion, Key, Record

POLICY = "signed-liver-pathology-v1"


class Revision(Record):
    key: str
    kind: Key
    digest: str = Field(repr=False)
    clinical: date
    issued: date
    available: date
    status: Key | None
    predecessor: int | None
    scope: tuple[Key, ...]


class Event(Record):
    key: str
    kind: Literal["pathology", "lab", "plan", "mar", "code", "radiology", "note", "seg"]
    clinical: date
    state: str
    concept: Key
    assertion: Assertion | None = None
    site: Key | None = None
    primary: Key | None = None
    part: Key | None = None
    value: Decimal | None = None
    unit: str | None = None


class Evidence(Record):
    key: str
    revision: str
    extractor: Key
    locator: str
    claim: Event
    origin: Literal["synthetic", "derived"] = "synthetic"


class Link(Record):
    event: str
    evidence: str
    role: Literal["supports", "superseded", "dependent_copy", "contradicts", "withheld"]
    related: str | None = None


class Review(Record):
    target: str
    reason: Key


class Snapshot(Record):
    patient: Key
    as_of: date
    revisions: tuple[Revision, ...]
    evidence: tuple[Evidence, ...]
    events: tuple[Event, ...]
    links: tuple[Link, ...]
    reviews: tuple[Review, ...]
    replays: int = Field(ge=0)
    qualifying: tuple[str, ...]
    policy: Literal["signed-liver-pathology-v1"] = POLICY

    @property
    def eligible(self):
        return bool(self.qualifying)

    @model_validator(mode="after")
    def consistent(self):
        rev = {r.key: r for r in self.revisions}
        events = {e.key: e for e in self.events}
        evidence = {e.key: e for e in self.evidence}
        if (
            len(rev) != len(self.revisions)
            or len(events) != len(self.events)
            or len(evidence) != len(self.evidence)
            or len(self.links) != len(evidence)
            or {link.evidence for link in self.links} != evidence.keys()
        ):
            raise ValueError("invalid_lineage")
        if any(
            not r.clinical <= r.issued <= r.available <= self.as_of
            for r in self.revisions
        ):
            raise ValueError("invalid_revision_clock")
        supported = set()
        for link in self.links:
            e = evidence[link.evidence]
            source = rev.get(e.revision)
            if not source or link.event != e.claim.key:
                raise ValueError("invalid_source")
            if link.related is not None:
                other = evidence.get(link.related)
                if not other or other == e or other.claim.key != link.event:
                    raise ValueError("invalid_related_evidence")
                if link.role in ("superseded", "dependent_copy"):
                    target = rev.get(other.revision)
                    if not target or target.kind != "pathology":
                        raise ValueError("invalid_pathology_link")
                    if link.role == "superseded" and (
                        target.status != "amended"
                        or e.claim.part not in target.scope
                        or target.available < source.available
                        or source.kind != "pathology"
                        or target.key.rsplit("/", 1)[0] != source.key.rsplit("/", 1)[0]
                        or int(target.key.split("/")[-1])
                        <= int(source.key.split("/")[-1])
                    ):
                        raise ValueError("invalid_supersession")
                    if link.role == "dependent_copy" and (
                        source.kind != "copy"
                        or other.claim != e.claim
                        or target.available > source.available
                    ):
                        raise ValueError("invalid_citation")
            if link.role == "supports":
                if (
                    e.claim != events.get(link.event)
                    or source.clinical != e.claim.clinical
                    or source.kind == "copy"
                ):
                    raise ValueError("invalid_support")
                if e.claim.kind == "pathology" and (
                    source.kind != "pathology"
                    or source.status not in ("final", "amended")
                ):
                    raise ValueError("unsigned_pathology")
                supported.add(link.event)
            elif link.role in ("contradicts", "withheld"):
                if link.event in events:
                    raise ValueError("released_conflict")
            elif link.related is None or link.event not in events:
                raise ValueError("unlinked_history")
        if supported != events.keys() or self.qualifying != tuple(
            e.key for e in self.events if qualifies(e)
        ):
            raise ValueError("invalid_registry_support")
        self._check_pathology(evidence)
        return self

    def _check_pathology(self, evidence):
        """Every accepted revision accounts for exactly its declared replacements."""
        reviewed = {review.target for review in self.reviews}
        by_revision = {}
        links = {link.evidence: link for link in self.links}
        for e in evidence.values():
            if e.claim.kind == "pathology" and links[e.key].role != "dependent_copy":
                parts = by_revision.setdefault(e.revision, {})
                if not e.claim.part or e.claim.part in parts:
                    raise ValueError("invalid_pathology_part")
                parts[e.claim.part] = e

        active = {}
        latest = {}
        pathology = [r for r in self.revisions if r.kind == "pathology"]
        for r in sorted(pathology, key=lambda r: int(r.key.rsplit("/", 1)[-1])):
            report, number = r.key.rsplit("/", 1)
            parts = by_revision.get(r.key, {})
            if report in reviewed:
                if parts:
                    raise ValueError("reviewed_pathology_active")
                continue
            previous = latest.get(report)
            if not parts or (
                previous is None and (r.status != "final" or number != "1")
            ):
                raise ValueError("missing_pathology_evidence")
            if previous is not None and (
                r.status != "amended"
                or r.predecessor != previous
                or sorted(r.scope) != sorted(parts)
            ):
                raise ValueError("invalid_amendment")
            for part, item in parts.items():
                key = (report, part)
                if (
                    item.claim.key != f"{report}/{part}"
                    or item.claim.clinical != r.clinical
                ):
                    raise ValueError("invalid_pathology_part")
                if previous is not None:
                    old = active.get(key)
                    if (
                        old is None
                        or old.role != "superseded"
                        or old.related != item.key
                    ):
                        raise ValueError("missing_supersession")
                active[key] = links[item.key]
            latest[report] = int(number)
        if any(link.role != "supports" for link in active.values()):
            raise ValueError("invalid_current_part")


class History(Snapshot):
    first_qualified: date | None
    lost_support: tuple[str, ...]
    # The supported sources have no patient-level exclusion authority.
    refuted: Literal[False] = False
    # Earliest daily witness for each root, including reports later quarantined.
    first_support: tuple[tuple[str, date], ...]

    @model_validator(mode="after")
    def check_history(self):
        roots = dict(self.first_support)
        if (
            len(roots) != len(self.first_support)
            or any(day > self.as_of for day in roots.values())
            or self.first_qualified != min(roots.values(), default=None)
            or self.lost_support != tuple(sorted(roots.keys() - set(self.qualifying)))
        ):
            raise ValueError("invalid_history")
        # A supersession on the same UTC day leaves no qualifying daily snapshot.
        dates = {r.key: r.available for r in self.revisions}
        evidence = {e.key: e for e in self.evidence}
        expected = {}
        for link in self.links:
            e = evidence[link.evidence]
            if link.role not in ("supports", "superseded") or not qualifies(e.claim):
                continue
            day = dates[e.revision]
            if (
                link.role == "superseded"
                and dates[evidence[link.related].revision] == day
            ):
                continue
            expected[link.event] = min(day, expected.get(link.event, day))
        reviewed = {review.target for review in self.reviews}
        if any(roots.get(k) != day for k, day in expected.items()) or any(
            key.rsplit("/", 1)[0] not in reviewed
            for key in roots.keys() - expected.keys()
        ):
            raise ValueError("invalid_historical_support")
        return self


def qualifies(event):
    a = event.assertion
    return (
        event.kind == "pathology"
        and event.concept in {"carcinoma", "adenocarcinoma"}
        and event.site == "liver"
        and event.primary == "colorectal"
        and a is not None
        and a.experiencer == "patient"
        and a.temporality == "current"
        and a.polarity == "positive"
        and a.certainty == "definite"
        and a.adequacy != "insufficient"
    )


class Ledger:
    """Temporary working state. Publish only a complete immutable snapshot."""

    def __init__(self, reviews):
        self.events = {}
        self.evidence = {}
        self.links = {}
        self.reviews = list(reviews)

    def review(self, target, reason):
        self.reviews.append(Review(target=target, reason=reason))

    def record(self, e, role="supports", related=None):
        event = e.claim
        if e.key in self.evidence:
            raise ValueError("duplicate_evidence")
        if role == "supports" and self.events.setdefault(event.key, event) != event:
            raise ValueError("unresolved_event_collision")
        self.evidence[e.key] = e
        self.links[e.key] = Link(
            event=event.key, evidence=e.key, role=role, related=related
        )

    def finish(self, patient, as_of, sources, replays):
        events = tuple(self.events[k] for k in sorted(self.events))
        revisions = tuple(
            Revision(
                key=s.key,
                kind=s.kind,
                digest=s.digest,
                clinical=s.clinical,
                issued=s.issued,
                available=s.available,
                status=s.status,
                predecessor=s.predecessor,
                scope=s.scope,
            )
            for s in sources
        )
        return Snapshot(
            patient=patient,
            as_of=as_of,
            revisions=revisions,
            replays=replays,
            events=events,
            evidence=tuple(self.evidence[k] for k in sorted(self.evidence)),
            links=tuple(self.links[k] for k in sorted(self.links)),
            reviews=tuple(sorted(self.reviews, key=lambda r: (r.target, r.reason))),
            qualifying=tuple(e.key for e in events if qualifies(e)),
        )
