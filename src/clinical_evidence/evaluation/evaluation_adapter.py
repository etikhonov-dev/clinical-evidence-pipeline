"""Translate linked evidence into task fields without case IDs or references."""

from collections import defaultdict

from pydantic_core import to_jsonable_python

from ..extraction.assertion import detect_assertions
from ..extraction.clinical import Source
from ..extraction.hybrid import recognize_hybrid
from ..extraction.relations import link
from ..extraction.rules import recognize
from ..modalities.numeric import compare_cea

FIELDS = ("part", "specimen", "finding", "assertion")
ORDER = ("present", "uncertain", "insufficient", "absent")


def _status(a):
    if a.adequacy == "insufficient":
        return "insufficient"
    if a.certainty == "possible":
        return "uncertain"
    if a.certainty == "definite":
        return {"positive": "present", "negative": "absent"}.get(a.polarity)


def pathology_rows(graph):
    entities = {m.id: m.entity for m in graph.mentions}
    reviews = [r.reason for r in graph.reviews]
    rows = []
    for f in graph.facts:
        entity = entities[f.focus]
        if entity.kind != "CONDITION" or entity.name in {"lesion", "metastasis"}:
            continue
        a = f.assertion
        if a.experiencer in {"other", "family"} or a.temporality in {
            "historical",
            "future",
        }:
            continue
        parent = next(
            (entities[r.target] for r in f.relations if r.kind == "FOUND_IN_SPECIMEN"),
            None,
        )
        status = _status(a)
        if not parent:
            reviews.append("ambiguous_part")
        elif not status or a.experiencer != "patient" or a.temporality != "current":
            reviews.append("uncertain_context")
        else:
            name = "carcinoma" if entity.name == "adenocarcinoma" else entity.name
            rows.append((parent.part, parent.site, name, status))
    return rows, reviews


def collapse(rows):
    groups = defaultdict(set)
    for row in rows:
        groups[row[:3]].add(row[3])
    facts, reviews = [], []
    for key, states in sorted(groups.items()):
        if key[2] == "carcinoma" and len(states) > 1:
            reviews.append("conflicting_assertions")
        else:
            facts.append((*key, min(states, key=ORDER.index)))
    return facts, reviews


def _narrative(graph):
    entities = {m.id: m.entity for m in graph.mentions}
    axes = {f.focus: f.assertion for f in graph.facts}
    rows = []
    for f in graph.facts:
        entity = entities[f.focus]
        a = f.assertion
        if entity.kind == "DRUG" and (
            a.experiencer == "patient"
            and a.polarity == "positive"
            and a.certainty == "definite"
        ):
            rows.append(
                {"drug": entity.name, "intent": a.intent, "time": a.temporality}
            )
        if entity.kind != "CONDITION":
            continue
        site = next(
            (entities[r.target] for r in f.relations if r.kind == "LOCATED_IN"), None
        )
        finding = {"finding": entity.name, "site": site.site if site else None}
        sizes = [r.target for r in f.relations if r.kind == "HAS_MEASUREMENT"]
        if not sizes:
            rows.append(
                dict(
                    **finding,
                    polarity=a.polarity,
                    certainty=a.certainty,
                    time=a.temporality,
                    experiencer=a.experiencer,
                )
            )
        for mid in sizes:
            size = entities[mid]
            time = axes[mid].temporality
            value = (
                int(size.value) if size.value == int(size.value) else str(size.value)
            )
            rows.append(
                dict(
                    **finding,
                    segment=site.segment if site else None,
                    time="prior" if time == "historical" else time,
                    value=value,
                    unit=size.unit,
                )
            )
    return rows


def _decision(rows, reviews, pathology):
    if reviews:
        return (
            {"review": reviews[0]}
            if len(set(reviews)) == 1
            else {"reviews": sorted(set(reviews))}
        )
    if pathology:
        return {
            "carcinoma_positive_parts": sorted(
                {
                    r["part"]
                    for r in rows
                    if r["finding"] == "carcinoma" and r["assertion"] == "present"
                }
            )
        }
    if any("drug" in r for r in rows):
        return {"administrations": sum(r.get("intent") == "administered" for r in rows)}
    if any("value" in r for r in rows):
        current = [
            r["value"] for r in rows if r["time"] == "current" and r.get("unit") == "mm"
        ]
        return (
            {"current_diameter_mm": current[0]}
            if len(current) == 1
            else {"review": "ambiguous_link"}
        )
    if not rows:
        return {}
    return {
        "active_patient_diagnosis": any(
            r["polarity"] == "positive"
            and r["certainty"] == "definite"
            and r["time"] == "current"
            and r["experiencer"] == "patient"
            for r in rows
        )
    }


def predict(kind, text, structured=None, *, model=None):
    info = {"document_id": "source", "revision": 1, "origin": "synthetic"}
    trace = {}
    if kind == "ocr":
        result = compare_cea(text, structured, trusted_pair=True, model=model, **info)
        linked = result.linked
        rows = [] if result.review else [{"value": str(result.resolved)}]
        decision = (
            {"review": result.review}
            if result.review
            else {"resolved": str(result.resolved)}
        )
    else:
        source = Source(
            **info,
            kind=kind,
            text_length=len(text),
            extractor_version="rules" if model is None else "hybrid",
        )
        if model is None:
            recognition = recognize(text, source)
        else:
            hybrid = recognize_hybrid(text, source, model)
            recognition = hybrid.recognition
            trace["model"] = hybrid.prediction
        trace["suppressed"] = recognition.suppressed
        linked = link(text, detect_assertions(text, source, recognition))
        graph = linked.extraction
        if kind == "pathology":
            tuples, reviews = pathology_rows(graph)
            rows = [dict(zip(FIELDS, r, strict=True)) for r in tuples]
        else:
            reviews = [r.reason for r in graph.reviews]
            rows = _narrative(graph)
        decision = _decision(rows, reviews, kind == "pathology")
    trace.update(graph=linked.extraction, links=linked.trace)
    return {"facts": rows, "decision": decision}, to_jsonable_python(trace)
