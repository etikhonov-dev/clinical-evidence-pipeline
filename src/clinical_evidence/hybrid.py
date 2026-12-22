"""Connect model predictions to the same resolver used by rules-only extraction."""

from collections.abc import Iterable
from dataclasses import dataclass

from .clinical import Source
from .inference import LocalClinicalNER, Prediction
from .normalization import Decision, normalize
from .rules import Recognition, recognize


@dataclass(frozen=True, slots=True)
class HybridResult:
    recognition: Recognition
    prediction: Prediction
    decisions: tuple[Decision, ...]


def recognize_batch(
    documents: Iterable[tuple[str, Source]],
    model: LocalClinicalNER,
    *,
    ocr: bool = False,
) -> tuple[HybridResult, ...]:
    """Pair by input order. Never fall back to rules on a failed model run."""
    documents = tuple(documents)
    for text, source in documents:
        if len(text) != source.text_length:
            raise ValueError("source text length mismatch")
    predictions = model.predict_batch([text for text, _ in documents])
    results = []
    for (text, source), prediction in zip(documents, predictions, strict=True):
        decisions = normalize(text, prediction.proposals)
        candidates = (d.candidate for d in decisions if d.candidate is not None)
        recognition = recognize(text, source, ocr=ocr, extra=candidates)
        results.append(HybridResult(recognition, prediction, decisions))
    return tuple(results)


def recognize_hybrid(
    text: str, source: Source, model: LocalClinicalNER, *, ocr: bool = False
) -> HybridResult:
    return recognize_batch([(text, source)], model, ocr=ocr)[0]
