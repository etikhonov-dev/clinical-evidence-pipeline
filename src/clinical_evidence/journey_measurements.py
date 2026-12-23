"""One fixed serum CEA identity and a synthetic handoff from the imaging adapter."""

import json
import re
from decimal import Decimal
from typing import Annotated

from pydantic import Field

from .clinical import Key, Record
from .demo import Lab
from .journey import Event, Evidence
from .numeric import StructuredCEA, compare_cea


def _unique(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError("duplicate_key")
    return values


def _decimal(token):
    # Bound lexical precision before any conversion, including signed zero.
    if not re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,3})?", token):
        raise ValueError("invalid_decimal")
    return Decimal(token)


def _integer(token):
    if token == "-0":
        raise ValueError("signed_zero")
    return int(token)


def _decode(payload):
    return json.loads(
        payload.decode(),
        object_pairs_hook=_unique,
        parse_float=_decimal,
        parse_int=_integer,
        parse_constant=_decimal,
    )


class JourneyLab(Lab):
    """Reuse the Day 1 contract, allowing additional opaque report identifiers."""

    source: Key


def lab_key(row):
    return f"{row.issuer}/lab/{row.accession}/{row.specimen}/{row.result}/2039-6"


def _cea(row, value, locator):
    event = Event(
        key=lab_key(row),
        kind="lab",
        clinical=row.clinical,
        concept="2039-6",
        part=row.specimen,
        site="serum",
        value=value,
        unit="ng/mL",
        state=format(value, "f"),
    )
    return Evidence(
        key=f"{row.key}/cea",
        revision=row.key,
        claim=event,
        locator=locator,
        extractor="structured-v1" if row.kind == "lab" else "ocr-rules-v1",
    )


def laboratory(rows, patient, ledger):
    labs = [s for s in rows if s.kind == "lab"]
    key = lab_key(rows[0])
    if len(labs) != 1:
        return ledger.review(key, "ambiguous_link")
    row = labs[0]
    try:
        raw = _decode(row.payload)
        if not isinstance(raw, dict) or type(raw.get("value")) not in (
            str,
            int,
            Decimal,
        ):
            raise ValueError("invalid_lab")
        raw["value"] = _decimal(str(raw["value"]))
        lab = JourneyLab.model_validate(raw)
        structured = StructuredCEA(
            accession=row.accession,
            test="Serum CEA",
            value=format(lab.value, "f"),
            unit=lab.unit,
        )
    except (ValueError, RecursionError):
        return ledger.review(key, "unsupported_lab")
    if (
        lab.source,
        lab.patient,
        lab.revision,
        lab.collected,
        lab.issued,
        lab.available,
        lab.specimen,
    ) != (
        row.source,
        patient,
        row.revision,
        row.clinical,
        row.issued,
        row.available,
        "serum",
    ):
        return ledger.review(key, "identity_conflict")
    primary = _cea(row, lab.value, "/value")
    paired = []
    reasons = set()
    for scan in rows:
        if scan.kind == "lab":
            continue
        compatible = (scan.clinical, scan.issued, scan.revision) == (
            row.clinical,
            row.issued,
            row.revision,
        )
        try:
            text = scan.payload.decode()
        except UnicodeDecodeError:
            reasons.add("unreadable_value")
            continue
        check = compare_cea(
            text,
            structured,
            trusted_pair=compatible,
            document_id=scan.source,
            revision=scan.revision,
            origin="synthetic",
        )
        if check.review:
            reasons.add(check.review)
        if check.review in (None, "value_conflict"):
            span = next(
                m.span
                for m in check.linked.extraction.mentions
                if m.entity.kind == "MEASUREMENT"
            )
            # Equal decimal values share the structured display precision.
            value = check.observed if check.review else lab.value
            paired.append(
                (_cea(scan, value, f"chars/{span.start}/{span.end}"), check.review)
            )
    ledger.record(primary, "withheld" if reasons else "supports")
    for e, reason in paired:
        role = "contradicts" if reason else "withheld" if reasons else "supports"
        ledger.record(e, role, primary.key)
    for reason in reasons:
        ledger.review(key, reason)


class Volumes(Record):
    study: Key
    segments: dict[
        Annotated[str, Field(pattern=r"^[1-9][0-9]{0,4}$")],
        Annotated[str, Field(pattern=r"^[0-9]{1,9}([.][0-9]{1,15})?$")],
    ] = Field(min_length=1)


def segmentation(row, ledger):
    try:
        data = Volumes.model_validate(_decode(row.payload))
    except (ValueError, RecursionError):
        return ledger.review(row.report, "unsupported_seg")
    if any(Decimal(v) <= 0 or int(k) > 65535 for k, v in data.segments.items()):
        return ledger.review(row.report, "unsupported_seg")
    for part, ml in data.segments.items():
        event = Event(
            key=f"{row.report}/{data.study}/{part}/volume",
            kind="seg",
            clinical=row.clinical,
            concept="tumor_volume",
            part=part,
            state=ml,
            value=Decimal(ml),
            unit="mL",
        )
        ledger.record(
            Evidence(
                key=f"{row.key}/{part}",
                revision=row.key,
                claim=event,
                extractor="aligned-binary-seg-v1",
                locator=f"/segments/{part}",
                origin="derived",
            )
        )
