"""Specific finding expressions in a selected diagnosis section, before specimen linkage."""

import re
from dataclasses import dataclass
from typing import Literal

from .clinical import Condition, Span


@dataclass(frozen=True, slots=True)
class Finding:
    span: Span
    entity: Condition
    cue: Span
    polarity: Literal["positive", "negative", "context"] | None


_NUMBERS = [
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
    "twenty",
]
_N = r"(?:[0-9]{1,3}|none|" + "|".join(_NUMBERS) + ")"
_CANCER = r"(?:(?:metastatic|invasive)\s+)?(?:adeno)?carcinoma"
_SITE = r"margins?|(?:lymph\s+)?nodes?"
_STATUS = (
    r"not\s+free\s+of|not\s+positive(?:\s+for)?|free\s+of|negative\s+for|positive\s+for"
    r"|not\s+involved|clear|uninvolved|involved|positive|negative"
)
_SUPPORT = rf"(?:\s+(?:(?:by|for|of|with)\s+)?{_CANCER})?"
# Consume the entire expression before interpreting it, including invalid counts.
_FINDING = re.compile(
    rf"\b(?:"
    rf"(?P<count>(?P<n>{_N})(?:\s+of\s+(?:the\s+)?|\s*/\s*)(?P<total>{_N}))\s+"
    rf"(?:(?:regional|identified|examined|retrieved|sampled)\s+)*(?:lymph\s+)?nodes?,?\s+"
    rf"(?:(?:identified|examined|retrieved|sampled)\s+)?"
    rf"(?:(?:are|is|were|was)\s+)?(?P<count_status>{_STATUS}){_SUPPORT}"
    rf"|(?P<none>no(?:\s+evidence\s+of)?)\s+(?P<negated>{_SITE})\s+(?:(?:are|is)\s+)?(?:involved|positive){_SUPPORT}"
    rf"|(?P<site>{_SITE}),?\s+(?:(?:are|is|were|was)\s+)?(?P<status>{_STATUS}){_SUPPORT}"
    rf"|(?P<before>negative|positive|clear|uninvolved|involved)\s+(?P<modified>{_SITE}){_SUPPORT}"
    rf"|{_CANCER}\s+(?P<verb>involves)\s+(?:the\s+)?(?P<direct>{_SITE})"
    rf"|(?:(?P<absent>absent)\s+)?(?P<noun>nodal|margin)\s+involvement"
    rf")\b",
    re.IGNORECASE,
)
# A missed count must never fall back to the nested unqualified status.
_QUANTIFIED = re.compile(
    rf"\b(?:\d+|{_N}|no|few|some|several|both|either|neither|all|any|many|"
    r"twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|\w+\s+of\s+(?:the\s+)?\d+)\b",
    re.IGNORECASE,
)


def _number(key):
    if key.isdigit():
        return int(key)
    return 0 if key.casefold() == "none" else _NUMBERS.index(key.casefold())


def _status(value):
    value = " ".join(value.casefold().split())
    if value.startswith(("not free", "not positive")):
        return None
    return (
        "negative"
        if value.startswith(("free", "negative", "clear", "not", "uninvolved"))
        else "positive"
    )


def findings(text: str, span: Span):
    for match in _FINDING.finditer(text, span.start, span.end):
        target = (
            match["site"]
            or match["negated"]
            or match["modified"]
            or match["direct"]
            or match["noun"]
            or "node"
        )
        margin = target.casefold().startswith("margin")
        if match["count"]:
            cue = "count"
            n, total = _number(match["n"]), _number(match["total"])
            status = _status(match["count_status"])
            # A partial count of negative nodes cannot establish spread in the rest.
            preceding = text[span.start : match.start()].rsplit(":", 1)[-1]
            if (
                _QUANTIFIED.search(preceding)
                or not total
                or n > total
                or not status
                or (status == "negative" and n != total)
            ):
                polarity = None
            else:
                polarity = "negative" if not n or status == "negative" else "positive"
        elif match["none"] or match["absent"]:
            cue = "none" if match["none"] else "absent"
            polarity = "negative"
        elif match["status"] or match["before"]:
            cue = "status" if match["status"] else "before"
            polarity = _status(match[cue])
            prefix = text[span.start : match.start()].rsplit(":", 1)[-1]
            if not margin and _QUANTIFIED.search(prefix):
                polarity = None
        elif match["verb"]:
            cue, polarity = "verb", "positive"
        else:
            cue, polarity = "noun", "context"
        yield Finding(
            Span(start=match.start(), end=match.end()),
            Condition(name="margin_involvement" if margin else "nodal_spread"),
            Span(start=match.start(cue), end=match.end(cue)),
            polarity,
        )
