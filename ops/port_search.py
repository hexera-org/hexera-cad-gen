"""Blind visual port localization, scored only after all model decisions close."""

from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from data_gen.cad import attachment, critic, fit, port_worker, thread
from data_gen.strict import key

from . import assembly_vision as av
from . import local_vision as lv
from . import port_detail, port_witness
from .production_metadata import HOLD, write
from .strength_study import read
from .vehicle_checks import require

OPTIONS = "ABCDE"
ORDERS = (
    ("left", "middle", "right", "clear", "unclear"),
    ("clear", "right", "middle", "left", "unclear"),
)
SCOPE = "Three-port synthetic coupons only. No gauge result or defect position in model inputs. Not a release check."


def prompt(order):
    names = {"clear": "all gaps open", "unclear": "unclear"}
    return (
        "Each row has four blue blocks with three white gaps. In ANY row, which gap has a blue bar joining its two neighboring blocks? "
        + " ".join(
            f"{letter}: {names.get(name, name)}."
            for letter, name in zip(OPTIONS, order, strict=True)
        )
    )


def generate(work):
    return thread._worker(work, "cad.port_worker", port_worker.REQUEST, "ports.json")[
        "rows"
    ]


def corpus(work, rows):
    images = {}
    for i, row in enumerate(rows):
        raw = critic._artifact(work, f"part-{i:02}.png")
        require(
            attachment.digest(raw) == row["image_sha256"]
            and attachment.digest(critic._artifact(work, f"part-{i:02}.step"))
            == row["sha256"],
            "changed port fixture",
        )
        images[row["sha256"]] = av.pixels(raw)
    require(
        len(rows) == len(images) == len({r["image_sha256"] for r in rows}) == 12,
        "duplicate port fixture",
    )
    return images


def truth(row):
    verdicts = [fit.verdict(g, 0) for g in row["gauges"]]
    require(
        len(verdicts) == 3
        and set(verdicts) <= {"clear", "interference"}
        and verdicts.count("interference") <= 1,
        "ambiguous port gauge",
    )
    if "interference" not in verdicts:
        return "clear"
    return port_worker.POSITIONS[1 + verdicts.index("interference")]


def classify(files, images, progress, folder):
    prompts = list(map(prompt, ORDERS))
    for i, digest in enumerate(sorted(images)):
        if progress:
            progress(f"blind port search {i + 1}/{len(images)}")
        batch = lv.infer(files, np.stack([images[digest]] * 2), prompts, OPTIONS)
        write(
            folder / f"vote-{i:02}.json",
            {"step_sha256": digest, "prompts": prompts, **batch},
        )


def decode(batch, image, digest):
    prompts = list(map(prompt, ORDERS))
    require(
        batch["step_sha256"] == digest and batch["prompts"] == prompts,
        "changed port question or part",
    )
    lv.validate_batch(batch, np.stack([image] * 2), prompts, OPTIONS)
    answers = [
        order[OPTIONS.index(p["choice"])]
        for p, order in zip(batch["predictions"], ORDERS, strict=True)
    ]
    return {
        "orders": answers,
        "decision": answers[0] if answers[0] == answers[1] else "unclear",
    }


def score(labels, answers):
    require(
        set(labels) == set(port_worker.POSITIONS) and set(answers) <= set(ORDERS[0]),
        "invalid port labels",
    )
    pairs = list(zip(labels, answers, strict=True))
    defects = sum(t != "clear" for t in labels)
    hits = sum(t != "clear" and t == p for t, p in pairs)
    wrong = sum(t != "clear" and p not in ("clear", "unclear", t) for t, p in pairs)
    return {
        "cases": len(pairs),
        "defects": defects,
        "localized": hits,
        "wrong_port": wrong,
        "correct": sum(t == p for t, p in pairs),
        "false_clears": sum(t != "clear" and p == "clear" for t, p in pairs),
        "false_alarms": sum(
            t == "clear" and p not in ("clear", "unclear") for t, p in pairs
        ),
        "abstentions": answers.count("unclear"),
        "defect_recall": (hits + wrong) / defects,
        "localization_recall": hits / defects,
    }


def evaluate(folder, rows, images, reviewed):
    votes = {}
    if reviewed:
        for i, digest in enumerate(sorted(images)):
            batch = read(folder, f"vote-{i:02}.json")
            votes[digest] = {
                **decode(batch, images[digest], digest),
                "batch_id": key(batch),
                "vote": f"vote-{i:02}.json",
            }
    observed = port_witness.survey(folder, rows, images)
    labels = list(map(truth, rows))
    require(
        [(r["profile"], label) for r, label in zip(rows, labels, strict=True)]
        == [
            (profile, target)
            for profile in port_worker.PROFILES
            for target in port_worker.POSITIONS
        ],
        "port mutation not confirmed",
    )
    witnesses = [observed[r["sha256"]] for r in rows]
    sweep = []
    for label, case in zip(labels, witnesses, strict=True):
        case["gauge"] = label
        answer = case["sweep"]["decision"]
        if answer not in ("clear", "unclear") and not all(
            hit["confirmed"] for hit in case["sweep"]["hits"]
        ):
            answer = "unclear"
        case["confirmed_search"] = answer
        sweep.append(answer)
    result = {
        "schema": "hexera/port-search/1",
        "scope": SCOPE,
        **HOLD,
        "planes_y_mm": list(port_worker.PLANES),
        "rows": rows,
        "witnesses": observed,
        "deterministic": {
            "central": score(labels, [c["central"] for c in witnesses]),
            "sweep": score(labels, sweep),
            "confirmed_points": sum(
                hit["confirmed"] for c in witnesses for hit in c["sweep"]["hits"]
            ),
        },
        "votes": votes,
        "model": lv.MODEL,
        "revision": lv.REVISION,
        "worker": attachment.digest(lv.WORKER.read_bytes()),
        "status": "reviewed" if reviewed else "unavailable",
    }
    if reviewed:
        ordered = [votes[r["sha256"]] for r in rows]
        detail = port_detail.evaluate(folder, images)
        # The SAME crop often appears on multiple coupons. Do not count it as
        # independent evidence of perception, or allow conflicting targets.
        targets = {}
        for row, label in zip(rows, labels, strict=True):
            for name, window in zip(
                port_worker.POSITIONS[1:], detail["windows"][row["sha256"]], strict=True
            ):
                expected = "yes" if name == label else "no"
                require(
                    targets.setdefault(window["tensor_sha256"], expected) == expected,
                    "conflicting crop labels",
                )
        detail["unique_correct"] = sum(
            detail["votes"][h]["answer"] == truth for h, truth in targets.items()
        )
        detail["unique_abstentions"] = sum(
            v["answer"] == "unclear" for v in detail["votes"].values()
        )
        detail["score"] = score(
            labels, [detail["decisions"][r["sha256"]] for r in rows]
        )
        result["detail"] = detail
        result["robust"] = score(labels, [v["decision"] for v in ordered])
        result["individual"] = [
            score(labels, [v["orders"][j] for v in ordered]) for j in (0, 1)
        ]
        result["disagreements"] = sum(v["orders"][0] != v["orders"][1] for v in ordered)
    return result


def gallery(report):
    pages = [
        '<h2>Blind three-port search</h2><p><a href="PortSearch/search.json">Measurements and answers</a> · Each coupon has three passages. Rows show sections at Y = −1, 0, +1 mm. Only a clear gauge on all three passages means clear in this test.</p>'
    ]
    if report["status"] == "reviewed":
        score = report["robust"]
        pages.append(
            f"<p>Ministral located {score['localized']}/{score['defects']} obstructions in both answer orders. Across {score['cases']} coupons: {score['wrong_port']} wrong locations, {score['false_clears']} false clears, {score['false_alarms']} false alarms and {score['abstentions']} abstentions ({report['disagreements']} order disagreements).</p>"
        )
        decisions = {row["decision"] for row in report["votes"].values()}
        if len(decisions) == 1:
            pages.append(
                f"<p><b>Same answer on every coupon: {next(iter(decisions))}.</b> Agreement across orders does not show that the model used the image.</p>"
            )
        detail = report["detail"]
        tally = detail["score"]
        pages.append(
            f"<p>Individual gap follow-up (development only): {tally['localized']}/{tally['defects']} localized, {tally['wrong_port']} wrong locations, {tally['false_clears']} false clears, {tally['false_alarms']} false alarms, {tally['abstentions']} abstentions. Same 12 coupons: {detail['unique_correct']}/{detail['unique_tensors']} distinct crops correct in both orders across 36 gaps.</p>"
        )
        pages.append(
            "<details><summary>Inspect unique crops · horizontal magnification 4×</summary><div>"
        )
        for vote in detail["votes"].values():
            pages.append(
                f'<figure><img src="PortSearch/{vote["image"]}" alt="Magnified gap"><figcaption>Blue bar? <a href="PortSearch/{vote["batch"]}">{vote["answer"]}</a></figcaption></figure>'
            )
        pages.append("</div></details>")
    else:
        pages.append("<p>Model unavailable. No model score.</p>")
    checks = report["deterministic"]
    pages.append(
        f"<p>Separate deterministic check: center section located {checks['central']['localized']}/{checks['central']['defects']}; three sections located {checks['sweep']['localized']}/{checks['sweep']['defects']}, with {checks['confirmed_points']} material points confirmed in STEP. No model credit. Empty sampled planes cannot establish clearance.</p>"
    )
    pages.append(
        "<details><summary>Inspect all twelve coupons and model votes</summary><div>"
    )
    for i, row in enumerate(report["rows"]):
        stem = f"PortSearch/part-{i:02}"
        sample = report["witnesses"][row["sha256"]]
        vote = report["votes"].get(row["sha256"])
        text = (
            f'<a href="PortSearch/{vote["vote"]}">{vote["decision"]}</a>'
            if vote
            else "unavailable"
        )
        if vote:
            text += f" · follow-up: {report['detail']['decisions'][row['sha256']]}"
        pages.append(
            f'<figure><a href="{stem}.png"><img src="{stem}.png" alt="Three physical sections of coupon {i + 1}"></a><figcaption><a href="{stem}.step">{row["profile"]} STEP</a> · <a href="{stem}.step.json">gauge: {sample["gauge"]}</a> · model: {text} · sweep: {sample["confirmed_search"]}</figcaption></figure>'
        )
    pages.append("</div></details>")
    return "".join(pages)


def run(package, reviewed, progress=None):
    folder = package / "PortSearch"
    folder.mkdir(mode=0o700)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        rows = generate(work)
        images = corpus(work, rows)
        for i, row in enumerate(rows):
            for ext in ("png", "step"):
                name = f"part-{i:02}.{ext}"
                (folder / name).write_bytes(critic._artifact(work, name))
            write(
                folder / f"part-{i:02}.step.json",
                {**row, "units": "mm", "scope": SCOPE, **HOLD},
            )
    if reviewed:
        files = lv.weights(av.snapshot())
        classify(files, images, progress, folder)
        port_detail.classify(files, images, progress, folder)
    result = evaluate(folder, rows, images, reviewed)
    write(folder / "search.json", result)
    return result


def verify(package, reviewed):
    folder = package / "PortSearch"
    with TemporaryDirectory() as tmp:
        rows = generate(Path(tmp))
    images = corpus(folder, rows)
    for i, row in enumerate(rows):
        require(
            read(folder, f"part-{i:02}.step.json")
            == {**row, "units": "mm", "scope": SCOPE, **HOLD},
            "changed port sidecar",
        )
    report = evaluate(folder, rows, images, reviewed)
    require(report == read(folder, "search.json"), "altered port evidence")
    return report
