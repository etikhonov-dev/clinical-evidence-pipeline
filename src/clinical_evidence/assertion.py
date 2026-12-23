"""ConText-inspired scope for selected English oncology passages. Restricted trace."""

import re
from dataclasses import dataclass
from itertools import pairwise

from .clinical import Assertion, Mention, Review, Source, Span, Specimen
from .context_rules import BY_FIRST, Axis, CueRule
from .pathology_context import findings
from .rules import Recognition, Token, part_boundaries, tokenize


@dataclass(frozen=True, slots=True)
class Scope:
    span: Span
    header: Span | None
    part: Span | None


@dataclass(frozen=True, slots=True)
class _Clause(Scope):
    tokens: tuple[Token, ...]

    def location(self) -> Scope:
        return Scope(self.span, self.header, self.part)


_HEADER = re.compile(
    r"(?im)^[ \t]*(?P<title>family history|past medical history|history of present illness|"
    r"assessment|impression|final (?:(?:surgical )?pathology |pathologic )?diagnosis|"
    r"diagnosis|plan|oncology visit|current assessment)(?=[ \t]*(?::|$|\r))"
)
_ABBREVIATIONS = {"dr", "mrs", "ms", "mr", "vs"}


def _ahead(tokens, i, starts, breaks):
    """Look for a real new target in the same phrase, including compact sizes."""
    for j in range(i + 1, len(tokens)):
        t = tokens[j]
        if t.start in breaks or t.key in {
            ",",
            ";",
            "!",
            "?",
            "but",
            "although",
            "however",
            "yet",
            "whereas",
        }:
            break
        if t.start in starts:
            return True
        if t.key == ".":
            break
    return False


def _boundary(tokens, i, targets, breaks, current, sizes):
    """Keep list items together unless a fresh predicate starts."""
    word = tokens[i].key
    prev = tokens[i - 1].key if i else ""
    following = tokens[i + 1].key if i + 1 < len(tokens) else ""
    if word == ".":
        # Tokenization produces four tokens for e.g. and i.e.
        for start in (i - 1, i - 3):
            if start >= 0 and tuple(t.key for t in tokens[start : start + 4]) in {
                ("e", ".", "g", "."),
                ("i", ".", "e", "."),
            }:
                return False
        decimal = (
            prev.isdigit()
            and following.isdigit()
            and (
                tokens[i - 1].end == tokens[i].start
                and tokens[i].end == tokens[i + 1].start
            )
        )
        return not (prev in _ABBREVIATIONS or decimal)
    if word in {";", "!", "but", "however", "although", "whereas", "yet"}:
        return True
    if word not in {",", "and", "or"}:
        return False
    if word == "," and following in {
        "positive",
        "negative",
        "now",
        "currently",
        "today",
        "previously",
        "possible",
        "suspected",
    }:
        if prev in {"node", "nodes", "margin", "margins"} and following in {
            "negative",
            "positive",
        }:
            return False
        return _ahead(tokens, i, targets, breaks)
    if following in {
        "but",
        "however",
        "although",
        "previously",
        "now",
        "currently",
        "today",
        "no",
        "negative",
        "positive",
        "patient",
        "mother",
        "father",
        "there",
        "suspected",
        "possible",
    }:
        return True
    if word == "or":
        return False
    if word == "and" and (
        following == "new"
        or (
            following in {"a", "an", "the"}
            and i + 2 < len(tokens)
            and tokens[i + 2].key == "new"
        )
    ):
        return True
    for j, t in enumerate(tokens[i + 1 : i + 7]):
        if t.key in {".", ",", ";", "but", "and", "or"}:
            break
        if j and t.key == "measuring":
            return any(x.start in sizes for x in current)
        if j and t.key in {
            "present",
            "absent",
            "measures",
            "measured",
            "has",
            "had",
        }:
            return True
    return False


def scopes(text: str, source: Source, recognition: Recognition) -> tuple[Scope, ...]:
    """A part span identifies a block, never proof of a specimen link."""
    return tuple(c.location() for c in _clauses(text, source, recognition))


def _clauses(
    text: str, source: Source, recognition: Recognition
) -> tuple[_Clause, ...]:
    if len(text) != source.text_length:
        raise ValueError("source text length mismatch")
    if any(m.span.end > len(text) for m in recognition.mentions):
        raise ValueError("mention outside source")
    if any(
        a.span.start > b.span.start
        for a, b in zip(recognition.mentions, recognition.mentions[1:])
    ):
        raise ValueError("recognition must be in source order")
    ids = {m.id for m in recognition.mentions}
    if len(ids) != len(recognition.mentions) or any(
        re.fullmatch(r"ctx[0-9]+", mid) for mid in ids
    ):
        raise ValueError("duplicate or reserved mention ID")
    headers = {
        m.start("title"): Span(start=m.start("title"), end=m.end("title"))
        for m in _HEADER.finditer(text)
    }
    parts = {
        m.span.start: m.span
        for m in recognition.mentions
        if isinstance(m.entity, Specimen)
    }
    markers = part_boundaries(text) if source.kind == "pathology" else set()
    tokens = tokenize(text)
    targets = {
        m.span.start
        for m in recognition.mentions
        if m.entity.kind in {"CONDITION", "TEST", "DRUG", "MEASUREMENT"}
    }
    sizes = {
        m.span.start
        for m in recognition.mentions
        if m.entity.kind == "MEASUREMENT" and m.entity.unit in {"mm", "cm"}
    }
    breaks = markers | headers.keys() | parts.keys()
    breaks.update(
        b.start
        for a, b in pairwise(tokens)
        if re.search(r"\n[ \t]*\r?\n|\f", text[a.end : b.start])
    )
    result = []
    current = []
    header = part = None

    def flush():
        if current:
            result.append(
                _Clause(
                    Span(start=current[0].start, end=current[-1].end),
                    header,
                    part,
                    tuple(current),
                )
            )
            current.clear()

    for i, t in enumerate(tokens):
        if t.start in headers:
            flush()
            header, part = headers[t.start], None
        if header and (
            t.start < header.end
            or (t.key == ":" and not current and not text[header.end : t.start].strip())
        ):
            continue
        if t.start in markers or t.start in parts:
            flush()
            part = parts.get(t.start)
        if i and tokens[i - 1].start in markers and t.key in ".):":
            current.append(t)
            continue
        if t.start in breaks:
            flush()
        if (
            t.key in {"now", "currently", "previously"}
            and any(x.start in sizes for x in current)
            and _ahead(tokens, i, sizes, breaks)
        ):
            flush()
        # "If eligible, patient was given ..." remains conditional across the comma.
        if t.key == "," and any(x.key == "if" for x in current):
            current.append(t)
            continue
        if _boundary(tokens, i, targets, breaks, current, sizes):
            flush()
            continue
        current.append(t)
        if t.key == "?":
            flush()
    flush()
    return tuple(result)


@dataclass(frozen=True, slots=True)
class CueMatch:
    rule_id: str
    span: Span
    scope: Span
    axis: Axis
    value: str


@dataclass(frozen=True, slots=True)
class AssertionDecision:
    focus: str
    assertion: Assertion
    applied_cues: tuple[CueMatch, ...]
    support: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class AssertionResult:
    source: Source
    mentions: tuple[Mention, ...]
    decisions: tuple[AssertionDecision, ...]
    reviews: tuple[Review, ...]
    scopes: tuple[Scope, ...]
    trace: tuple[tuple[str, CueMatch], ...]
    version: str = "context-v1"


def _triggers(block: _Clause, kind: str):
    keys = tuple(t.key for t in block.tokens)
    i = 0
    while i < len(keys):
        for rule in BY_FIRST.get(keys[i], ()):
            if kind not in rule.targets:
                continue
            if (
                keys[i] == "n0"
                and i
                and re.fullmatch(r"[rycp]*t[0-4][a-d]?", keys[i - 1])
            ):
                continue
            end = i + len(rule.phrase)
            if keys[i:end] == rule.phrase:
                yield (
                    rule,
                    Span(start=block.tokens[i].start, end=block.tokens[end - 1].end),
                )
                i = end
                break
        else:
            i += 1


def _match(rule: CueRule, cue: Span, block: _Clause, mention: Mention):
    if mention.entity.kind not in rule.targets:
        return None
    if cue.end <= mention.span.start and rule.direction != "backward":
        start = next(t.start for t in block.tokens if t.start >= cue.end)
        scope = Span(start=start, end=block.span.end)
    elif cue.start >= mention.span.end and rule.direction != "forward":
        end = next(t.end for t in reversed(block.tokens) if t.end <= cue.start)
        scope = Span(start=block.span.start, end=end)
    else:
        return None
    return CueMatch(rule.id, cue, scope, rule.axis, rule.value)


# Deliberately narrow. A co-occurring verb is insufficient evidence of delivery.
_DELIVERY = re.compile(
    r"(?:(?:the\s+)?patient\s+)?(?:"
    r"oxaliplatin(?:\s+infusion)?\s+(?:was\s+|is\s+)?(?:administered|given)"
    r"|(?:was\s+)?(?:administered|given)\s+oxaliplatin(?:\s+infusion)?)"
    r"(?:\s+(?:today|yesterday|last\s+week))?",
    re.IGNORECASE,
)


def _drug(text, block, properties):
    phrase = text[block.span.start : block.span.end]
    if properties.get("polarity") == "negative":
        properties["intent"] = "unknown"
    if properties.get("intent") == "administered":
        if (
            properties.get("temporality") == "future"
            or properties.get("experiencer") != "patient"
            or not _DELIVERY.fullmatch(phrase)
            or (
                block.header
                and text[block.header.start : block.header.end].casefold() == "plan"
            )
        ):
            return False
        properties.setdefault(
            "temporality",
            "historical" if re.search(r"\bwas\b", phrase, re.IGNORECASE) else "current",
        )
    else:
        properties.setdefault("intent", "unknown")
        properties.setdefault("temporality", "unknown")
    return True


def _interpret(text, block, mention, matches, support):
    properties = {}
    for match in matches:
        if (
            match.axis == "review"
            or properties.setdefault(match.axis, match.value) != match.value
        ):
            return None
    if block.header:
        header = text[block.header.start : block.header.end].casefold()
        if header == "plan" and mention.entity.kind == "CONDITION":
            return None
        default = {
            "family history": ("experiencer", "family"),
            "past medical history": ("temporality", "historical"),
        }.get(header)
        if default and default[0] not in properties:
            properties[default[0]] = default[1]
            matches.append(
                CueMatch("section." + default[1], block.header, block.span, *default)
            )
    properties.setdefault("experiencer", "patient")
    if mention.entity.kind == "DRUG" and not _drug(text, block, properties):
        return None
    if properties.get("adequacy") == "insufficient":
        if "polarity" in properties or "certainty" in properties:
            return None
        properties.update(polarity="unknown", certainty="unknown")
    properties.setdefault(
        "temporality", "unknown" if properties["experiencer"] == "family" else "current"
    )
    properties.setdefault("polarity", "positive")
    properties.setdefault("certainty", "definite")
    ordered = tuple(
        sorted(
            (m for m in matches if m.value == properties.get(m.axis)),
            key=lambda m: m.span.start,
        )
    )
    value = Assertion(**properties, cues=tuple(dict.fromkeys(m.span for m in ordered)))
    return AssertionDecision(mention.id, value, ordered, support)


def _targets(local, derived, blocked, pathology):
    """Keep lexical evidence unchanged. Each supporting word serves one target."""
    consumed = set()
    for finding in pathology:
        support = tuple(
            m.id
            for m in local
            if m.span.start < finding.span.end and m.span.end > finding.span.start
        )
        consumed.update(support)
        if blocked.intersection(support):
            continue
        target = Mention(
            id=f"ctx{len(derived) + 1}",
            span=finding.span,
            entity=finding.entity,
            detectors=("context-v1",),
        )
        derived.append(target)
        if finding.possible:
            axis, value = "certainty", "possible"
        elif finding.polarity == "context":
            yield target, support, []
            continue
        elif finding.polarity:
            axis, value = "polarity", finding.polarity
        else:
            axis, value = "review", finding.review_reason
        cue = CueMatch(
            "pathology." + finding.entity.name + "." + value,
            finding.cue,
            finding.span,
            axis,
            value,
        )
        yield target, support, [cue]
    for m in local:
        if (
            m.id not in consumed
            and m.id not in blocked
            and m.entity.kind in {"CONDITION", "MEASUREMENT", "DRUG", "TEST"}
        ):
            yield m, (), []


def detect_assertions(
    text: str, source: Source, recognition: Recognition
) -> AssertionResult:
    """Supply the exact text and recognition from a single revision.

    Original mentions retain their IDs. Derived pathology mentions follow them.
    Decisions are in source order. The trace also keeps cues for reviewed targets.
    """
    blocks = _clauses(text, source, recognition)
    reviews = list(recognition.reviews)
    blocked = {v.focus for v in reviews}
    decisions = []
    trace = []
    index = 0
    derived = []
    mentions = recognition.mentions
    for block in blocks:
        specific = (
            tuple(findings(text, block.span, block.part))
            if source.kind == "pathology"
            else ()
        )
        # An immediately pre-nominal hedge belongs to the specific finding.
        # It must not also travel backward onto an earlier primary tumor.
        specific_starts = {f.span.start for f in specific}
        adjacent = (
            {
                left.end: right.start
                for left, right in pairwise(block.tokens)
                if right.start in specific_starts
            }
            if specific
            else {}
        )
        triggers = {}
        start = index
        while index < len(mentions) and mentions[index].span.start < block.span.end:
            index += 1
        local = mentions[start:index]
        alternatives = (
            any(t.key == "either" for t in block.tokens)
            and sum(m.entity.kind == "CONDITION" for m in local) > 1
        )
        for m, support, matches in _targets(local, derived, blocked, specific):
            if m.span.start < block.span.start or m.span.end > block.span.end:
                reviews.append(Review(focus=m.id, reason="uncertain_context"))
                continue
            kind = m.entity.kind
            if kind not in triggers:
                triggers[kind] = tuple(
                    (rule, cue)
                    for rule, cue in _triggers(block, kind)
                    if not any(
                        f.span.start <= cue.start and cue.end <= f.span.end
                        for f in specific
                    )
                )
            if kind == "CONDITION" and alternatives:
                reviews.append(Review(focus=m.id, reason="uncertain_context"))
                continue
            matches.extend(
                hit
                for rule, cue in triggers[kind]
                if not (
                    rule.axis == "certainty"
                    and rule.direction == "either"
                    and cue.end in adjacent
                    and adjacent[cue.end] != m.span.start
                )
                if (hit := _match(rule, cue, block, m))
            )
            decision = _interpret(text, block, m, matches, support)
            trace.extend((m.id, match) for match in matches)
            if decision:
                decisions.append(decision)
            else:
                reviews.append(Review(focus=m.id, reason="uncertain_context"))
    positions = {m.id: m.span.start for m in (*mentions, *derived)}
    decisions.sort(key=lambda d: positions[d.focus])
    return AssertionResult(
        source,
        mentions + tuple(derived),
        tuple(decisions),
        tuple(reviews),
        tuple(b.location() for b in blocks),
        tuple(trace),
    )
