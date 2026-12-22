"""Decode one ordered stream of original character offsets. No model dependency."""

import unicodedata
from collections.abc import Iterable
from typing import Annotated, Literal

from pydantic import Field

from .clinical import Record, Span

Score = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]


class TokenPrediction(Record):
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    label: str = Field(pattern=r"^(O|[BI]-\S+)$")
    score: Score


class ModelProposal(Record):
    span: Span
    label: str
    min_score: Score
    mean_score: Score


class Rejection(Record):
    token: TokenPrediction
    reason: Literal["orphan", "type_switch"]


class Decoded(Record):
    proposals: tuple[ModelProposal, ...]
    rejected: tuple[Rejection, ...]


def decode(text: str, tokens: Iterable[TokenPrediction]) -> Decoded:
    """Only B starts a proposal. I must continue the same type with no missing words."""
    proposals = []
    rejected = []
    active: list[TokenPrediction] = []

    def flush():
        if active:
            scores = [p.score for p in active]
            proposals.append(
                ModelProposal(
                    span=Span(start=active[0].start, end=active[-1].end),
                    label=active[0].label[2:],
                    min_score=min(scores),
                    mean_score=sum(scores) / len(scores),
                )
            )
            active.clear()

    end = 0
    for token in tokens:
        if token.start == token.end == 0:
            flush()
            continue  # artificial special or padding token
        if not end <= token.start < token.end <= len(text):
            raise ValueError("invalid or unordered token offsets")
        end = token.end
        if token.label.startswith("I-"):
            if active and active[0].label[2:] == token.label[2:]:
                # The pinned BERT normalizer strips controls, formatting characters
                # and combining accents. Visible gaps still invalidate the sequence.
                gap = text[active[-1].end : token.start]
                if any(
                    not c.isspace()
                    and unicodedata.category(c) not in {"Cc", "Cf", "Mn"}
                    for c in gap
                ):
                    raise ValueError("missing text inside token sequence")
                active.append(token)
            else:
                rejected.append(
                    Rejection(token=token, reason="type_switch" if active else "orphan")
                )
                flush()
        else:
            flush()
            if token.label.startswith("B-"):
                active.append(token)
    flush()
    return Decoded(proposals=tuple(proposals), rejected=tuple(rejected))
