"""Independent checks for the closed synthetic release, including persisted policy."""

from ..reconciliation.journey import POLICY
from ..reconciliation.reconcile import history
from .demo import DEMO_SHIFT, MAP, Lab
from .release import EVENT_IDS, SOURCES


def _check(ok):
    if not ok:
        raise ValueError("lineage")


def _public_event(event):
    return event.model_copy(
        update={
            "key": f"e{EVENT_IDS[event.key]}",
            "clinical": event.clinical + DEMO_SHIFT,
            "part": event.part if event.kind in ("pathology", "seg") else None,
        }
    )


def _decisions(plan, snapshot, sources):
    """Require one decision per format, even when neither emits a clinical row."""
    _check(plan.events == tuple(map(_public_event, snapshot.events)))
    _check(
        all(
            r.reason in {"review_multiple_targets", "value_conflict"}
            for r in snapshot.reviews
        )
    )
    _check(
        [(r.target, r.reason) for r in plan.reviews]
        == [(f"e{EVENT_IDS[r.target]}", r.reason) for r in snapshot.reviews]
    )
    decisions = {
        (x.event, x.format): (x.disposition, x.target, x.report, x.status)
        for x in plan.projections
    }
    _check(len(decisions) == len(plan.projections) == 2 * len(snapshot.events))
    mappings = {
        (m.event, m.system): m.model_dump(mode="json", exclude={"event", "system"})
        for m in plan.mappings
    }
    _check(len(mappings) == len(plan.mappings))
    expected = {}
    lineage = ("lineage_only", None, None, None)
    excluded = ("excluded_by_policy", None, None, None)
    active = {
        link.event: link.evidence for link in snapshot.links if link.role == "supports"
    }
    revisions = {e.key: e.revision for e in snapshot.evidence}
    status = {r.key: r.status for r in snapshot.revisions}
    for event in snapshot.events:
        number = EVENT_IDS[event.key]
        key = f"e{number}"
        omop = fhir = lineage
        systems = ()
        match event.kind:
            case "lab":
                omop = ("projected", f"measurement/{number}", None, None)
                fhir = ("projected", f"Observation/{key}", None, "final")
                systems = ("LOINC", "UCUM")
            case "mar":
                omop = ("projected", f"drug_exposure/{number}", None, None)
                fhir = (
                    "projected",
                    f"MedicationAdministration/{key}",
                    None,
                    "completed",
                )
                systems = ("RxNorm",)
            case "code":
                omop = ("review", None, None, None)
                fhir = ("projected", f"Condition/{key}", None, None)
                systems = ("ICD10CM",)
            case "pathology":
                revision = revisions[active[event.key]]
                report = sources[revision.rsplit("/", 1)[0]]
                fhir = (
                    "projected",
                    f"Observation/{key}",
                    f"DiagnosticReport/{report}",
                    status[revision],
                )
            case "plan":
                omop = fhir = excluded
            case "note" | "radiology" | "seg":
                pass
            case _:
                raise ValueError("lineage")
        _check(
            decisions.get((key, "omop")) == omop
            and decisions.get((key, "fhir")) == fhir
        )
        for system in systems:
            _check(
                MAP[system]["code"]
                == (event.unit if system == "UCUM" else event.concept)
            )
            expected[key, system] = MAP[system]
    _check(mappings == expected)


def check_source(plan, rows, cutoff, data):
    """Replay the submitted ledger so even a wholly omitted amendment is visible."""
    snapshot = history(rows, cutoff, data.crosswalk)
    registration = Lab.from_bytes(data.documents["lab"].payload)
    end = min(cutoff, registration.coverage_end)
    _check(
        registration.patient == snapshot.patient
        and plan.birth_year == registration.birth_year
        and plan.start == registration.coverage_start + DEMO_SHIFT
        and plan.end == end + DEMO_SHIFT
        and registration.coverage_start <= end
        and all(
            registration.coverage_start <= r.clinical <= end for r in snapshot.revisions
        )
    )
    registry = plan.registry
    first = snapshot.first_qualified
    _check(
        plan.patient == snapshot.patient
        and plan.replays == snapshot.replays
        and registry.policy == snapshot.policy
        and registry.eligible is snapshot.eligible
        and registry.refuted is snapshot.refuted
        and registry.first_qualified == (first + DEMO_SHIFT if first else None)
        and registry.lost_support
        == tuple(f"e{EVENT_IDS[k]}" for k in snapshot.lost_support)
        and registry.qualifying
        == tuple(f"e{EVENT_IDS[k]}" for k in snapshot.qualifying)
    )
    sources = {
        data.documents[name].report: f"s{i}" for i, name in enumerate(SOURCES, 1)
    }
    _decisions(plan, snapshot, sources)
    revisions = {rev.key: rev for rev in snapshot.revisions}
    ids = {}
    supports = {s.key: s for s in plan.evidence}
    for e in snapshot.evidence:
        report, revision = e.revision.rsplit("/", 1)
        event = f"e{EVENT_IDS[e.claim.key]}"
        source = sources[report]
        key = f"{source}-v{revision}-{event}"
        ids[e.key] = key
        _check(key in supports)
        item = supports[key]
        rev = revisions[e.revision]
        claim = _public_event(e.claim)
        _check(
            item.source == source
            and item.revision == int(revision)
            and item.kind == rev.kind
            and item.status == rev.status
            and item.clinical == rev.clinical + DEMO_SHIFT
            and item.issued == rev.issued + DEMO_SHIFT
            and item.available == rev.available + DEMO_SHIFT
            and item.origin == e.origin
            and item.extractor == e.extractor
            and item.locator == e.locator
            and item.claim == claim
        )
    _check(len(ids) == len(supports) == len(plan.evidence))
    for link in snapshot.links:
        item = supports[ids[link.evidence]]
        _check((item.role, item.related) == (link.role, ids.get(link.related)))


def _same(db, table, expected):
    actual = db.sql(f"select * from audit.{table}").fetchall()
    _check(sorted(actual, key=repr) == sorted(expected, key=repr))


def check_audit(db, p):
    """Compare persisted rows directly, without calling the projection writer."""
    _same(
        db,
        "clinical_event",
        (
            (e.key, e.kind, e.clinical, e.part, e.state, e.concept, e.model_dump_json())
            for e in p.events
        ),
    )
    _same(
        db,
        "evidence",
        (
            (
                s.key,
                s.source,
                s.revision,
                s.kind,
                s.issued,
                s.available,
                s.locator,
                s.extractor,
                s.origin,
                s.model_dump_json(),
            )
            for s in p.evidence
        ),
    )
    _same(
        db,
        "event_evidence",
        ((s.claim.key, s.key, s.role, s.related) for s in p.evidence),
    )
    _same(
        db,
        "projection",
        (
            (x.event, x.format, x.disposition, x.target, x.report, x.status)
            for x in p.projections
        ),
    )
    _same(
        db,
        "mapping_decision",
        (
            (
                m.event,
                m.system,
                m.edition,
                m.code,
                m.source_id,
                list(m.targets),
                m.domain,
                m.status,
            )
            for m in p.mappings
        ),
    )
    _same(db, "review", ((r.target, r.reason) for r in p.reviews))
    r = p.registry
    _same(
        db,
        "registry_decision",
        [
            (
                r.policy,
                r.eligible,
                list(r.qualifying),
                list(r.lost_support),
                r.first_qualified,
                r.refuted,
            )
        ],
    )
    # No accepted event without support, no support for an absent or different claim.
    invalid = db.sql("""
        with support as (
            select l.event_id, s.payload->'claim' as claim, s.source_kind
            from audit.event_evidence l join audit.evidence s using(evidence_id)
            where l.role='supports'
        )
        select count(*) from audit.clinical_event c
        full join support s on c.event_id=s.event_id
        where c.payload is distinct from s.claim or s.source_kind='copy'
    """).fetchone()[0]
    _check(invalid == 0)
    # Recompute the signed-liver-pathology policy from persisted claims.
    evidence = db.sql("""
        select l.event_id, l.role, s.available, replacement.available
        from audit.event_evidence l join audit.evidence s using(evidence_id)
        left join audit.evidence replacement on replacement.evidence_id=l.related
        where l.role in ('supports','superseded') and s.source_kind='pathology'
          and (s.payload->>'status') in ('final','amended')
          and (s.payload->>'$.claim.kind')='pathology'
          and (s.payload->>'$.claim.state')='positive'
          and (s.payload->>'$.claim.concept') in ('carcinoma','adenocarcinoma')
          and (s.payload->>'$.claim.site')='liver'
          and (s.payload->>'$.claim.primary')='colorectal'
          and (s.payload->>'$.claim.assertion.experiencer')='patient'
          and (s.payload->>'$.claim.assertion.temporality')='current'
          and (s.payload->>'$.claim.assertion.polarity')='positive'
          and (s.payload->>'$.claim.assertion.certainty')='definite'
          and (s.payload->>'$.claim.assertion.adequacy')<>'insufficient'
    """).fetchall()
    current = {key for key, role, _, _ in evidence if role == "supports"}
    ever = [
        (key, day)
        for key, role, day, end in evidence
        if role == "supports" or (end and day < end)
    ]
    lost = {key for key, _ in ever} - current
    _check(
        r.policy == POLICY
        and r.refuted is False
        and r.eligible is bool(current)
        and sorted(r.qualifying) == sorted(current)
        and sorted(r.lost_support) == sorted(lost)
        and r.first_qualified == min((day for _, day in ever), default=None)
    )
