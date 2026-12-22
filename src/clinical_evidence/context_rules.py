"""Reviewed English cue vocabulary. Longest phrases win at the same start."""

from dataclasses import dataclass
from typing import Literal

Axis = Literal[
    "polarity",
    "certainty",
    "temporality",
    "experiencer",
    "intent",
    "adequacy",
    "review",
]
Direction = Literal["forward", "backward", "either"]
C = ("CONDITION",)
D = ("DRUG",)
ALL = ("CONDITION", "MEASUREMENT", "DRUG", "TEST")


@dataclass(frozen=True, slots=True)
class CueRule:
    phrase: tuple[str, ...]
    axis: Axis
    value: str
    direction: Direction
    targets: tuple[str, ...]

    @property
    def id(self):
        return f"{self.axis}.{self.value}." + "_".join(self.phrase)


def rules(
    axis: Axis,
    value: str,
    direction: Direction,
    targets: tuple[str, ...],
    *phrases: str,
):
    return tuple(
        CueRule(tuple(p.split()), axis, value, direction, targets) for p in phrases
    )


RULES = (
    *rules("review", "ambiguous", "forward", C + D, "if"),
    *rules(
        "adequacy",
        "insufficient",
        "either",
        C,
        "not enough tissue",
        "insufficient tissue",
        "inadequate material",
        "insufficient material",
        "inadequate tissue",
        "tissue insufficient",
    ),
    *rules("temporality", "historical", "either", D, "last week", "yesterday"),
    *rules("intent", "planned", "either", D, "planned", "scheduled"),
    *rules("intent", "administered", "either", D, "administered", "given"),
    *rules("polarity", "negative", "forward", C + D, "never"),
    *rules(
        "polarity",
        "negative",
        "either",
        D,
        "not planned",
        "not administered",
        "never administered",
        "not given",
        "never given",
    ),
    *rules(
        "review",
        "ambiguous",
        "either",
        D,
        "cancelled",
        "canceled",
        "held",
        "considered",
        "will",
        "might",
        "may",
        "should",
        "could",
        "would",
        "to be",
    ),
    *rules(
        "review",
        "ambiguous",
        "forward",
        C,
        "n0",
        "no evidence of change in",
        "no change in",
        "no significant change in",
        "no interval change in",
        "no significant interval change in",
        "no definite",
        "rule out",
        "evaluate for",
        "no new",
        "no further",
        "not only",
    ),
    *rules(
        "review",
        "ambiguous",
        "backward",
        C,
        "not excluded",
        "not confirmed",
    ),
    *rules(
        "review",
        "ambiguous",
        "either",
        C,
        "unlikely",
        "not free of",
        "not positive for",
    ),
    *rules("review", "ambiguous", "backward", ALL, "?"),
    *rules(
        "polarity",
        "negative",
        "forward",
        C + D,
        "no evidence of",
        "without evidence of",
        "negative for",
        "no",
        "without",
        "denies",
        "absence of",
        "free of",
    ),
    *rules(
        "polarity",
        "negative",
        "backward",
        C,
        "absent",
        "ruled out",
        "not identified",
        "not seen",
        "not present",
        "negative",
        "not detected",
    ),
    *rules(
        "polarity",
        "positive",
        "backward",
        C,
        "present",
        "confirmed",
        "positive",
        "identified",
    ),
    *rules("polarity", "positive", "forward", C, "positive for"),
    *rules(
        "certainty",
        "possible",
        "forward",
        C,
        "suspicious for",
        "cannot exclude",
        "cannot rule out",
        "concerning for",
        "suggestive of",
        "may represent",
        "probable",
    ),
    *rules(
        "certainty",
        "possible",
        "backward",
        C,
        "cannot be excluded",
        "cannot be ruled out",
        "not ruled out",
    ),
    *rules("certainty", "possible", "either", C, "possible", "suspected"),
    *rules(
        "experiencer",
        "family",
        "forward",
        ALL,
        "family history of",
        "mother",
        "father",
        "brother",
        "sister",
        "maternal",
        "paternal",
    ),
    *rules("experiencer", "patient", "forward", ALL, "patient has"),
    *rules(
        "temporality",
        "historical",
        "forward",
        ALL,
        "history of",
        "previously",
        "prior",
        "had",
    ),
    *rules("temporality", "historical", "backward", C, "resected in"),
    *rules("temporality", "current", "either", ALL, "now", "currently", "today"),
    *rules("temporality", "future", "either", D, "next week"),
)
BY_FIRST: dict[str, list[CueRule]] = {}
for rule in sorted(RULES, key=lambda r: -len(r.phrase)):
    BY_FIRST.setdefault(rule.phrase[0], []).append(rule)
