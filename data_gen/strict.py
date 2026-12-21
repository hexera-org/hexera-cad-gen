"""Unambiguous JSON at disk and model boundaries."""

import json
import math
from hashlib import sha256


def key(value):
    return sha256(
        json.dumps(value, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


def _unique(pairs):
    values = {}
    for name, value in pairs:
        if name in values:
            raise ValueError(f"duplicate JSON key {name!r}")
        values[name] = value
    return values


def _finite(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("non-finite JSON number")
    return value


def loads(text):
    return json.loads(
        text, object_pairs_hook=_unique, parse_float=_finite, parse_constant=_finite
    )
