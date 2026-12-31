"""Strict JSON decoding shared by Jira responses and local datasets."""

from __future__ import annotations

import json
import math
from typing import Any, NoReturn


def _reject_constant(value: str) -> NoReturn:
    del value
    raise ValueError("Non-standard JSON numeric constant.")


def _parse_finite_float(value: str) -> float:
    parsed = float(value)
    if not math.isfinite(parsed):
        raise ValueError("Non-finite JSON number.")
    return parsed


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    decoded: dict[str, Any] = {}
    for key, value in pairs:
        if key in decoded:
            raise ValueError("Duplicate JSON object key.")
        decoded[key] = value
    return decoded


def strict_json_loads(document: str | bytes | bytearray) -> Any:
    """Decode interoperable JSON without non-finite numbers or duplicate keys."""

    return json.loads(
        document,
        parse_constant=_reject_constant,
        parse_float=_parse_finite_float,
        object_pairs_hook=_reject_duplicate_keys,
    )