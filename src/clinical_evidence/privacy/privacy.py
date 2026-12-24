"""Restricted synthetic text transformations. No automatic release of arbitrary notes."""

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Literal

from pydantic import Field, field_validator

from ..extraction.clinical import Key, Record, Span
from ..extraction.rules import specialized

Category = Literal[
    "PATIENT",
    "PROVIDER",
    "RELATIVE",
    "FACILITY",
    "DOB",
    "DATE",
    "MRN",
    "ACCESSION",
    "PHONE",
    "EMAIL",
    "PHI",
    "ADDRESS",
    "URL",
    "AGE",
    "ID",
    "LOCATION",
]


class Blocked(ValueError):
    """Only fixed reason codes may cross the boundary."""


class Identity(Record):
    patient: Key
    days: int = Field(ge=-365, le=365, repr=False)

    @field_validator("days")
    @classmethod
    def nonzero(cls, value):
        if not value:
            raise ValueError("unshifted policy")
        return value


def resolve(crosswalk, issuer: str, local_id: str) -> Identity:
    identity = crosswalk.get((issuer, local_id))
    if not issuer or not local_id or not isinstance(identity, Identity):
        raise Blocked("unknown_identity")
    return Identity.model_validate(identity)


class Detection(Record):
    category: Category
    span: Span
    detector: Key


class Region(Record):
    category: Category
    span: Span
    detectors: tuple[Key, ...]


# Capture group 1 is the sensitive interval. Restrict name fields to a line.
_DATE = r"(?<!\w)(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4})(?!\w)"
_STAMP = r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?"
_LONG_DATE = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?\s+\d{1,2},?\s+\d{4}\b"
_ID_FIELD = r"\b(?:\s+(?:number\b|no\b\.?|id\b))?(?:\s*[:#=]+\s*|\s+)(?!number\b|no\b|id\b)(\([\w-]+\)|[\w-]+(?:[./][\w-]+)*)"


def _compact(value):
    if not isinstance(value, str):
        raise Blocked("invalid_dictionary")
    return "".join(
        c for c in unicodedata.normalize("NFKC", value).casefold() if c.isalnum()
    )


_RULES = tuple(
    (category, re.compile(pattern, re.IGNORECASE | re.MULTILINE))
    for category, pattern in (
        ("PATIENT", r"\bPatient(?:[ \t]+name)?[ \t]*[:=][ \t]*([^\r\n]+)"),
        ("FACILITY", r"\bFacility[ \t]*[:=][ \t]*([^\r\n]+)"),
        ("ADDRESS", r"\bAddress[ \t]*[:=][ \t]*([^\r\n]+)"),
        (
            "PROVIDER",
            r"\b(Dr\.?[ \t]+[\w'’-]+(?:[ \t]+(?:[a-z](?:\.[ \t]*|[ \t]+))?[\w'’-]+)?(?:[ \t]+(?!(?:no|not|never|negative|positive|possible|suspected|without)\b)(?-i:[A-Z])[\w'’-]+)?)",
        ),
        (
            "RELATIVE",
            r"\b(?:son|daughter|wife|husband|mother|father)[ \t]+((?-i:[A-Z])[\w'’-]*)",
        ),
        ("MRN", r"\bMRN" + _ID_FIELD),
        ("MRN", r"\b(MRN[- ]\d+)\b"),
        ("ACCESSION", r"\bAccession" + _ID_FIELD),
        ("ACCESSION", r"\b(LAB-\d+)\b"),
        ("EMAIL", r"([\w.+-]+@[\w.-]+\.[a-z]{2,})\b"),
        (
            "PHONE",
            r"(?<!\w)((?:\+?1[ .-]?)?(?:\(\d{3}\)|\d{3})[ .-]?\d{3}[ .-]?\d{4})(?!\w)",
        ),
        ("URL", r"\b(https?://[^\s]+)"),
        (
            "DOB",
            rf"\b(?:DOB|date\s+of\s+birth)\b\s*:?\s*({_STAMP}|{_DATE}|{_LONG_DATE})",
        ),
        ("DATE", rf"({_STAMP})"),
        ("DATE", rf"({_DATE})"),
    )
)


def detect(text: str, known=None) -> tuple[Detection, ...]:
    hits = []

    def add(match, category, detector):
        start, end = match.span(1)
        hits.append(
            Detection(
                category=category, span=Span(start=start, end=end), detector=detector
            )
        )

    for category, pattern in _RULES:
        for match in pattern.finditer(text):
            add(match, category, "pattern-v1")
    for category, values in (known or {}).items():
        if isinstance(values, str):
            raise Blocked("invalid_dictionary")
        for value in values:
            if not _compact(value):
                raise Blocked("invalid_dictionary")
            left = r"(?<!\w)" if re.match(r"\w", value[0]) else ""
            right = r"(?!\w)" if re.match(r"\w", value[-1]) else ""
            for match in re.finditer(
                left + "(" + re.escape(value) + ")" + right, text, re.IGNORECASE
            ):
                add(match, category, "known-v1")
    return tuple(hits)


def merge(hits, length: int) -> tuple[Region, ...]:
    """Union intersecting intervals. Distinct touching intervals stay separate."""
    groups = []
    for hit in sorted(hits, key=lambda h: (h.span.start, h.span.end)):
        start, end = hit.span.start, hit.span.end
        if end > length:
            raise Blocked("invalid_interval")
        if not groups or start >= groups[-1][1]:
            groups.append([start, end, set(), set()])
        group = groups[-1]
        group[1] = max(group[1], end)
        group[2].add(hit.category)
        group[3].add(hit.detector)
    result = []
    for start, end, categories, detectors in groups:
        category = next(iter(categories)) if len(categories) == 1 else "PHI"
        if categories == {"DOB", "DATE"}:
            category = "DOB"
        result.append(
            Region(
                span=Span(start=start, end=end),
                category=category,
                detectors=tuple(sorted(detectors)),
            )
        )
    return tuple(result)


@dataclass(frozen=True, slots=True)
class Transformation:
    text: str = field(repr=False)
    length: int
    regions: tuple[Region, ...]
    replacements: tuple[Span, ...]

    def project(self, span: Span) -> Span:
        if span.end > self.length:
            raise Blocked("invalid_interval")
        delta = 0
        for region, replacement in zip(self.regions, self.replacements, strict=True):
            if region.span.start >= span.end:
                break
            if region.span.end > span.start:
                raise Blocked("clinical_overlap")
            delta = replacement.end - region.span.end
        return Span(start=span.start + delta, end=span.end + delta)


def transform(
    text: str, identity: Identity, *, known=None, protected=(), extra=()
) -> Transformation:
    """Candidate only. Extra detections must refer to this immutable transcript."""
    regions = merge((*detect(text, known), *extra), len(text))
    parts = []
    offsets = []
    cursor = position = 0
    for region in regions:
        start, end = region.span.start, region.span.end
        parts.append(text[cursor:start])
        position += start - cursor
        label = f"[{region.category}]"
        source = text[start:end]
        if region.category == "DATE" and re.fullmatch(r"\d{4}-\d{2}-\d{2}", source):
            try:
                label = (
                    date.fromisoformat(source) + timedelta(days=identity.days)
                ).isoformat()
            except (ValueError, OverflowError):
                pass
        parts.append(label)
        offsets.append(Span(start=position, end=position + len(label)))
        position += len(label)
        cursor = end
    parts.append(text[cursor:])
    plan = Transformation("".join(parts), len(text), regions, tuple(offsets))
    measurements = (
        c.span
        for c in specialized(text, pathology=False)
        if c.entity.kind == "MEASUREMENT"
    )
    for span in (*protected, *measurements):
        projected = plan.project(span)
        if plan.text[projected.start : projected.end] != text[span.start : span.end]:
            raise Blocked("clinical_changed")
    return plan


def verify_text(
    plan: Transformation, candidate: str, *, forbidden: tuple[str, ...]
) -> str:
    """Check the staged text and a separately supplied inventory of identifiers."""
    if candidate != plan.text:
        raise Blocked("artifact_changed")

    # Exempt only placeholders produced by this plan, never brackets supplied
    # by the source. Keep shifted dates in the forbidden-inventory comparison.
    if "\0" in candidate:
        raise Blocked("residual_identifier")
    inventory = list(candidate)
    scratch = list(candidate)
    identifiers = []
    providers = []
    for region, span in zip(plan.regions, plan.replacements, strict=True):
        a, b = span.start, span.end
        actual = candidate[a:b]
        if actual == f"[{region.category}]":
            if region.category in {"MRN", "ACCESSION"}:
                identifiers.append(b)
            elif region.category == "PROVIDER":
                providers.append(b)
            inventory[a:b] = " " * (b - a)
            scratch[a:b] = "\0" * (b - a)
        elif region.category == "DATE" and re.fullmatch(r"\d{4}-\d{2}-\d{2}", actual):
            # A date followed by a size must not look like a ten-digit phone.
            scratch[a:b] = "D" * (b - a)
        else:
            raise Blocked("invalid_replacement")
    folded = _compact("".join(inventory))
    for value in forbidden:
        key = _compact(value)
        if not key:
            raise Blocked("invalid_dictionary")
        if key in folded:
            raise Blocked("residual_identifier")
    residual = "".join(scratch)
    # A placeholder can hide the label while leaving a continuation exposed.
    split_id = re.compile(r"[\s./‐‑–—-]+\d")
    possible_surname = re.compile(r"[ \t]+[A-Z][A-Za-z]")
    if any(possible_surname.match(candidate, end) for end in providers):
        raise Blocked("residual_identifier")
    if any(split_id.match(residual, end) for end in identifiers):
        raise Blocked("residual_identifier")
    if re.search(
        r"(?<!\d)(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4})(?!\d)",
        residual,
    ):
        raise Blocked("residual_date")
    if re.search(
        r"@|https?://|\b(?:LAB|MRN)-\d|(?:\d[ ().-]*){10}"
        r"|\b(?:MRN|Accession|Patient(?:\s+name)?|DOB|Date\s+of\s+birth|Address|Facility)\b"
        r"(?:\s*(?:number\b|no\b\.?|id\b|#|:|=))++\s*[^\s\x00]"
        r"|\b(?:DOB|date\s+of\s+birth)\s+(?![:#])[^\s\x00]"
        r"|\bDr\.?\s+\w",
        residual,
        re.IGNORECASE,
    ):
        raise Blocked("residual_identifier")
    return candidate
