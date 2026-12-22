"""Select evidence-backed links. No cross-document matching or release decisions."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

from .assertion import AssertionResult
from .clinical import ClinicalFact, ExtractionResult, Review
from .relation_patterns import Candidate, propose


@dataclass(frozen=True, slots=True)
class LinkDecision:
    candidate: Candidate
    reason: str


@dataclass(frozen=True, slots=True)
class LinkResult:
    extraction: ExtractionResult
    trace: tuple[LinkDecision, ...]
    version: str = "relations-v1"


def _ordered(candidates):
    """Make trace order and the representative of duplicate evidence reproducible."""
    return sorted(
        set(candidates),
        key=lambda c: (
            c.focus,
            c.relation.kind,
            c.relation.target,
            c.relation.method,
            tuple(
                (
                    s.start,
                    s.end,
                    tuple((b.page, b.top, b.left, b.bottom, b.right) for b in s.boxes),
                )
                for s in c.relation.cues
            ),
            c.blocker or "",
        ),
    )


def _select(unique, blocked, assertions, rejected):
    choices = defaultdict(list)
    for c in unique:
        r = c.relation
        if c.focus in blocked or r.target in blocked or c.focus not in assertions:
            rejected[c] = "pending"
        elif c.blocker:
            rejected[c] = c.blocker
        elif r.kind in {"HAS_MEASUREMENT", "HAS_RESULT"}:
            a = assertions[c.focus]
            value = assertions.get(r.target)
            if (
                value is None
                or value.experiencer != a.experiencer
                or a.polarity != "positive"
            ):
                rejected[c] = "unsupported_owner"
            else:
                choices[c.focus, r.kind, r.target].append(c)
        else:
            choices[c.focus, r.kind, r.target].append(c)

    # Collapse evidence for the same edge before comparing competing targets.
    groups = defaultdict(list)
    for (focus, kind, target), support in choices.items():
        key = (focus, kind, target if kind == "HAS_MEASUREMENT" else None)
        groups[key].append(support[0])
        for extra in support[1:]:
            rejected[extra] = "duplicate_support"
    selected = []
    for group in groups.values():
        if len(group) > 1:
            for c in group:
                rejected[c] = "ambiguous_link"
        else:
            selected.extend(group)

    return selected


def _required_reviews(ctx, mentions, assertions, selected, blocked):
    reviews = list(ctx.reviews)

    def withhold(focus, reason):
        blocked.add(focus)
        reviews.append(Review(focus=focus, reason=reason))

    if ctx.source.kind == "pathology":
        attached = {c.focus for c in selected if c.relation.kind == "FOUND_IN_SPECIMEN"}
        for mid in assertions:
            if (
                mentions[mid].entity.kind == "CONDITION"
                and mid not in attached
                and mid not in blocked
            ):
                withhold(mid, "ambiguous_part")

    owners = defaultdict(set)
    for c in selected:
        if c.focus not in blocked and c.relation.kind in {
            "HAS_MEASUREMENT",
            "HAS_RESULT",
        }:
            owners[c.relation.target].add(c.focus)
    for mid in assertions:
        if (
            mentions[mid].entity.kind == "MEASUREMENT"
            and mid not in blocked
            and len(owners[mid]) != 1
        ):
            withhold(mid, "ambiguous_link")

    return reviews


def _resolve(ctx: AssertionResult, candidates: Iterable[Candidate]) -> LinkResult:
    mentions = {m.id: m for m in ctx.mentions}
    blocked = {r.focus for r in ctx.reviews}
    assertions = {d.focus: d.assertion for d in ctx.decisions}
    unique = _ordered(candidates)
    rejected = {}
    selected = _select(unique, blocked, assertions, rejected)
    reviews = _required_reviews(ctx, mentions, assertions, selected, blocked)
    links = defaultdict(list)
    for c in selected:
        if c.focus in blocked or c.relation.target in blocked:
            rejected[c] = "unresolved_endpoint"
        else:
            links[c.focus].append(c.relation)

    facts = tuple(
        ClinicalFact(
            focus=d.focus,
            assertion=d.assertion,
            relations=tuple(
                sorted(
                    links[d.focus],
                    key=lambda r: (mentions[r.target].span.start, r.kind),
                )
            ),
        )
        for d in ctx.decisions
        if d.focus not in blocked
    )
    extraction = ExtractionResult(
        source=ctx.source, mentions=ctx.mentions, facts=facts, reviews=tuple(reviews)
    )
    trace = tuple(LinkDecision(c, rejected.get(c, "accepted")) for c in unique)
    return LinkResult(extraction, trace)


def link(text: str, context: AssertionResult) -> LinkResult:
    """Supply the exact text previously used to obtain this assertion result."""
    return _resolve(context, propose(text, context))
