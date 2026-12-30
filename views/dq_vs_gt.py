"""DQ vs GT results: the five criteria per DQ-checked plot, with species-by-species detail.

"Simulate corrections" lets the user upload filled-in clarifications sheets and see this page with
the correct values put into the GT data (dqm/corrections.py). It lives only in this session.
"""

import hashlib

import pandas as pd
import streamlit as st

import config
from dqm import corrections, logic, ui
from dqm.page import start
from dqm.sheets import to_source
from utils.session_manager import _get_data_store, load_data

model = start(
    "DQ vs GT results",
    "Some plots are measured twice: first by the ground truth (GT) team, then by a data quality (DQ) team. "
    "This page compares the two, using only the subplots both teams measured in the same place.",
)


def _shared() -> dict:
    """The tool's shared per-partner store (as dqm.store uses for the model)."""
    store = _get_data_store()["data"]
    return store.setdefault(config.PARTNER, {"gt": None, "dq": None, "fetched_at": None})


def _sources():
    """The GT and DQ data as the checks read them, plus the geometry of the data as collected.
    Built once per loaded case and shared by everyone working on it (it is only read, never
    changed: the corrections go into copies)."""
    tag = model.get("computed_at")
    keep = _shared().get("dqm_corr_src")
    if keep and keep["tag"] == tag:
        return keep
    gt, dq = load_data("gt", config.PARTNER), load_data("dq", config.PARTNER)
    if not gt or not dq or not gt.get("sheets") or not dq.get("sheets"):
        return None
    gt_src, dq_src = to_source(gt["sheets"]), to_source(dq["sheets"])
    keep = {"tag": tag, "gt": gt_src, "dq": dq_src, "prep": corrections.prepare(gt_src, dq_src)}
    _shared()["dqm_corr_src"] = keep
    return keep


sim = None
if model.get("has_dq", True):
    with st.container(key="corr_panel", border=True):
        st.html(
            '<div class="dqm-sec-head"><h3 class="dqm-h3">Simulate corrections</h3>'
            '<span class="dqm-sub">Upload filled-in clarifications sheets to see how this page would look once the '
            "corrected values are in the GT data. Only for you and only while this page is open: nothing is saved, "
            "and the case result keeps using the data as collected.</span></div>"
        )
        files = st.file_uploader(
            "Filled-in clarifications sheets (.xlsx)",
            type=["xlsx"],
            accept_multiple_files=True,
            key="corr_files",
            label_visibility="collapsed",
        )
        if files:
            blobs = [(f.name, f.getvalue()) for f in files]
            sig = hashlib.sha1(
                b"".join(n.encode() + hashlib.sha1(b).digest() for n, b in blobs)
                + str(model.get("computed_at")).encode()
            ).hexdigest()
            done = st.session_state.get("dqm_corr")
            if not done or done["sig"] != sig:
                rows, problems, blank = [], [], 0
                for name, data in blobs:
                    r, p, b = corrections.read_sheet(name, data)
                    rows += r
                    problems += p
                    blank += b
                first = (_shared().get("dqm_corr_src") or {}).get("tag") != model.get("computed_at")
                with st.spinner(
                    "Putting the corrections in and comparing again…"
                    + (" The first time takes a little longer." if first else "")
                ):
                    src = _sources()
                    if src is None:
                        st.warning("The GT and DQ data are not loaded in this session. Fetch the data again first.")
                        st.stop()
                    res = corrections.simulate(model, src["gt"], src["dq"], src["prep"], rows)
                done = {
                    "sig": sig,
                    "files": [n for n, _ in blobs],
                    "rows": len(rows) + blank + len(problems),
                    "blank": blank,
                    "used": res["used"],
                    "problems": problems + res["problems"],
                    "model": res["model"],
                }
                st.session_state["dqm_corr"] = done
            sim = done
        else:
            st.session_state.pop("dqm_corr", None)

        if sim:
            n_used, n_bad = len(sim["used"]), len(sim["problems"])
            plots_hit = {u["key"].split("/")[0] for u in sim["used"]}
            before = {r["gi"]: r for r in model["dqr"]}
            n_changed = sum(1 for r in sim["model"]["dqr"] if before.get(r["gi"]) != r)
            n_flip = sum(1 for r in sim["model"]["dqr"] if before.get(r["gi"], r)["pass_"] != r["pass_"])
            st.html(
                f'<span style="font-size:13px;color:rgba(49,51,63,.7)">{sim["rows"]} rows in '
                f"{len(sim['files'])} sheet{'' if len(sim['files']) == 1 else 's'} · {n_used} corrections used · "
                f"{sim['blank']} left blank (value is fine) · {n_bad} could not be used. "
                f"{len(plots_hit)} plot{'' if len(plots_hit) == 1 else 's'} corrected, {n_changed} DQ-checked "
                f"plot{'' if n_changed == 1 else 's'} with changed numbers, "
                + (f"{n_flip} with a different result." if n_flip else "no result changes.")
                + "</span>"
            )
            view = st.segmented_control(
                "Show",
                ["As collected", "With corrections"],
                default="With corrections",
                key="corr_view",
                label_visibility="collapsed",
            )
            if n_used:
                with st.expander(f"The {n_used} corrections used"):
                    st.dataframe(
                        pd.DataFrame(
                            [
                                {
                                    "Key": u["key"],
                                    "Species": u["species"],
                                    "Attribute": u["attribute"],
                                    "Current value": logic._fmt(u["current"]) if u["current"] is not None else "",
                                    "Correct value": logic._fmt(u["correct"]),
                                    "File": u["file"],
                                }
                                for u in sim["used"]
                            ]
                        ),
                        hide_index=True,
                        use_container_width=True,
                    )
            if n_bad:
                with st.expander(f"{n_bad} row{'' if n_bad == 1 else 's'} could not be used"):
                    st.dataframe(
                        pd.DataFrame(
                            [
                                {"File": p.get("file", ""), "Key": p.get("key", ""), "Why": p["why"]}
                                for p in sim["problems"]
                            ]
                        ),
                        hide_index=True,
                        use_container_width=True,
                    )
            if view != "With corrections":
                sim = None
    ui.gap(24)

if sim:
    st.html(
        '<div style="padding:10px 14px;border-radius:8px;background:rgba(28,131,225,.1);color:#004280;font-size:14px;'
        'font-weight:600">Simulation: showing the results with corrections. Numbers that changed say what they '
        "were as collected.</div>"
    )
    ui.gap(16)
    data = logic.dq_vs_gt(sim["model"], base=model, corrections=sim["used"])
else:
    data = logic.dq_vs_gt(model)
ui.html("dq.html", **data, has_dq=model.get("has_dq", True))
