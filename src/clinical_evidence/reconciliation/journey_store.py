"""Internal, unshifted synthetic snapshots. Never use as a publication directory."""

import json
from hashlib import sha256

import duckdb

from ..publication.demo import MAPPING_BYTES
from .journey import History

TABLES = {
    "release_manifest": """snapshot varchar primary key, patient varchar, as_of date,
        policy varchar, mapping_sha256 varchar, replays integer, snapshot_sha256 varchar""",
    "source_revision": """snapshot varchar, revision varchar, kind varchar, clinical date,
        issued date, available date, status varchar, predecessor integer, scope varchar[],
        payload_sha256 varchar, primary key(snapshot,revision)""",
    "clinical_event": """snapshot varchar, event_id varchar, kind varchar, clinical date,
        state varchar, concept varchar, part varchar, site varchar, primary_origin varchar,
        amount varchar, unit varchar, assertion json, primary key(snapshot,event_id)""",
    "clinical_evidence": """snapshot varchar, evidence_id varchar, revision varchar,
        origin varchar, extractor varchar, locator varchar, claim json,
        primary key(snapshot,evidence_id),
        foreign key(snapshot,revision) references source_revision(snapshot,revision)""",
    "event_evidence": """snapshot varchar, event_id varchar, evidence_id varchar,
        role varchar, related varchar, primary key(snapshot,evidence_id),
        foreign key(snapshot,evidence_id) references clinical_evidence(snapshot,evidence_id)""",
    "review_queue": """snapshot varchar, target varchar, reason varchar""",
    "first_support": """snapshot varchar, event_id varchar, first_day date,
        primary key(snapshot, event_id)""",
    "registry_decision": """snapshot varchar primary key, eligible boolean,
        first_qualified date, qualifying varchar[], lost_support varchar[], refuted boolean""",
}


def _insert(db, name, s):
    def put(table, *values):
        params = [name, *values]
        db.execute(
            f"insert into {table} values ({','.join('?' for _ in params)})", params
        )

    raw = json.dumps(
        s.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
    ).encode()
    put(
        "release_manifest",
        s.patient,
        s.as_of,
        s.policy,
        sha256(MAPPING_BYTES).hexdigest(),
        s.replays,
        sha256(raw).hexdigest(),
    )
    for r in s.revisions:
        put(
            "source_revision",
            r.key,
            r.kind,
            r.clinical,
            r.issued,
            r.available,
            r.status,
            r.predecessor,
            list(r.scope),
            r.digest,
        )
    for e in s.events:
        put(
            "clinical_event",
            e.key,
            e.kind,
            e.clinical,
            e.state,
            e.concept,
            e.part,
            e.site,
            e.primary,
            str(e.value) if e.value is not None else None,
            e.unit,
            e.assertion.model_dump_json() if e.assertion else None,
        )
    for item in s.evidence:
        put(
            "clinical_evidence",
            item.key,
            item.revision,
            item.origin,
            item.extractor,
            item.locator,
            item.claim.model_dump_json(),
        )
    for link in s.links:
        put("event_evidence", link.event, link.evidence, link.role, link.related)
    for event, day in s.first_support:
        put("first_support", event, day)
    for review in s.reviews:
        put("review_queue", review.target, review.reason)
    put(
        "registry_decision",
        s.eligible,
        s.first_qualified,
        list(s.qualifying),
        list(s.lost_support),
        s.refuted,
    )


def write(snapshots, out):
    """Create once. A single transaction covers all tables and snapshots."""
    checked = {name: History.model_validate(s) for name, s in snapshots.items()}
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    with duckdb.connect(str(out / "journey.duckdb")) as db:
        db.execute("begin transaction")
        for table, ddl in TABLES.items():
            db.execute(f"create table {table} ({ddl})")
        for name, s in checked.items():
            _insert(db, name, s)
        db.execute("commit")
