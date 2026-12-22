"""Document-local NLP evidence. No extraction, patient matching or release decisions."""

import re
from collections.abc import Iterable
from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationInfo,
    field_validator,
    model_validator,
)


class Record(BaseModel):
    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        strict=True,
        hide_input_in_errors=True,
        revalidate_instances="always",
    )


# Caller-supplied opaque handles and version keys. Never use a patient identifier.
Key = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}$")]
Point = Annotated[int, Field(ge=0, le=1000)]


class Source(Record):
    """Coordinates refer to one exact revision of the text supplied to the extractor."""

    document_id: Key
    revision: int = Field(ge=1)
    origin: Literal["synthetic", "observed", "derived"]
    kind: Literal["note", "radiology", "pathology", "ocr"]
    text_length: int = Field(ge=0)
    extractor_version: Key


class OCRBox(Record):
    """One-based page. Coordinates in thousandths from the top left of the page."""

    page: int = Field(ge=1)
    left: Point
    top: Point
    right: Point
    bottom: Point

    @model_validator(mode="after")
    def positive_area(self) -> Self:
        if self.left >= self.right or self.top >= self.bottom:
            raise ValueError("empty OCR rectangle")
        return self


class Span(Record):
    """Half-open Python character offsets in the source text, before normalization."""

    start: int = Field(ge=0)
    end: int
    boxes: tuple[OCRBox, ...] = ()

    @model_validator(mode="after")
    def nonempty(self) -> Self:
        if self.start >= self.end:
            raise ValueError("empty or reversed span")
        return self


# A deliberately small normalized vocabulary. These labels carry no coding authority.
class Condition(Record):
    kind: Literal["CONDITION"] = "CONDITION"
    name: Literal[
        "metastasis",
        "lesion",
        "adenocarcinoma",
        "carcinoma",
        "nodal_spread",
        "margin_involvement",
    ]


class Anatomy(Record):
    kind: Literal["ANATOMY"] = "ANATOMY"
    site: Literal[
        "liver",
        "colon",
        "sigmoid_colon",
        "rectum",
        "colorectal",
        "bowel",
        "node",
        "margin",
    ]
    segment: Literal["I", "II", "III", "IV", "V", "VI", "VII", "VIII"] | None = None

    @model_validator(mode="after")
    def liver_segment(self) -> Self:
        if self.segment is not None and self.site != "liver":
            raise ValueError("only liver segments are supported")
        return self


class Procedure(Record):
    kind: Literal["PROCEDURE"] = "PROCEDURE"
    name: Literal["biopsy", "resection", "infusion"]


class Drug(Record):
    kind: Literal["DRUG"] = "DRUG"
    name: Literal["oxaliplatin"]


class LabTest(Record):
    kind: Literal["TEST"] = "TEST"
    name: Literal["cea"]


class Measurement(Record):
    kind: Literal["MEASUREMENT"] = "MEASUREMENT"
    value: Decimal = Field(ge=0, allow_inf_nan=False)
    unit: Literal["mm", "cm", "ng/mL"] | None

    @field_validator("value", mode="before", json_schema_input_type=str)
    @classmethod
    def exact_input(cls, value, info: ValidationInfo):
        # Pydantic also accepts floating-point JSON numbers in strict mode.
        if info.mode == "python":
            return value
        if not isinstance(value, str) or not re.fullmatch(
            r"-?[0-9]+(?:[.][0-9]+)?(?:[Ee][+-]?[0-9]+)?", value
        ):
            raise ValueError("encode nonnegative decimals as JSON strings")
        try:
            return Decimal(value)
        except InvalidOperation as error:
            raise ValueError("invalid decimal") from error


class Specimen(Record):
    kind: Literal["SPECIMEN"] = "SPECIMEN"
    part: str = Field(pattern=r"^(unmarked|[A-Z]|[1-9]|1[0-9]|2[0-6])$")
    site: Literal["bowel", "liver", "node", "margin", "other", "unspecified"]


class Temporal(Record):
    kind: Literal["TEMPORAL"] = "TEMPORAL"
    name: Literal["previously", "now", "today", "next_week", "past", "date", "year"]


Entity = Annotated[
    Condition
    | Anatomy
    | Procedure
    | Drug
    | LabTest
    | Measurement
    | Specimen
    | Temporal,
    Field(discriminator="kind"),
]


class Mention(Record):
    id: Key
    span: Span
    entity: Entity
    detectors: tuple[Key, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def distinct_detectors(self) -> Self:
        if len(set(self.detectors)) != len(self.detectors):
            raise ValueError("duplicate detector")
        return self


class Assertion(Record):
    polarity: Literal["positive", "negative", "unknown"]
    certainty: Literal["definite", "possible", "unknown"]
    temporality: Literal["current", "historical", "future", "unknown"]
    experiencer: Literal["patient", "family", "other", "unknown"]
    intent: Literal["planned", "administered", "unknown", "not_applicable"] = (
        "not_applicable"
    )
    adequacy: Literal["sufficient", "insufficient", "unknown", "not_applicable"] = (
        "not_applicable"
    )
    cues: tuple[Span, ...] = ()

    @model_validator(mode="after")
    def supported_claim(self) -> Self:
        if self.adequacy == "insufficient" and (
            self.polarity != "unknown" or self.certainty != "unknown"
        ):
            raise ValueError("insufficient material leaves the finding unresolved")
        if self.intent == "administered" and (
            self.temporality not in ("current", "historical")
            or self.polarity != "positive"
            or self.certainty != "definite"
        ):
            raise ValueError(
                "administration requires definite affirmative evidence in the present or past"
            )
        return self


class Relation(Record):
    """Directed from the containing fact's focus to another mention in this result."""

    kind: Literal[
        "LOCATED_IN",
        "HAS_MEASUREMENT",
        "HAS_RESULT",
        "FOUND_IN_SPECIMEN",
        "HAS_PRIMARY_ORIGIN",
        "OCCURRED_AT",
    ]
    target: Key
    method: Key
    cues: tuple[Span, ...] = ()


# Legal endpoints for the supported tasks. Primary origin and observed site differ.
ENDPOINTS = {
    "LOCATED_IN": ({"CONDITION", "PROCEDURE"}, "ANATOMY"),
    "HAS_MEASUREMENT": ({"CONDITION"}, "MEASUREMENT"),
    "HAS_RESULT": ({"TEST"}, "MEASUREMENT"),
    "FOUND_IN_SPECIMEN": ({"CONDITION", "TEST"}, "SPECIMEN"),
    "HAS_PRIMARY_ORIGIN": ({"CONDITION"}, "ANATOMY"),
    "OCCURRED_AT": (
        {"MEASUREMENT", "DRUG", "CONDITION", "PROCEDURE", "TEST"},
        "TEMPORAL",
    ),
}


class ClinicalFact(Record):
    """An assertion about one mention. Its focus is also its document-local key."""

    focus: Key
    assertion: Assertion
    relations: tuple[Relation, ...] = ()

    @model_validator(mode="after")
    def distinct_links(self) -> Self:
        seen = set()
        for link in self.relations:
            # A finding can have several sizes. Other roles are single-valued in v1.
            key = (link.kind, link.target if link.kind == "HAS_MEASUREMENT" else None)
            if key in seen:
                raise ValueError("duplicate or ambiguous relation")
            seen.add(key)
        return self


class Review(Record):
    focus: Key
    reason: Literal[
        "ambiguous_part",
        "ambiguous_link",
        "value_conflict",
        "unknown_unit",
        "uncertain_context",
    ]


RELATIVE_TIME = {
    "previously": "historical",
    "past": "historical",
    "now": "current",
    "today": "current",
    "next_week": "future",
}


def _validate_focus(source: Source, fact: ClinicalFact, kind: str) -> None:
    if kind in {"TEMPORAL", "ANATOMY", "SPECIMEN"}:
        raise ValueError("context alone cannot anchor a clinical assertion")
    if (kind == "DRUG") != (fact.assertion.intent != "not_applicable"):
        raise ValueError("only drug facts require treatment intent")
    if (
        source.kind == "pathology"
        and kind == "CONDITION"
        and not any(link.kind == "FOUND_IN_SPECIMEN" for link in fact.relations)
    ):
        raise ValueError("pathology finding requires a specimen")


def _validate_link(
    fact: ClinicalFact, kind: str, link: Relation, target: Entity
) -> None:
    allowed, target_kind = ENDPOINTS[link.kind]
    if kind not in allowed or target.kind != target_kind:
        raise ValueError("invalid relation endpoint types")
    if isinstance(target, Temporal):
        expected = RELATIVE_TIME.get(target.name)
        if expected and fact.assertion.temporality != expected:
            raise ValueError("relative time contradicts assertion")
    if isinstance(target, Measurement):
        units = {"mm", "cm"} if link.kind == "HAS_MEASUREMENT" else {"ng/mL"}
        if target.unit not in units:
            raise ValueError("missing or incompatible measurement unit")


class ExtractionResult(Record):
    source: Source
    mentions: tuple[Mention, ...]
    facts: tuple[ClinicalFact, ...]
    reviews: tuple[Review, ...] = ()

    def _check_spans(self, spans: Iterable[Span]) -> None:
        if any(span.end > self.source.text_length for span in spans):
            raise ValueError("span outside source text")

    @model_validator(mode="after")
    def coherent_graph(self) -> Self:
        entities = {m.id: m.entity for m in self.mentions}
        if len(entities) != len(self.mentions):
            raise ValueError("duplicate mention ID")
        self._check_spans(m.span for m in self.mentions)
        pending = {r.focus for r in self.reviews}
        if not pending <= entities.keys() or len(set(self.reviews)) != len(
            self.reviews
        ):
            raise ValueError("invalid or duplicate review")
        available = entities.keys() - pending
        by_focus = {f.focus: f for f in self.facts}
        focuses = by_focus.keys()
        if len(focuses) != len(self.facts) or not focuses <= available:
            raise ValueError("duplicate, unresolved or missing fact focus")

        linked = set()
        for fact in self.facts:
            kind = entities[fact.focus].kind
            _validate_focus(self.source, fact, kind)
            self._check_spans(fact.assertion.cues)
            for link in fact.relations:
                self._check_spans(link.cues)
                if link.target not in available:
                    raise ValueError("missing or unresolved relation target")
                target = entities[link.target]
                _validate_link(fact, kind, link, target)
                if isinstance(target, Measurement):
                    if link.target in linked:
                        raise ValueError("one measurement cannot belong to two facts")
                    measurement = by_focus.get(link.target)
                    if measurement is None:
                        raise ValueError("linked measurement needs its own assertion")
                    if measurement.assertion.experiencer != fact.assertion.experiencer:
                        raise ValueError("measurement and owner must share experiencer")
                    linked.add(link.target)
        if any(isinstance(entities[mid], Measurement) for mid in focuses - linked):
            raise ValueError("each measurement fact needs one owner")
        return self
