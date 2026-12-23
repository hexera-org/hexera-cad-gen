"""No raw diagnostics or filesystem references in model requests. No CAD imports."""

import re
from urllib.parse import unquote

from .ledger import Halt

FIELDS = {
    "reviewer": {
        "instructions",
        "brief",
        "parameters",
        "spec",
        "images",
        "can_request_view",
    },
    "requirements": {"instructions", "brief", "parameters"},
    "author": {
        "instructions",
        "brief",
        "parameters",
        "spec",
        "required_step_ids",
        "previous",
        "feedback",
    },
    "challenger": {"instructions", "brief", "parameters", "spec", "program"},
}
PRIVATE = re.compile(
    r"traceback\s*\(|\bfile\s+[\"'].*?,\s*line\s+\d+|\bfile:|\\|"
    r"(?:^|[\s\"'=(:,;\[\]{}])(?:[a-z]:|~|\.{1,2})?/[^\s]|"
    r"/(?:home|users|root|tmp|private|var|opt|mnt|work|src|usr|volumes|workspace)/|"
    r"\b(?:authorization\s*:|sk-(?:proj-)?[a-z0-9_-]{16,})",
    re.IGNORECASE,
)
DIAGNOSTICS = {
    "reason",
    "traceback",
    "stderr",
    "stdout",
    "exception",
    "argv",
    "command",
    "environment",
    "cwd",
    "path",
    "log",
}


def sensitive(text):
    return bool(PRIVATE.search(text) or ("%" in text and PRIVATE.search(unquote(text))))


def check_payload(value):
    """Reject instead of editing a prompt after its identity has been computed."""
    if isinstance(value, dict):
        for name, item in value.items():
            if (
                not isinstance(name, str)
                or name.lower() in DIAGNOSTICS
                or sensitive(name)
            ):
                raise Halt("private field in model request")
            check_payload(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            check_payload(item)
    elif isinstance(value, str) and sensitive(value):
        raise Halt("private content in model request")


def check_request(role, request):
    if (
        not isinstance(request, dict)
        or role not in FIELDS
        or request.keys() - FIELDS[role]
    ):
        raise Halt("unexpected model request fields")
    check_payload(request)


def diagnostic(exc):
    """Preserve path-free kernel diagnostics for local evidence replay only."""
    detail = str(exc)
    if not detail or sensitive(detail) or len(detail) > 512 or not detail.isprintable():
        return "diagnostic withheld"
    return detail


def observations(values):
    """Keep numerical CAD evidence and status enums, never free-form error text."""
    if isinstance(values, dict):
        return {
            k: observations(v)
            for k, v in values.items()
            if k.lower() not in DIAGNOSTICS and not sensitive(k)
        }
    if isinstance(values, list):
        return [observations(v) for v in values]
    if isinstance(values, str) and values not in (
        "pass",
        "fail",
        "unverified",
        "material",
        "void",
        "build",
        "validate",
        "worker",
        "xmin",
        "xmax",
        "ymin",
        "ymax",
        "zmin",
        "zmax",
    ):
        return None
    return values
