"""Rebuild primary evidence in a clean kernel; do not trust a restamped label."""

import re


def step_payload(blob):
    # The exporter timestamps FILE_NAME. Nothing else, including schema and
    # units in a restamped file, is allowed to differ on replay.
    header, marker, body = blob.partition(b"\nDATA;")
    header, count = re.subn(
        rb"(FILE_NAME\('Open CASCADE Shape Model',')\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d'",
        rb"\1'",
        header,
    )
    if count != 1 or not marker or not body:
        raise ValueError("missing STEP payload")
    return header, body


def stable_step(blob):
    """Only the exporter clock may differ across independent builds."""
    header, body = step_payload(blob)
    header = header.replace(
        b"FILE_NAME('Open CASCADE Shape Model',''",
        b"FILE_NAME('Open CASCADE Shape Model','2000-01-01T00:00:00'",
    )
    return header + b"\nDATA;" + body
