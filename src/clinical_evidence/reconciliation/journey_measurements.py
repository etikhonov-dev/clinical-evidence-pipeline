"""One fixed serum CEA identity and a synthetic handoff from the imaging adapter."""

from decimal import Decimal
from typing import Annotated

from pydantic import Field

from ..extraction.clinical import Key, Record
from ..modalities.measurement_json import decode
from ..modalities.numeric import StructuredCEA, compare_cea
from ..publication.demo import Lab
from .journey import Event, Evidence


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
        lab = JourneyLab.from_bytes(row.payload)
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
        data = Volumes.model_validate(decode(row.payload))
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
