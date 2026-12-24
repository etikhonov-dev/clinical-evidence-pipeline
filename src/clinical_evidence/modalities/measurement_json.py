"""Strict source JSON for the synthetic measurement adapters."""

import json
import re
from decimal import Decimal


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


def decode(payload: bytes):
    return json.loads(
        payload.decode(),
        object_pairs_hook=_unique,
        parse_float=_decimal,
        parse_int=_integer,
        parse_constant=_decimal,
    )


def lab_fields(payload: bytes) -> dict:
    raw = decode(payload)
    if not isinstance(raw, dict) or type(raw.get("value")) not in (str, int, Decimal):
        raise ValueError("invalid_lab")
    raw["value"] = _decimal(str(raw["value"]))
    return raw
