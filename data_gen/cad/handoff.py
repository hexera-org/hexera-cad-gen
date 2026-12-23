"""Offline operator-mediated review. Replay decisions, never inference or approvals."""

import fcntl
import json
import os
import secrets
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import ledger, privacy
from ..run import write
from ..strict import key, loads
from . import astra, critic, recipes, session

VERSION = "data-gen/handoff/1"


class Pending(Exception):
    """Stop the draft before any private check. Not an invalid model reply."""

    def __init__(self, role, request, binding):
        super().__init__(role)
        self.role = role
        self.request = request
        self.binding = binding


class ReplayError(RuntimeError):
    """Never let a replay mismatch be converted to ordinary author feedback."""


def _validate_edit(action, previous, public):
    if not isinstance(action, dict) or action.get("tool") not in ("build", "edit"):
        raise ValueError("expected replacement or patch")
    privacy.check_payload(action)
    if action["tool"] == "edit":
        session.fields(action, ["tool", "steps"])
        program = session.patch(previous, action["steps"])
    else:
        session.fields(action, ["tool", "program"])
        program = action["program"]
    if not program or key(program) == key(previous):
        raise ValueError("expected a changed design")
    session.lower(program, {k: v[0] for k, v in public["parameters"].items()})


class Transcript:
    def __init__(self, state, work):
        self.state = state
        self.work = work
        self.index = 0
        self.turn = 0
        self.digest = key([VERSION, state["nonce"]])
        params = state["task"]["public"]["parameters"]
        self.settings = critic.review_settings(
            params, state.get("review_variants", False)
        )
        # Two camera tickets per setting and one edit between rounds.
        self.limit = (2 * len(self.settings) + 1) * critic.ROUNDS - 1
        self.repair_scope = (
            critic.RepairScope(state["scope"]) if state["scope"] is not None else None
        )

    def exchange(self, role, request, geometry=None):
        events = self.state["events"]
        if self.index >= self.limit:
            raise ReplayError("review budget exceeded")
        binding = key(
            [
                self.digest,
                self.index,
                self.turn,
                role,
                geometry,
                request,
                events[: self.index],
            ]
        )
        if self.index == len(events):
            raise Pending(role, request, binding)
        event = events[self.index]
        if event["binding"] != binding or event["role"] != role:
            raise ReplayError("review evidence changed")
        self.index += 1
        return deepcopy(event["reply"])

    def author(self, request):
        self.turn += 1
        if self.turn == 1:
            return {"tool": "build", "program": self.state["program"]}
        if "review" in request["feedback"]:
            return self.exchange("author", request)
        if not request["previous"] or request["feedback"].get("invalid_action"):
            raise ReplayError("invalid draft")
        return {"tool": "submit"}

    def __call__(self, request):
        # Raw STEP export time varies on replay. Bind to the worker's stable
        # geometry and exact rendered request (including every PNG byte).
        folder = critic.review_folder(
            self.work / f"turn-{self.turn}",
            self.settings.index(request["spec"]["values"]),
        )
        preview = folder / "preview/report.json"
        return self.exchange(
            "reviewer", request, loads(preview.read_bytes())["step_sha256"]
        )


def _publish(root, state, pending):
    packet = deepcopy(pending.request)
    images = []
    if pending.role == "reviewer":
        packet["instructions"] = packet["instructions"].replace(
            "Decode each png_hex as a PNG image.", "Inspect the supplied PNGs in order."
        )
        for i, view in enumerate(packet["images"]):
            raw = bytes.fromhex(view.pop("png_hex"))
            astra._validate_image(raw, view)
            images.append(raw)
            view.update(image=f"view-{i}.png", sha256=sha256(raw).hexdigest())
    else:
        packet["instructions"] = (
            "Verify the visual suspicion against the public brief. Return one edit with steps or build with program. No other actions."
        )
    token = secrets.token_hex(16)
    packet.update(role=pending.role, ticket=token)
    with TemporaryDirectory(dir=root) as tmp:
        folder = Path(tmp)
        write(folder / "request.json", packet)
        if images:
            write(folder / "astra.json", astra.body(pending.request, ticket=token))
        for i, raw in enumerate(images):
            (folder / f"view-{i}.png").write_bytes(raw)
        folder.rename(root / token)
    state["pending"] = {
        "role": pending.role,
        "binding": pending.binding,
        "ticket": token,
        "packet_id": key(packet),
    }
    ledger.checkpoint(root / "state.json", state)
    return {
        "status": "awaiting_" + pending.role,
        "ticket": token,
        "request": token + "/request.json",
    }


def _packet(root, entry):
    ticket = entry["ticket"]
    if (
        not isinstance(ticket, str)
        or len(ticket) != 32
        or any(c not in "0123456789abcdef" for c in ticket)
    ):
        raise ValueError("invalid ticket")
    folder = Path(ticket)
    packet = loads(critic._artifact(root, folder / "request.json"))
    if (
        key(packet) != entry["packet_id"]
        or packet["role"] != entry["role"]
        or packet["ticket"] != ticket
    ):
        raise ValueError("changed review packet")
    if entry["role"] == "reviewer":
        for i, view in enumerate(packet["images"]):
            raw = critic._artifact(root, folder / f"view-{i}.png", 8 * 1024**2)
            if sha256(raw).hexdigest() != view.pop("sha256"):
                raise ValueError("changed review image")
            del view["image"]
            view["png_hex"] = raw.hex()
        del packet["ticket"], packet["role"]
        packet["instructions"] = critic.instructions(
            packet["parameters"], packet["spec"]["values"]
        )
        if loads(
            critic._artifact(root, folder / "astra.json", 24 * 1024**2)
        ) != astra.body(packet, ticket=ticket):
            raise ValueError("changed vision packet")
    return packet


def _accept(root, state, ticket, reply, api):
    pending = state["pending"]
    if not pending or pending["ticket"] != ticket:
        raise ValueError("stale or closed review")
    for event in state["events"]:
        _packet(root, event)
    packet = _packet(root, pending)
    if pending["role"] == "reviewer":
        if api:
            reply = astra.answer(reply, packet, ticket=ticket)
        reply = critic.validate_reply(reply, packet)
    else:
        if api:
            raise ValueError("vision response cannot author a program")
        _validate_edit(reply, packet["previous"], state["task"]["public"])
    state["events"].append(
        {**pending, "reply": reply, "source": "response" if api else "manual"}
    )
    state["pending"] = None


def _run(root, state):
    task = state["task"]
    grid, spec = session.validate(task)
    with TemporaryDirectory(dir=root) as tmp:
        work = Path(tmp) / "session"
        replay = Transcript(state, work)
        try:
            record, program = session.draft(
                task["public"],
                work,
                replay.author,
                "offline-handoff",
                2 * critic.ROUNDS,
                task=task,
                reviewer=replay,
                review_variants=state.get("review_variants", False),
            )
        except Pending as pending:
            return _publish(root, state, pending)
        if replay.index != len(state["events"]):
            raise ReplayError("incomplete replay")
        record["handoff_id"] = key(state["events"])
        if program is not None:
            record = session.adjudicate(task, work, record, program, grid, spec)
        else:
            write(work / "result.json", record)
        work.rename(root / "session")
    state["status"] = record["status"]
    ledger.checkpoint(root / "state.json", state)
    return {
        "status": record["status"],
        "turns": record["turns"],
        "reviews": len(record["reviews"]),
        "handoff_id": record["handoff_id"],
    }


def start(root, task, program, scope=None, *, review_variants=False):
    session.validate(task)
    if type(review_variants) is not bool:
        raise ValueError("expected boolean review policy")
    _validate_edit({"tool": "build", "program": program}, [], task["public"])
    if scope is not None:
        critic.RepairScope(scope)
    root.mkdir(mode=0o700)
    state = {
        "schema": VERSION,
        "nonce": secrets.token_hex(16),
        "task": task,
        "program": program,
        "scope": scope,
        "review_variants": review_variants,
        "events": [],
        "status": "active",
    }
    # Use the same canonical ordering of parameter axes on every invocation.
    return _run(root, loads(json.dumps(state, sort_keys=True, allow_nan=False)))


def _active(root):
    state = loads(critic._artifact(root, "state.json"))
    if (
        state.pop("checksum") != key(state)
        or state["schema"] != VERSION
        or state["status"] != "active"
        or (root / "session").exists()
        or (root / "session").is_symlink()
    ):
        raise ValueError("closed or damaged review")
    return state


def pending(root):
    recipes.private(root)
    entry = _active(root)["pending"]
    _packet(root, entry)
    return {
        "status": "awaiting_" + entry["role"],
        "ticket": entry["ticket"],
        "request": entry["ticket"] + "/request.json",
    }


def resume(root, ticket, reply, *, api=False):
    recipes.private(root)
    lock = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        state = _active(root)
        _accept(root, state, ticket, reply, api)
        return _run(root, state)
    finally:
        os.close(lock)
