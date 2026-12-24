"""Interpret each source independently, then apply signed, part-scoped replacements."""

import re

from ..extraction.assertion import detect_assertions
from ..extraction.clinical import Source
from ..extraction.relations import link
from ..extraction.rules import recognize
from .journey import Event, Evidence


def _graph(row):
    text = row.payload.decode()
    source = Source(
        document_id=row.source,
        revision=row.revision,
        kind=row.kind,
        origin="synthetic",
        text_length=len(text),
        extractor_version="rules-v1",
    )
    return link(
        text, detect_assertions(text, source, recognize(text, source))
    ).extraction


# Reconciliation accepts complete, single-line biopsy interpretations only.
# Keep the original text untouched for NLP and character locators.
_PART = re.compile(
    r"(?P<part>[A-Z])\.\s+(?:liver|colon),?\s+(?:(?:core|wedge)\s+)?biopsy:\s*"
    r"(?:(?P<negative>negative for)|(?P<insufficient>insufficient tissue to assess for)"
    r"|(?P<modifier>possible|metastatic))?\s*"
    r"(?P<concept>(?:adeno)?carcinoma)(?:\s+of colorectal origin)?\.?",
    re.IGNORECASE | re.ASCII,
)


def _complete(text, claims):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if lines and lines[0].casefold() == "final diagnosis":
        lines.pop(0)
    seen = set()
    for line in lines:
        match = _PART.fullmatch(line)
        if not match:
            return False
        key = match["part"].upper()
        if key in seen or key not in claims:
            return False
        seen.add(key)
        event = claims[key].claim
        if event.concept != match["concept"].lower():
            return False
        if bool(match["negative"]) != (event.state == "negative"):
            return False
        if bool(match["insufficient"]) != (event.state == "insufficient"):
            return False
        if (
            match["modifier"] or ""
        ).lower() == "possible" and event.state == "positive":
            return False
    return seen == claims.keys()


def _claims(row):
    try:
        graph = _graph(row)
    except UnicodeDecodeError:
        return {}
    if graph.reviews:
        return {}
    mentions = {m.id: m for m in graph.mentions}
    claims = {}
    for fact in graph.facts:
        focus = mentions[fact.focus]
        a = fact.assertion
        edges = {r.kind: mentions[r.target].entity for r in fact.relations}
        site = edges.get("LOCATED_IN")
        primary = edges.get("HAS_PRIMARY_ORIGIN")
        parent = edges.get("FOUND_IN_SPECIMEN")
        part = None
        kind = row.kind
        if focus.entity.kind == "CONDITION" and a.experiencer == "patient":
            state = (
                "insufficient"
                if a.adequacy == "insufficient"
                else a.certainty
                if a.certainty != "definite"
                else a.polarity
            )
            slot = "finding"
            if kind == "pathology":
                if (
                    not parent
                    or parent.part == "unmarked"
                    or focus.entity.name not in {"carcinoma", "adenocarcinoma"}
                ):
                    return {}
                part = slot = parent.part
                if site and parent.site != "unspecified" and site.site != parent.site:
                    return {}
        elif (
            focus.entity.kind == "DRUG"
            and kind == "note"
            and a.intent == "planned"
            and a.polarity == "positive"
            and a.experiencer == "patient"
        ):
            kind = slot = "plan"
            state = a.intent
        else:
            return {}
        if slot in claims:
            return {}
        event = Event(
            key=f"{row.report}/{slot}",
            kind=kind,
            clinical=row.clinical,
            state=state,
            concept=focus.entity.name,
            assertion=a,
            part=part,
            site=site.site if site else None,
            primary=primary.site if primary else None,
        )
        claims[slot] = Evidence(
            key=f"{row.key}/{slot}",
            revision=row.key,
            claim=event,
            extractor="rules-v1.assertions-v1.relations-v1",
            locator=f"chars/{focus.span.start}/{focus.span.end}",
        )
    if row.kind == "pathology" and not _complete(row.payload.decode(), claims):
        return {}
    return claims


def narrative(rows, ledger):
    row = rows[0]
    if row.kind != "pathology":
        claims = _claims(row)
        if not claims:
            ledger.review(row.report, "unresolved_narrative")
        for claim in claims.values():
            ledger.record(claim)
        return
    # Stage the entire chain. A bad patch must never leave the old positive active.
    active = {}
    replaced = {}
    history = []
    previous = None
    for current in rows:
        if current.status == "amended":
            if not previous or current.predecessor != previous.revision:
                return ledger.review(row.report, "missing_predecessor")
            if (
                current.clinical != row.clinical
                or current.issued < previous.issued
                or current.available < previous.available
            ):
                return ledger.review(row.report, "incompatible_revision")
        elif current.status != "final" or previous or current.revision != 1:
            return ledger.review(row.report, "unsupported_revision")
        claims = _claims(current)
        if not claims:
            return ledger.review(row.report, "unresolved_pathology")
        if previous:
            if (
                sorted(current.scope) != sorted(claims)
                or not claims.keys() <= active.keys()
            ):
                return ledger.review(row.report, "ambiguous_scope")
            for part, new in claims.items():
                old = active[part]
                if (
                    old.claim.site
                    and new.claim.site
                    and old.claim.site != new.claim.site
                ):
                    return ledger.review(row.report, "incompatible_revision")
                replaced[old.key] = new.key
        active.update(claims)
        history.extend(claims.values())
        previous = current
    for e in history:
        if e.key in replaced:
            ledger.record(e, "superseded", replaced[e.key])
        else:
            ledger.record(e)


def dependent_copy(row, ledger, by_key):
    target = f"{row.issuer}/{row.parent}/{row.parent_revision}/{row.part}"
    parent = ledger.evidence.get(target)
    if (
        not parent
        or by_key[parent.revision].kind != "pathology"
        or by_key[parent.revision].available > row.available
    ):
        return ledger.review(row.report, "missing_parent")
    # Explicit trusted citation. The payload supplies no independent assertion.
    ledger.record(
        Evidence(
            key=f"{row.key}/citation",
            revision=row.key,
            claim=parent.claim,
            extractor="citation-v1",
            locator="/parent",
            origin="derived",
        ),
        "dependent_copy",
        target,
    )
