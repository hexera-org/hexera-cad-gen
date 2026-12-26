"""Stateful investigations. A closed tool menu, persisted observations and no release authority."""

from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from data_gen.cad import attachment, critic, slices
from data_gen.strict import key

from . import assembly_specialists as specialists
from . import assembly_vision as av
from . import inspection_tools as tools
from . import perception
from .production_metadata import write
from .strength_study import read
from .vehicle_checks import require

LIMIT = 5
TARGET = {
    "shaft": "cross-bore and pin alignment",
    "lug": "tip clearance at both opposed pockets",
    "keeper": "insertion AND removal of the formed wire",
}


def context(package, label, visual, nominal, concept=False):
    folder = package / label
    dims = read(
        package.parent
        / "build"
        / (next(k for k, v in av.FAMILIES.items() if v == label) + "-nominal"),
        "recipe.json",
    )["dimensions"]
    if concept:
        folder = folder / "Concept"
        source = read(folder, "candidate.step.json")["reinspection_request"]
    else:
        source = nominal["process"]["request"]
    return (
        folder,
        {k: source[k] for k in ("sha256", "signatures")},
        dims,
        visual["members"],
    )


def menu(state):
    which = state["feature"]
    done = {call["request"]["tool"] for call in state["history"]}
    if len(done) >= LIMIT:
        return []
    required = {"motion", "measure"}
    if which == "lug":
        required.update(("local_gap", "opposite"))
    if state["uncertain"]:
        required.add("section")
    if done >= required:
        return []
    choices = [k for k, v in tools.TOOLS.items() if which in v and k not in done]
    choices.sort(key=lambda k: k not in required)
    return choices[
        : min(
            3, len(required - done) if LIMIT - len(done) <= len(required - done) else 3
        )
    ]


def packet(role, family, graph, visual):
    which = specialists.ROLES[role][0]
    index = visual["family_order"].index(family)
    session = visual["specialists"][role]
    choices = [
        session[k]["predictions"][index]["choice"] for k in ("observation", "followup")
    ]
    raw = visual["perception"]["trials"][which]["batches"]
    observations = [b["decoded"][2 * index] for b in raw]
    feature = set(tools.INTERFACES[which])
    return {
        "role": role,
        "family": family,
        "step_sha256": graph["step_sha256"],
        "feature": which,
        "objective": TARGET[which],
        "interfaces": [
            edge for edge in graph["edges"] if feature == {edge["a"], edge["b"]}
        ],
        "requirements": graph["requirements"],
        "unknown": graph["unknown"],
        "units": "mm",
        "previous_views": choices,
        "observation_codes": observations,
        "uncertain": len(set(choices)) != 1
        or "C" in choices
        or len(set(observations)) != 1
        or "C" in observations,
        "history": [],
        "decisions": [],
    }


def question(state, options):
    req = state["requirements"]
    history = []
    for call in state["history"]:
        tool = call["request"]["tool"]
        data = call["result"]
        if tool == "measure":
            # JSON persistence sorts keys. Use the same semantic order before
            # and after serialization instead of inheriting dict insertion order.
            fields = {
                "shaft": ("pin_diameter_mm", "cross_bore_mm", "radial_mm"),
                "keeper": ("hub_gap_mm", "straight_blank_clearance_mm"),
                "lug": ("tip_gap_mm", "straight_land_mm", "seat_mm2"),
            }[state["feature"]]
            history.append("; ".join(f"{k}={data[k]:.4g}" for k in fields))
        elif tool == "motion":
            if "free_arc_lower_deg" in data:
                history.append(f"free arc >= {data['free_arc_lower_deg']} deg")
            elif "formed_translation_overlap_mm3" in data:
                history.append(
                    f"overlap {min(data['formed_translation_overlap_mm3']):.4g} mm3"
                )
            else:
                history.append(
                    f"core diameter {data['mill']['outer_orbit_floor_core_diameter_mm']:.3g} mm"
                )
        else:
            history.append(tool + " sampled")
    return (
        f"{state['role']} review {state['family']}: {state['objective']}. "
        f"Load {req['torque_nm']} Nm, {req['axial_n']} N. Limit 0.5 deg. Position 0.025 mm. "
        f"Previous feature visible (A yes/B no/C unclear): {'/'.join(state['previous_views'])}. "
        f"Section observation: {observation(state)}. Dimensions mm. No release authority. "
        f"Evidence: {', '.join(history) or 'component overview only'}. Select next inspection. "
        + " ".join(
            f"{letter}: {name}."
            for letter, name in zip("ABC"[: len(options)], options, strict=True)
        )
    )


def observation(state):
    _, a, b, _ = perception.TASKS[state["feature"]]
    choices = set(state["observation_codes"])
    return (
        {"A": a, "B": b}.get(next(iter(choices)), "unclear")
        if len(choices) == 1
        else "inconsistent"
    )


def investigate(files, contexts, states, views, nominals, package):
    for _ in range(LIMIT):
        pending = []
        for i, s in enumerate(states):
            choices = menu(s)
            if not choices:
                continue
            if len(choices) > 1:
                pending.append((i, choices, question(s, choices)))
        selected = {}
        if pending:
            items = [(contexts[i], views[i], q) for i, _, q in pending]
            batch = specialists.batch(files, items)
            for j, (i, choices, q) in enumerate(pending):
                choice = "ABC".index(batch["predictions"][j]["choice"])
                # A third option on a two-tool menu means defer to required evidence.
                selected[i] = choices[choice] if choice < len(choices) else choices[0]
                states[i]["decisions"].append(
                    {
                        "batch": batch,
                        "row": j,
                        "menu": choices,
                        "selected": selected[i],
                        "fallback": choice >= len(choices),
                        "image": views[i]["image"],
                        "history_id": key(states[i]["history"]),
                    }
                )
        active = False
        for i, (s, ctx, nominal) in enumerate(
            zip(states, contexts, nominals, strict=True)
        ):
            choices = menu(s)
            if not choices:
                continue
            active = True
            tool = selected.get(i, choices[0])
            call = tools.invoke(
                ctx,
                nominal,
                {
                    "tool": tool,
                    "feature": s["feature"],
                    "step_sha256": s["step_sha256"],
                },
            )
            call["origin"] = "mandatory" if len(choices) == 1 else "directed"
            s["history"].append(call)
            if "image" in call["result"]:
                views[i] = call["result"]
            write(package / (s["role"] + "-session.json"), states)
        if not active:
            break
    for s in states:
        done = {r["request"]["tool"] for r in s["history"]}
        require({"measure", "motion"} <= done, "missing quantitative checks")
        s["stop"] = "budget" if len(done) == LIMIT else "required evidence collected"
        s["conclusion"] = (
            "unverified: disagreeing or uncertain views"
            if s["uncertain"]
            else "advisory; see independent measurements"
        )


def after(files, package, checks, visual):
    # Reopen the corrected assembly, not the author image, and blind the model
    # to all original answers and geometric clearance decisions.
    items = []
    records = {}
    for family, label in av.FAMILIES.items():
        nominal = checks["cases"][family + "-nominal"]["corners"]["nominal"]
        folder, req, dims, _ = context(
            package, label, visual["cases"][family], nominal, True
        )
        x, z = nominal["process"]["measurements"]["wire"]["center"]
        spec = {
            "axis": "x",
            "focus": [x, 0, z],
            "keys": ["pin", "keeper", "clip"],
            "width": dims["pin"] + 5,
        }
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "assembly.step").write_bytes(
                critic._artifact(folder, "candidate.step", 32 * 1024**2)
            )
            data = av.scene(work, {**req, "section": spec})
            image = slices.png(
                np.fromfile(work / "section.rgb", dtype=np.uint8).reshape(192, 192, 3)
            )
        (folder / "independent.png").write_bytes(image)
        records[family] = {
            **data,
            "spec": spec,
            "step_sha256": req["sha256"],
            "image": "independent",
            "sha256": attachment.digest(image),
        }
        items.append(
            (
                (folder,),
                records[family],
                "Look at the horizontal gold rod. Is a purple piece visible near its right end? A: yes. B: no. C: unclear.",
            )
        )
    return {
        "views": records,
        "batch": specialists.batch(files, items),
        "scope": "Fresh isolated call, same model, not proof of retention or clip elasticity",
    }


def run(package, checks, visual, progress):
    source = read(package, "inputs.json")
    contexts = []
    graphs = {}
    nominals = []
    images = []
    for family, label in av.FAMILIES.items():
        case = visual["cases"][family]
        nominal = checks["cases"][family + "-nominal"]["corners"]["nominal"]
        nominals.append(nominal)
        ctx = context(package, label, case, nominal)
        contexts.append(ctx)
        images.append(tools.semantic(ctx))
        for concept in (False, True):
            folder, req, dims, _ = context(package, label, case, nominal, concept)
            graph = tools.graph(
                req["signatures"], dims, source[family]["load"], req["sha256"], concept
            )
            write(folder / "interfaces.json", graph)
            if not concept:
                graphs[family] = graph
    results = {
        "semantic": images,
        "roles": {},
        "status": visual["status"],
        "release": "HOLD",
    }
    if visual["status"] == "reviewed":
        files = av.lv.weights(av.snapshot())
        for role in specialists.ROLES:
            progress("evidence requests: " + role)
            states = [packet(role, f, graphs[f], visual) for f in av.FAMILIES]
            investigate(files, contexts, states, images.copy(), nominals, package)
            results["roles"][role] = states
        progress("independent candidate sections")
        results["post_revision"] = after(files, package, checks, visual)
    write(package / "investigations.json", results)
    return results


def verify(package, checks, visual):
    log = read(package, "investigations.json")
    require(
        log["status"] == visual["status"] and log["release"] == "HOLD", "stale inquiry"
    )
    source = read(package, "inputs.json")
    samples = {}

    def register(folder, view):
        raw = critic._artifact(folder, view["image"] + ".png")
        require(attachment.digest(raw) == view["sha256"], "changed tool pixels")
        samples[view["sha256"]] = av.pixels(raw)

    batches = {}
    for i, (family, label) in enumerate(av.FAMILIES.items()):
        nominal = checks["cases"][family + "-nominal"]["corners"]["nominal"]
        for concept in (True, False):
            folder, req, dims, _ = context(
                package, label, visual["cases"][family], nominal, concept
            )
            graph = read(folder, "interfaces.json")
            require(
                graph
                == tools.graph(
                    req["signatures"],
                    dims,
                    source[family]["load"],
                    req["sha256"],
                    concept,
                ),
                "changed graph",
            )
            if concept and visual["status"] == "reviewed":
                post = log["post_revision"]
                view = post["views"][family]
                require(
                    view["step_sha256"] == req["sha256"]
                    and post["batch"]["images"][i] == view["sha256"],
                    "wrong revision review",
                )
                register(folder, view)
                batches[key(post["batch"])] = post["batch"]
        start = log["semantic"][i]
        require(start["step_sha256"] == req["sha256"], "wrong component view")
        register(folder, start)
        if visual["status"] != "reviewed":
            continue
        for role in specialists.ROLES:
            record = log["roles"][role][i]
            s = packet(role, family, graph, visual)
            require(
                all(s[k] == record[k] for k in s if k not in ("history", "decisions")),
                "changed context",
            )
            view = start
            for call in record["history"]:
                options = menu(s)
                request = call["request"]
                tool = request["tool"]
                result = call["result"]
                require(
                    tool in options
                    and request
                    == {
                        "tool": tool,
                        "feature": s["feature"],
                        "step_sha256": s["step_sha256"],
                    }
                    and key(request) == call["request_id"]
                    and key([request, result]) == call["evidence_id"],
                    "invalid tool trace",
                )
                if len(options) > 1:
                    decision = record["decisions"][len(s["decisions"])]
                    batch = decision["batch"]
                    j = decision["row"]
                    idx = "ABC".index(batch["predictions"][j]["choice"])
                    require(
                        decision["history_id"] == key(s["history"])
                        and decision["menu"] == options
                        and batch["questions"][j] == question(s, options)
                        and batch["images"][j] == view["sha256"]
                        and decision["selected"]
                        == tool
                        == (options[idx] if idx < len(options) else options[0]),
                        "changed decision",
                    )
                    batches[key(batch)] = batch
                    s["decisions"].append(decision)
                if tool in ("measure", "motion"):
                    require(
                        result == tools.observations(nominal)[tool][s["feature"]],
                        "unbound measurements",
                    )
                else:
                    register(folder, result)
                    view = result
                s["history"].append(call)
            require(
                not menu(s) and s["decisions"] == record["decisions"],
                "incomplete investigation",
            )
    for batch in batches.values():
        av.lv.validate_batch(
            batch,
            np.stack([samples[h] for h in batch["images"]]),
            batch["questions"],
            "ABC",
        )
    return log
