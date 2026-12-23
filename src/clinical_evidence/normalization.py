"""Version 1 of the restricted d4data-to-clinical vocabulary policy."""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from .clinical import Entity, Measurement, Temporal
from .ner import ModelProposal
from .rules import Candidate, dictionary, partial_word, specialized, tokenize

DETECTOR = "d4data-v1"
# Spellings (including two malformed labels) are literal checkpoint metadata.
POLICY = {
    "Biological_structure": ("ANATOMY",),
    "Disease_disorder": ("CONDITION",),
    "Sign_symptom": ("CONDITION",),
    "Medication": ("DRUG",),
    "Diagnostic_procedure": ("PROCEDURE", "TEST"),
    "Therapeutic_procedure": ("PROCEDURE",),
    "Distance": ("MEASUREMENT",),
    "Lab_value": ("MEASUREMENT",),
    "Date": ("TEMPORAL",),
    "Time": ("TEMPORAL",),
    **dict.fromkeys(("Administration", "History", "Family_history"), ("context",)),
    **dict.fromkeys(
        (
            "Activity",
            "Age",
            "Area",
            "Biological_attribute",
            "Clinical_event",
            "Color",
            "Coreference",
            "Detailed_description",
            "Dosage",
            "Duration",
            "Frequency",
            "Height",
            "Mass",
            "Non[biological](Detailed_description",
            "Nonbiological_location",
            "Occupation",
            "Other_entity",
            "Other_event",
            "Outcome",
            "Personal_[back](Biological_structure",
            "Personal_background",
            "Qualitative_concept",
            "Quantitative_concept",
            "Severity",
            "Sex",
            "Shape",
            "Subject",
            "Texture",
            "Volume",
            "Weight",
        ),
        (),
    ),
}


@dataclass(frozen=True, slots=True)
class Decision:
    proposal: ModelProposal
    reason: Literal[
        "supported",
        "partial_token",
        "unresolved",
        "invalid_value",
        "context",
        "unsupported_label",
    ]
    candidate: Candidate | None = None


def _lexical(surface: str) -> Entity | None:
    # Allow inter-word hyphens only within a complete model-proposed alias.
    # Replacing one character with one space leaves all offsets unchanged.
    surface = re.sub(r"(?<=\w)[-‐‑](?=\w)", " ", surface)
    for hit in dictionary(surface, tokenize(surface), ocr=False):
        if hit.span.start == 0 and hit.span.end == len(surface):
            return hit.entity
    return None


def normalize(text: str, proposals: Iterable[ModelProposal]) -> tuple[Decision, ...]:
    """Parse scalars in the complete source so a proposal cannot hide '<' or 'x'."""
    parsed = {
        (c.span.start, c.span.end): c.entity for c in specialized(text, pathology=False)
    }

    def decide(p: ModelProposal) -> Decision:
        start, end = p.span.start, p.span.end
        if end > len(text):
            raise ValueError("proposal outside source")
        if p.label not in POLICY:
            raise ValueError("unknown model label")
        kinds = POLICY[p.label]
        if not kinds:
            return Decision(p, "unsupported_label")
        if kinds == ("context",):
            return Decision(p, "context")
        if partial_word(text, start) or partial_word(text, end):
            return Decision(p, "partial_token")
        if text[start:end].casefold() == "hepatic" and re.match(
            r"[ \t\u00a0]+flexure\b", text[end:], re.IGNORECASE
        ):
            return Decision(p, "unresolved")
        entity = parsed.get((start, end)) or _lexical(text[start:end])
        if p.label in ("Distance", "Lab_value"):
            units = ("mm", "cm") if p.label == "Distance" else ("ng/mL",)
            if not isinstance(entity, Measurement) or entity.unit not in units:
                return Decision(p, "invalid_value")
        calendar = isinstance(entity, Temporal) and entity.name in ("date", "year")
        if p.label == "Date" and not calendar:
            return Decision(p, "invalid_value")
        if not entity or entity.kind not in kinds or (p.label == "Time" and calendar):
            return Decision(p, "unresolved")
        return Decision(
            p, "supported", Candidate(span=p.span, entity=entity, detector=DETECTOR)
        )

    return tuple(map(decide, proposals))
