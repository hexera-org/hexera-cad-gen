"""Human-readable experimental plates, separate from production BOM entries."""

from html import escape


def gallery(report, depth):
    html = [
        '<section><h2>Plate inspection and recovery pilot</h2><p><b>Injected defects on copies only · HOLD</b> · <a href="PlatePilot/pilot.json">Measurements, maps and decisions</a></p>',
        "<p>Compare aligned nominal and changed sections. Peak is the strongest patch; ranked pools the neighborhoods of all bolt holes. Both use the same reference. Red shows relative encoder change, not an interference volume.</p>",
        "<table><thead><tr><th>Single changes</th><th>Method</th><th>Center peak</th><th>Sweep peak</th><th>Sweep ranked</th></tr></thead><tbody>",
    ]
    for split, stats in report["summary"].items():
        for method, sweep in stats["scores"]["sweep"].items():
            middle = stats["scores"]["middle"][method]
            n = stats["single"]
            html.append(
                f"<tr><td>{escape(split)}</td><td>{escape(method)}</td><td>{middle['localized']}/{n}</td><td>{sweep['localized']}/{n}</td><td>{sweep['ranked']}/{n}</td></tr>"
            )
    html.append("</tbody></table>")
    audit = depth["audit"]
    hits = ", ".join(
        f"{escape(m)}: {n}/{audit['novel_transfer_inputs']}"
        for m, n in audit["novel_ranked_hits"].items()
    )
    html.append(
        f'<p><a href="PlatePilot/depth.json">Projection audit</a>: {audit["reused_from_initial"]} transfer sweeps repeat initial inputs. Ranked locations on distinct new image pairs only: {hits}. Same two designs, not an independent holdout.</p>'
    )
    html.append(
        "<p>After scoring, measured changes guide local sections. Left to right: YZ, XZ, XY. Red is added material, cyan is missing material. Sections do not show every possible change.</p>"
    )
    details = {(r["design"], r["stem"]): r.get("section") for r in depth["rows"]}
    if not report["features"]:
        html.append(
            "<p>Encoder unavailable. Pixel comparison only. No recuts authorized.</p>"
        )
    for split, stats in report["summary"].items():
        html.append(
            f"<p>{escape(split.title())}: {stats['attempted']} one-cut trials, {stats['recovered']} matched nominal geometry, {stats['rejected']} rejected, {stats['vetoed']} vetoed before editing. Unchanged controls: {stats['controls']}; double defects: {stats['multi']}. Neither group enters the single-change score.</p>"
        )
    html.append(
        "<p>Every recut requires an independent solid-gauge clash. Reopened results must clear all gauges and have zero measured material difference in both directions. No trial replaces the original.</p>"
    )
    for label, data in report["designs"].items():
        base = "PlatePilot/" + escape(label, quote=True) + "/"
        html.append(
            f"<details><summary>{escape(label)} · {len(data['cases'])} trial copies</summary>"
        )
        for case in data["cases"]:
            stem = base + escape(case["stem"], quote=True)
            edits = (
                ", ".join(
                    f"{escape(kind)} at hole {i + 1}" for i, kind in case["edits"]
                )
                or "unchanged control"
            )
            html.append(
                f'<h3>{edits}</h3><p><a href="{stem}.step">Trial STEP</a> · <a href="{stem}.step.json">Gauges</a> · {escape(case["outcome"])}'
            )
            if "correction" in case:
                record = case["correction"]
                path = base + escape(record["file"], quote=True)
                html.append(
                    f' · <a href="{path}">Recut trial</a> · <a href="{path}.json">Residual {record["delta"]["symmetric_difference_mm3"]:.6g} mm³</a>'
                )
            html.append("</p><div>")
            views = [
                ("Nominal sweep", "source-sweep.png"),
                ("Middle section", case["views"]["middle"]["image"]),
                ("Depth sweep", case["views"]["sweep"]["image"]),
            ]
            if report["features"]:
                views.append(
                    (
                        "Encoder response",
                        case["predictions"]["sweep"]["encoder"]["overlay"],
                    )
                )
            for title, name in views:
                html.append(
                    f'<figure><img loading="lazy" src="{base}{escape(name, quote=True)}" alt="{title}"><figcaption>{title}</figcaption></figure>'
                )
            html.append("</div>")
            section = details[label, case["stem"]]
            if section:
                path = base + escape(section["image"], quote=True)
                html.append(
                    f'<figure><a href="{path}"><img loading="lazy" src="{path}" alt="Orthogonal material differences"></a><figcaption>Post-score geometry · {escape(section["status"].replace("_", " "))}</figcaption></figure>'
                )
        html.append("</details>")
    html.append("</section>")
    return "".join(html)
