"""Generate local evidence over assertion scopes in one restricted source revision."""

import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass

from .assertion import AssertionResult
from .clinical import Mention, Relation, Span


@dataclass(frozen=True, slots=True)
class Candidate:
    focus: str
    relation: Relation
    blocker: str | None = None


def _edge(owner, kind, target, method, *cues, blocker=None):
    return Candidate(
        owner.id,
        Relation(
            kind=kind, target=target.id, method=method, cues=cues or (target.span,)
        ),
        blocker,
    )


def _local_mentions(ctx):
    """Derived margin and node findings follow original mentions in storage."""
    ordered = sorted(ctx.mentions, key=lambda m: (m.span.start, -m.span.end, m.id))
    i = 0
    for scope in ctx.scopes:
        local = []
        while i < len(ordered) and ordered[i].span.start < scope.span.end:
            m = ordered[i]
            i += 1
            if scope.span.start <= m.span.start and m.span.end <= scope.span.end:
                local.append(m)
        yield scope, local


_AMBIGUOUS = re.compile(
    r"\b(?:one\s+of\s+(?:(?:the|these)\s+)?(?:[\w-]+\s+){0,3}(?:specimens|parts|biopsies|samples|them)"
    r"|(?:both|one|either)\s+(?:parts?|specimens?|samples?|biopsies)"
    r"|(?:unclear|unknown)\s+which\s+(?:part|specimen)"
    r"|(?:part|specimen)\s+(?:cannot|could\s+not|is\s+unclear|unknown|not\s+identified)"
    r"|(?:part|specimen)s?\s+[a-z0-9]+\s+(?:or|and)\s+[a-z0-9]+)\b",
    re.IGNORECASE,
)
_ALTERNATIVES = re.compile(r"\b([A-Z]|\d+)\s+(?i:or)\s+([A-Z]|\d+)\b")
_REFERENCE = re.compile(r"\b(?:part|specimen)\s+([A-Z]|\d+)\b", re.IGNORECASE)
_QUALIFICATION = re.compile(
    r"\b(?:(?:the\s+)?(?:involved\s+)?(?:part|specimen)\b|(?:it is )?(?:unclear|unknown) which\b)",
    re.IGNORECASE,
)


def _ambiguous(phrase, part, labels):
    return (
        _AMBIGUOUS.search(phrase)
        or any(p.upper() != part for p in _REFERENCE.findall(phrase))
        or any(
            match[1] in labels
            and match[2] in labels
            and match[1] != match[2]
            and not re.search(
                r"\b(?:grade|stage)\s+$", phrase[: match.start()], re.IGNORECASE
            )
            for match in _ALTERNATIVES.finditer(phrase)
        )
    )


def _retractions(text, scopes, parents, labels):
    # One pass per document. A later retraction applies only in its own part.
    last = {}
    for i, scope in enumerate(scopes):
        parent = parents.get(scope.part)
        if parent and _QUALIFICATION.search(text, scope.span.start, scope.span.end):
            phrase = text[scope.span.start : scope.span.end]
            if _ambiguous(phrase, parent.entity.part, labels):
                last[scope.part] = i
    return last


def _specimen(owner: Mention, parent: Mention, ambiguous: bool):
    return _edge(
        owner,
        "FOUND_IN_SPECIMEN",
        parent,
        "specimen-block-v1",
        blocker="ambiguous_part" if ambiguous else None,
    )


_SIZE_AFTER = re.compile(
    r"(?:(?:previously|now|currently) )?(?:measures?|measuring|measured|of|:)"
    r"|previously|now|currently",
    re.IGNORECASE,
)
_COMPARISON = re.compile(
    r"(?:previously|now|currently)(?: (?:measures?|measured|measuring))?", re.IGNORECASE
)


def _words(text, start, end):
    return " ".join(text[start:end].casefold().split())


def _single(text, local):
    conditions = [m for m in local if m.entity.kind == "CONDITION"]
    if len(conditions) != 1:
        return None
    owner = conditions[0]
    if owner.entity.name in {"margin_involvement", "nodal_spread"}:
        return None
    surface = text[owner.span.start : owner.span.end].casefold()
    if surface.endswith("s") and surface != "metastasis":
        return None
    return owner


def _direct_size(text, owner, value, local):
    if value.span.end <= owner.span.start:
        between = text[value.span.end : owner.span.start].strip()
        if not between or any(
            m.entity.kind == "ANATOMY"
            and value.span.end <= m.span.start
            and m.span.end <= owner.span.start
            and text[m.span.start : m.span.end] == between
            for m in local
        ):
            return _edge(owner, "HAS_MEASUREMENT", value, "size-modifier-v1")
    predicate_start = owner.span.end
    for m in local:
        if (
            m.entity.kind == "ANATOMY"
            and owner.span.end <= m.span.start
            and m.span.end <= value.span.start
            and _words(text, owner.span.end, m.span.start)
            in {"in", "in the", "within", "within the"}
        ):
            predicate_start = m.span.end
            break
    if predicate_start < value.span.start and _SIZE_AFTER.fullmatch(
        _words(text, predicate_start, value.span.start)
    ):
        return _edge(
            owner,
            "HAS_MEASUREMENT",
            value,
            "size-predicate-v1",
            Span(start=owner.span.end, end=value.span.start),
        )


def _size(text, scope, local, previous, assertions):
    values = [
        m
        for m in local
        if m.entity.kind == "MEASUREMENT" and m.entity.unit in {"mm", "cm"}
    ]
    if len(values) != 1:
        return None
    value = values[0]
    if owner := _single(text, local):
        if previous:
            prior, items, _ = previous
            # A trailing size after "a lesion and a metastasis" can modify the pair.
            if (
                text[prior.span.end : scope.span.start].strip().casefold() == "and"
                and any(m.entity.kind == "CONDITION" for m in items)
                and not any(m.entity.kind == "MEASUREMENT" for m in items)
                and value.span.start > owner.span.end
            ):
                return None
        return _direct_size(text, owner, value, local)

    if not previous or any(m.entity.kind == "CONDITION" for m in local):
        return None
    prior, _, anchor = previous
    if not anchor or anchor.relation.method == "comparison-continuation-v1":
        return None
    before = assertions.get(anchor.relation.target)
    after = assertions.get(value.id)
    owner_claim = assertions.get(anchor.focus)
    if not (before and after and owner_claim):
        return None
    if (
        value.span.end != scope.span.end
        or scope.part != prior.part
        or scope.header != prior.header
        or before.experiencer != owner_claim.experiencer
        or {before.temporality, after.temporality} != {"current", "historical"}
        or not re.fullmatch(
            r"[ \t]*(?:,|and)?[ \t]*",
            text[prior.span.end : scope.span.start],
            re.IGNORECASE,
        )
        or not _COMPARISON.fullmatch(_words(text, scope.span.start, value.span.start))
    ):
        return None
    return Candidate(
        anchor.focus,
        Relation(
            kind="HAS_MEASUREMENT",
            target=value.id,
            method="comparison-continuation-v1",
            cues=(Span(start=scope.span.start, end=value.span.start),),
        ),
    )


_ORIGIN = re.compile(r"\s+(origin)\b", re.IGNORECASE)


def _local_anatomy(text, scope, local, decisions):
    # Index the neighboring typed mentions. Do not join all pairs in a document.
    relevant = [m for m in local if m.entity.kind in {"ANATOMY", "CONDITION"}]
    for i, owner in enumerate(relevant):
        if owner.id not in decisions or owner.entity.kind != "CONDITION":
            continue
        if owner.entity.name in {"margin_involvement", "nodal_spread"}:
            continue
        if i and relevant[i - 1].entity.kind == "ANATOMY":
            left = relevant[i - 1]
            gap = _words(text, left.span.end, owner.span.start)
            if left.entity.site not in {"node", "margin", "colorectal"} and gap in {
                "",
                "suspicious for",
                "concerning for",
                "suggestive of",
            }:
                yield _edge(
                    owner,
                    "LOCATED_IN",
                    left,
                    "anatomy-modifier-v1",
                    Span(start=left.span.start, end=owner.span.end),
                )
        if i + 1 >= len(relevant) or relevant[i + 1].entity.kind != "ANATOMY":
            continue
        right = relevant[i + 1]
        gap = _words(text, owner.span.end, right.span.start)
        origin = _ORIGIN.match(text, right.span.end, scope.span.end)
        if origin:
            assertion = decisions[owner.id].assertion
            supported = (
                gap == "of"
                and not text[origin.end() : scope.span.end].strip()
                and right.entity.site not in {"node", "margin"}
                and assertion.polarity == "positive"
                and assertion.certainty == "definite"
            )
            yield _edge(
                owner,
                "HAS_PRIMARY_ORIGIN",
                right,
                "explicit-origin-v1",
                Span(start=origin.start(1), end=origin.end(1)),
                blocker=None if supported else "unsupported_origin",
            )
        elif gap in {"in", "in the", "within", "within the"}:
            yield _edge(
                owner,
                "LOCATED_IN",
                right,
                "anatomy-preposition-v1",
                Span(start=owner.span.end, end=right.span.start),
            )


def _anatomy(text, scope, local, parent, sites, decisions):
    from .rules import _refines

    site = sites.get(parent.span.end) if parent else None
    if site and site.entity.site in {"node", "margin"}:
        site = None
    by_id = {m.id: m for m in local}
    use_local = set()
    for edge in _local_anatomy(text, scope, local, decisions):
        if site and edge.relation.kind == "LOCATED_IN":
            target = by_id[edge.relation.target]
            if _refines(target.entity, site.entity):
                use_local.add(edge.focus)
            elif _refines(site.entity, target.entity):
                continue
            # Incompatible sites stay separate so the resolver rejects both.
        yield edge
    if site:
        for m in local:
            if (
                m.id in decisions
                and m.id not in use_local
                and m.entity.kind == "CONDITION"
                and m.entity.name not in {"margin_involvement", "nodal_spread"}
            ):
                yield _edge(m, "LOCATED_IN", site, "specimen-site-v1", parent.span)


def _labs(text, local):
    # A wrapped sentence can share an assertion scope. Lab values require a row.
    row = []
    for m in local:
        if m.entity.kind not in {"TEST", "MEASUREMENT"}:
            continue
        if row and re.search(r"[\r\n]", text[row[-1].span.end : m.span.start]):
            yield from _lab_row(text, row)
            row = []
        row.append(m)
    if row:
        yield from _lab_row(text, row)


def _lab_row(text, local):
    tests = [m for m in local if m.entity.kind == "TEST"]
    values = [
        m for m in local if m.entity.kind == "MEASUREMENT" and m.entity.unit == "ng/mL"
    ]
    if len(tests) != 1 or len(values) != 1:
        return
    test, value = tests[0], values[0]
    if test.span.end < value.span.start and re.fullmatch(
        r"[ \t\u00a0]*[:=]?[ \t\u00a0]*", text[test.span.end : value.span.start]
    ):
        yield _edge(
            test,
            "HAS_RESULT",
            value,
            "lab-row-v1",
            Span(start=test.span.start, end=value.span.end),
        )


def propose(text: str, ctx: AssertionResult) -> Iterator[Candidate]:
    if len(text) != ctx.source.text_length:
        raise ValueError("source text length mismatch")
    decisions = {d.focus: d for d in ctx.decisions}
    parents = {m.span: m for m in ctx.mentions if m.entity.kind == "SPECIMEN"}
    sites = {m.span.end: m for m in ctx.mentions if m.entity.kind == "ANATOMY"}
    counts = Counter(m.entity.part for m in parents.values())
    blocked = {r.focus for r in ctx.reviews}
    assertions = {d.focus: d.assertion for d in ctx.decisions if d.focus not in blocked}
    retractions = _retractions(text, ctx.scopes, parents, counts)
    previous = None
    for i, (scope, local) in enumerate(_local_mentions(ctx)):
        size = _size(text, scope, local, previous, assertions)
        if size:
            yield size
        previous = scope, local, size
        times = {
            (m.span.start, m.span.end): m for m in local if m.entity.kind == "TEMPORAL"
        }
        parent = parents.get(scope.part)
        yield from _anatomy(text, scope, local, parent, sites, decisions)
        yield from _labs(text, local)
        ambiguous = parent and (
            counts[parent.entity.part] > 1
            or retractions.get(scope.part, -1) > i
            or _ambiguous(
                text[scope.span.start : scope.span.end], parent.entity.part, counts
            )
        )
        for m in local:
            if m.id not in decisions:
                continue
            for cue in decisions[m.id].applied_cues:
                if cue.axis == "temporality" and (
                    target := times.get((cue.span.start, cue.span.end))
                ):
                    yield _edge(m, "OCCURRED_AT", target, "assertion-time-v1")
            if (
                parent
                and m.entity.kind == "CONDITION"
                and ctx.source.kind == "pathology"
            ):
                yield _specimen(m, parent, ambiguous)
