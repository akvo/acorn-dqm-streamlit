"""Vegetation checks: findings per enumerator, the QC report checks, and the daily review of flagged trees."""

import csv
import io

import pandas as pd
import streamlit as st

from dqm import logic, review, ui
from dqm.page import start
from dqm.store import ALL, filters, get_model

PAGE = 100  # rows shown at a time in the flagged-trees table
REVIEW_OPTS = ["Not yet reviewed", "Reviewed: genuine problem", "Reviewed: checked, fine", "All trees"]
TOPICS = ["All flags", "Height", "Stems", "Circumference"]


def _decision(saved: dict, t: dict):
    """The saved decision for tree t, if it was reviewed with the same set of flags."""
    return (saved.get(t["key"]) or {}).get(review.check_code(t["codes"]))


def _correction_csv() -> str:
    m = get_model()
    f = filters(m)
    saved = review.load(m["case"])
    vz = logic.vegetation(m, f)
    head = [
        "Check",
        "Enumerator",
        "Date collected",
        "Key",
        "Species",
        "Finding",
        "Detail",
        *[lab for _, lab in logic.TREE_COLS],
        "Why flagged",
    ]
    blank = [""] * len(logic.TREE_COLS)
    out = []

    def d(t):
        return t[6:10] + t[3:5] + t[:2] if t and len(t) == 10 else ""

    for g in vz["groups"]:
        for c in g["checks"]:
            if c["code"] == "UNCLASS":
                for o in c["others"]:
                    for x in o["entries"]:
                        out.append(
                            (
                                d(x["day"]),
                                x["e"],
                                [
                                    'Unclassified species ("other")',
                                    x["e"],
                                    x["day"],
                                    x["kFull"],
                                    "",
                                    o["name"],
                                    f"{o['cat']} · {x['n']} {'tree' if x['n'] == 1 else 'trees'}",
                                    *blank,
                                    "",
                                ],
                            )
                        )
            else:
                for r in c["rows"]:
                    out.append(
                        (
                            d(r["date"]),
                            r["e"],
                            [c["name"], r["e"], r["date"], r["kFull"], "", r["finding"], r["detail"], *blank, ""],
                        )
                    )
    for t in logic.trees(m, f):
        dec = _decision(saved, t)
        if dec and dec["genuine"]:
            vals = ["" if t["vals"][c] == "—" else t["vals"][c] for c, _ in logic.TREE_COLS]
            out.append(
                (
                    d(t["date"]),
                    t["e"],
                    ["Flagged tree", t["e"], t["date"], t["key"], t["species"], "", "", *vals, logic.tree_reasons(t)],
                )
            )
    out.sort(key=lambda x: (x[0], x[1].lower()))
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(head)
    w.writerows([r for _, _, r in out])
    return "﻿" + buf.getvalue()


m = get_model()
case = (m or {}).get("case", "case").replace(" ", "_")
f0 = filters(m) if m else None
suffix = "" if not f0 or f0["enum"] == ALL else "_" + f0["enum"].replace(" ", "_")
model = start(
    "Vegetation checks",
    "These checks look for unlikely or incomplete answers in the vegetation data: missing subplots, unnamed species, and trees whose "
    "height, stems or circumference stand out. They don't decide payment, but errors here can make plots fail the DQ comparison, so fix them before delivery.",
    download=(
        "Download vegetation correction sheet (.csv)",
        _correction_csv,
        f"{case}_vegetation_correction_sheet{suffix}.csv",
    ),
)
f = filters(model)
ui.html("veg_top.html", **logic.vegetation(model, f))
ui.gap(12)

# ---------------------------------------------------------------- flagged trees with daily review
all_trees = logic.trees(model, f)
saved = review.load(model["case"])
for t in all_trees:
    t["dec"] = _decision(saved, t)

with st.container(key="trees_panel", border=True):
    st.html(
        f'<div style="display:flex;align-items:center;gap:10px"><h3 class="dqm-h3" style="flex:1">Flagged trees</h3>'
        f'<span class="dqm-count" style="background:rgba(255,43,43,.1);color:#B3261E">{len(all_trees)} trees</span></div>'
    )
    ui.html("trees_intro.html")
    c1, c2, c3 = st.columns(3)
    with c1:
        rv = st.selectbox("Review", REVIEW_OPTS, key="tr_rv")
    with c2:
        tp = st.selectbox("Show", TOPICS, key="tr_tp")
    with c3:
        sp = st.selectbox("Species", ["All species"] + sorted({t["species"] for t in all_trees}), key="tr_sp")

    def keep(t):
        if rv == "Not yet reviewed" and t["dec"]:
            return False
        if rv == "Reviewed: genuine problem" and not (t["dec"] and t["dec"]["genuine"]):
            return False
        if rv == "Reviewed: checked, fine" and not (t["dec"] and not t["dec"]["genuine"]):
            return False
        if tp == "Height" and not t["tH"] or tp == "Stems" and not t["tS"] or tp == "Circumference" and not t["tC"]:
            return False
        return sp == "All species" or t["species"] == sp

    rows = [t for t in all_trees if keep(t)]
    lim_key = f"tr_lim:{rv}:{tp}:{sp}"
    lim = st.session_state.get(lim_key, PAGE)
    shown = rows[:lim]
    ui.html("trees_legend.html", shown=f"Showing {len(shown)} of {len(rows)} trees")
    prog_slot = st.container(key="tr_progress", border=True)  # filled below, once the ticks are known

    # table: one row per tree; the tick box is the only editable column
    cols = [c for c, _ in logic.TREE_COLS]
    data = pd.DataFrame(
        [
            {
                "Genuine problem": bool(t["dec"]["genuine"]) if t["dec"] else False,
                "Review": (
                    ("Genuine problem" if t["dec"]["genuine"] else "Checked, fine")
                    + f" · {t['dec']['at']} · {t['dec']['by']}"
                )
                if t["dec"]
                else "Not yet reviewed",
                "Enumerator": t["e"],
                "Submitted": t["date"],
                "Species": t["species"],
                **{lab: t["vals"][c] for c, lab in logic.TREE_COLS},
                "Why flagged": logic.tree_reasons(t),
                "Vegetation key": t["key"],
            }
            for t in shown
        ]
    )
    editor_key = "tr_ed:" + str(
        abs(hash((rv, tp, sp, lim, tuple(t["key"] for t in shown), tuple(bool(t["dec"]) for t in shown))))
    )
    if len(data):

        def style(df):
            css = pd.DataFrame("", index=df.index, columns=df.columns)
            for i, t in enumerate(shown):
                for c, lab in logic.TREE_COLS:
                    k = t["flags"].get(c)
                    if k:
                        css.iat[i, df.columns.get_loc(lab)] = (
                            f"background-color:{logic.ST[k]['bg']};color:{logic.ST[k]['fg']};font-weight:600"
                        )
                if not t["dec"]:
                    css.iat[i, df.columns.get_loc("Review")] = "color:rgba(49,51,63,.5)"
                elif t["dec"]["genuine"]:
                    css.iat[i, df.columns.get_loc("Review")] = (
                        "color:#B3261E;background-color:rgba(255,43,43,.08);font-weight:600"
                    )
                else:
                    css.iat[i, df.columns.get_loc("Review")] = (
                        "color:#177233;background-color:rgba(33,195,84,.08);font-weight:600"
                    )
            return css

        edited = st.data_editor(
            data.style.apply(style, axis=None),
            key=editor_key,
            hide_index=True,
            use_container_width=True,
            height=min(38 + 35 * len(data), 640),
            disabled=[c for c in data.columns if c != "Genuine problem"],
            column_config={
                "Genuine problem": st.column_config.CheckboxColumn(
                    "Genuine problem", help="Tick if this tree needs correcting", width=130, pinned=True
                ),
                "Why flagged": st.column_config.TextColumn("Why flagged", width="large"),
                "Vegetation key": st.column_config.TextColumn(
                    "Vegetation key", width="medium", help="Click the cell and press Cmd+C / Ctrl+C to copy"
                ),
            },
        )
        ticks = list(edited["Genuine problem"])
        # a reviewed tree whose tick was changed: save the new decision straight away
        changed = [(t, tk) for t, tk in zip(shown, ticks) if t["dec"] and bool(t["dec"]["genuine"]) != bool(tk)]
        if changed:
            review.save(
                model["case"],
                [
                    {
                        "item_key": t["key"],
                        "check_code": review.check_code(t["codes"]),
                        "genuine": tk,
                        "values": t["num"],
                    }
                    for t, tk in changed
                ],
            )
            st.rerun()
        pending = [(t, tk) for t, tk in zip(shown, ticks) if not t["dec"]]
    else:
        st.html(
            '<div style="padding:16px;border:1px solid rgba(49,51,63,.12);border-radius:8px;color:rgba(49,51,63,.6);font-size:14px">'
            + (
                "Nothing left to review for these filters."
                if rv == "Not yet reviewed"
                else "No trees match these filters."
            )
            + "</div>"
        )
        pending = []

    if len(rows) > lim:
        if st.button(f"Show {PAGE} more", key="tr_more"):
            st.session_state[lim_key] = lim + PAGE
            st.rerun()

    # progress and saving the review of the rows shown
    n_rev = sum(1 for t in all_trees if t["dec"])
    n_gen = sum(1 for t in all_trees if t["dec"] and t["dec"]["genuine"])
    n_tick = sum(1 for _, tk in pending if tk)
    with prog_slot:
        pc_, bc_ = st.columns([3, 1.6], vertical_alignment="center")
        with pc_:
            ui.html(
                "trees_progress.html",
                prog=f"Reviewed {n_rev} of {len(all_trees)} trees · {n_gen} genuine problems · {len(all_trees) - n_rev} still to review",
                pend=f"{n_tick} ticked, not saved yet" if n_tick else "",
                pct=f"{(n_rev / len(all_trees) * 100) if all_trees else 0:.1f}%",
                note="Saved for everyone working on this case"
                + (f", as {review.reviewer()}." if review.reviewer() != "unknown" else "."),
            )
        with bc_:
            if pending:
                st.html("<span></span>")
                with st.container(key="tr_mark"):
                    if st.button(f"Mark the {len(pending)} trees shown as checked", type="primary", key="tr_mark_btn"):
                        review.save(
                            model["case"],
                            [
                                {
                                    "item_key": t["key"],
                                    "check_code": review.check_code(t["codes"]),
                                    "genuine": tk,
                                    "values": t["num"],
                                }
                                for t, tk in pending
                            ],
                        )
                        st.rerun()
