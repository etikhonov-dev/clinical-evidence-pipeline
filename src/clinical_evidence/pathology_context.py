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
    possible: bool = False
    review_reason: str = "invalid_count"


_UNITS = (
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
)
_TENS = {
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
}
_ONES = {word: i for i, word in enumerate(_UNITS[1:10], start=1)}
_TENS_PATTERN = "(?:" + "|".join(_TENS) + ")"
_ONES_PATTERN = "(?:" + "|".join(_ONES) + ")"
_SPELLED = (
    rf"(?:{_TENS_PATTERN}(?:(?:[ \t]+|[-‐‑]){_ONES_PATTERN})?"
    rf"|{'|'.join(_UNITS)})"
)
_N = rf"(?:[0-9]{{1,3}}|none|{_SPELLED})"
_CANCER = (
    r"(?:(?:metastatic|invasive|residual)\s+)?"
    r"(?:(?:adeno)?carcinoma|malignancy|tumou?r)"
)
_SITE = r"margins?|(?:lymph\s+)?nodes?"
_STATUS = (
    r"not\s+free\s+of|not\s+positive(?:\s+for)?|free\s+of|negative\s+for|positive\s+for"
    r"|not\s+involved|clear|uninvolved|involved|positive|negative"
)
_METASTASIS = r"metastas(?:is|es)"
_NODE_MOD = (
    r"(?:regional|pericolic|paracolic|paracolonic|mesenteric|mesocolic|"
    r"perirectal|pararectal|ileocolic|epicolic)"
)
_NODE_STATE = r"(?:identified|examined|retrieved|sampled|harvested|evaluated|dissected)"
_NODES = rf"(?:{_NODE_MOD}\s+)?(?:lymph\s+)?nodes?"
_NODE_LIST = (
    rf"(?:(?:{_NODE_MOD}|{_NODE_STATE})\s+)*(?:lymph\s+)?nodes?,?\s+"
    rf"(?:(?:{_NODE_STATE}),?\s+)?"
)
_NODAL = (
    rf"(?:nodal|lymph(?:\s+|[-‐‑])node)\s+{_METASTASIS}"
    rf"|(?:{_METASTASIS}|metastatic\s+(?:adeno)?carcinoma)\s+(?:in|to)\s+"
    rf"(?:the\s+)?(?P<reverse_count>{_N}(?:(?:\s+of\s+|\s*/\s*){_N})?\s+)?"
    rf"{_NODES}"
)
_SUPPORT = rf"(?:\s+(?:(?:by|for|of|with)\s+)?(?:{_CANCER}|{_METASTASIS}))?"
_SHOW = r"(?:shows?|contains?|demonstrates?)\s+"
# Consume the entire expression before interpreting it, including invalid counts.
_FINDING = re.compile(
    rf"\b(?:"
    rf"(?P<heading>{_NODES}\s*:\s*)?"
    rf"(?P<count>(?P<n>{_N})(?:\s+of\s+(?:the\s+)?|\s*/\s*)(?P<total>{_N}))\s+"
    rf"(?(heading)|{_NODE_LIST})"
    rf"(?:(?:are|is|were|was)\s+)?"
    rf"(?:(?P<count_status>{_STATUS}){_SUPPORT}"
    rf"|{_SHOW}(?P<unclear>no\s+|possible\s+)?(?:evidence\s+of\s+)?{_CANCER})"
    rf"|(?P<reverse_no>no)\s+{_CANCER}\s+in\s+(?:the\s+)?"
    rf"(?:(?P<examined>{_N}(?:(?:\s+of\s+|\s*/\s*){_N})?)\s+)?{_NODES}"
    rf"|(?P<sample>{_N})\s+{_NODE_LIST}(?:(?:are|is|were|was)\s+)?"
    rf"(?:all\s+)?(?P<all_status>{_STATUS}){_SUPPORT}"
    rf"|(?P<unsupported>{_NODES}\s+{_SHOW}(?:no\s+)?{_CANCER})"
    rf"|(?P<none>no(?:\s+evidence\s+of)?)\s+(?P<negated>{_SITE})\s+(?:(?:are|is)\s+)?(?:involved|positive){_SUPPORT}"
    rf"|(?:(?P<pre_absent>absent|negative)\s+)?(?P<nodal>{_NODAL})"
    rf"(?P<post_absent>\s*:\s*none|\s+(?:(?:is|are)\s+)?(?:absent|not\s+(?:found|identified|seen|present|detected)))?"
    rf"|(?P<site>{_SITE})(?:\s*:\s*|,?\s+)(?:(?:are|is|were|was)\s+)?"
    rf"(?:(?P<status>{_STATUS}){_SUPPORT}"
    rf"|(?P<unassessed>cannot\s+be\s+assessed|not\s+assessable){_SUPPORT}"
    rf"|(?P<hedge>suspicious\s+for|cannot\s+exclude)\s+{_CANCER}"
    rf"|(?P<local_no>no)\s+{_CANCER})"
    rf"|(?P<before>negative|positive|clear|uninvolved|involved)\s+(?P<modified>{_SITE}){_SUPPORT}"
    rf"|{_CANCER}\s+(?P<verb>involves)\s+(?:the\s+)?(?P<direct>{_SITE})"
    rf"|(?:(?P<absent>absent)\s+)?(?P<noun>nodal|margin)\s+involvement{_SUPPORT}"
    rf")\b",
    re.IGNORECASE,
)
# A missed or approximate count must never fall back to the nested unqualified status.
_QUANTIFIED = re.compile(
    rf"\b(?:\d+|{_N}|no|few|some|several|both|either|neither|all|any|many|"
    r"over|more\s+than|at\s+least|approximately|about|nearly|around|"
    r"less\s+than|fewer\s+than|up\s+to|hundred|thousand|"
    r"\w+\s+of\s+(?:the\s+)?\d+)\b",
    re.IGNORECASE,
)


def _number(key: str) -> int:
    key = key.casefold()
    if key.isdigit():
        return int(key)
    if key == "none":
        return 0
    if key in _UNITS:
        return _UNITS.index(key)
    parts = re.split(r"[ \t]+|[-‐‑]", key)
    if len(parts) == 1:
        return _TENS[parts[0]]
    return _TENS[parts[0]] + _ONES[parts[1]]


def _status(value):
    value = " ".join(value.casefold().split())
    if value.startswith(("not free", "not positive")):
        return None
    return (
        "negative"
        if value.startswith(("free", "negative", "clear", "not", "uninvolved"))
        else "positive"
    )


# In a suffix the numerator counts involved nodes, even after "negative".
# A malformed or contradictory qualifier invalidates the entire local finding.
_SUFFIX = re.compile(r"\s*\(\s*(?P<body>[^()\r\n]*)(?P<closed>\))?")
_FRACTION = re.compile(rf"({_N})(?:\s*/\s*|\s+of\s+)({_N})", re.IGNORECASE)


def _consistent_count(body, polarity, match):
    fraction = _FRACTION.fullmatch(body.strip())
    if not fraction:
        return False
    n, total = map(_number, fraction.groups())
    if match["count"]:
        # A leading negative count describes negative nodes, unlike a suffix.
        involved = 0 if polarity == "negative" else _number(match["n"])
        if (n, total) != (involved, _number(match["total"])):
            return False
    return (
        0 <= n <= total
        and total > 0
        and (polarity == ("positive" if n else "negative"))
    )


def findings(text: str, span: Span, part: Span | None = None):
    # A printed specimen number in this clause is never a node count.
    start = part.end if part and part.start == span.start else span.start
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
            status = (
                _status(match["count_status"]) if match["count_status"] else "positive"
            )
            # A partial count of negative nodes cannot establish spread in the rest.
            preceding = text[start : match.start()].rsplit(":", 1)[-1]
            if (
                _QUANTIFIED.search(preceding)
                or match["unclear"]
                or not total
                or n > total
                or not status
                or (status == "negative" and n != total)
            ):
                polarity = None
            else:
                polarity = "negative" if not n or status == "negative" else "positive"
        elif match["reverse_no"] or match["sample"]:
            cue = "reverse_no" if match["reverse_no"] else "all_status"
            total = match["examined"] or match["sample"]
            prefix = text[start : match.start()].rsplit(":", 1)[-1]
            polarity = "negative" if match["reverse_no"] else _status(match[cue])
            if _QUANTIFIED.search(prefix) or (
                total
                and (not re.fullmatch(_N, total, re.IGNORECASE) or not _number(total))
            ):
                polarity = None
        elif match["unassessed"]:
            cue, polarity = "unassessed", None
        elif match["unsupported"]:
            # No supported numerator and denominator. Withhold the entire expression.
            cue, polarity = "unsupported", None
        elif match["nodal"]:
            # Keep surrounding assertion cues outside the composed finding.
            # Unsupported numeric qualifiers cannot imply positive spread.
            cue, polarity = "nodal", "context"
            prefix = text[start : match.start()].rsplit(":", 1)[-1]
            if match["pre_absent"] or match["post_absent"]:
                cue = "pre_absent" if match["pre_absent"] else "post_absent"
                polarity = "negative"
            if match["reverse_count"] or any(
                m[0].casefold() != "no" for m in _QUANTIFIED.finditer(prefix)
            ):
                polarity = None
        elif match["none"] or match["absent"]:
            cue = "none" if match["none"] else "absent"
            polarity = "negative"
        elif match["local_no"]:
            cue, polarity = "local_no", "negative"
        elif match["hedge"]:
            cue, polarity = "hedge", "context"
        elif match["status"] or match["before"]:
            cue = "status" if match["status"] else "before"
            polarity = _status(match[cue])
            prefix = text[start : match.start()].rsplit(":", 1)[-1]
            if not margin and _QUANTIFIED.search(prefix):
                polarity = None
        elif match["verb"]:
            cue, polarity = "verb", "positive"
        else:
            cue, polarity = "noun", "context"
        end = match.end()
        if not margin and (suffix := _SUFFIX.match(text, end, span.end)):
            body = suffix["body"]
            if re.search(r"[/\d?]|\bof\b", body, re.IGNORECASE):
                if not suffix["closed"] or not _consistent_count(body, polarity, match):
                    polarity = None
                end = suffix.end()
        yield Finding(
            Span(start=match.start(), end=end),
            Condition(name="margin_involvement" if margin else "nodal_spread"),
            Span(start=match.start(cue), end=match.end(cue)),
            polarity,
            possible=bool(match["hedge"]) and polarity is not None,
            review_reason="unassessed" if match["unassessed"] else "invalid_count",
        )
