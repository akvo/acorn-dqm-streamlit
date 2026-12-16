"""Subplot & plot validity: rule failures, plots per enumerator, and the subplot map."""

import csv
import io

import streamlit as st

from dqm import logic, maps, ui
from dqm.page import start
from dqm.store import filters, get_model
from utils.session_manager import load_data


def _csv():
    m = get_model()
    head, rows = logic.validity_csv(m)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(head)
    w.writerows(rows)
    return "﻿" + buf.getvalue()


m = get_model()
case = (m or {}).get("case", "case").replace(" ", "_")
f = filters(m) if m else None
suffix = "" if not f or f["enum"] == "All enumerators" else "_" + f["enum"].replace(" ", "_")
model = start(
    "Subplot & plot validity",
    "This page checks that every delivered plot was mapped properly: each subplot needs a clean, accurate outline of the right size, "
    "in the right place and not overlapping another subplot. A plot is valid when most of its subplots are valid. Only valid plots are paid; "
    "invalid plots must be measured again before they count. If too few plots are valid overall, the delivery as a whole does not pass.",
    download=("Download subplot validity errors (.csv)", _csv, f"{case}_subplot_validity_errors{suffix}.csv"),
)
ctx = logic.validity(model)
ui.html("validity.html", **ctx)

# ---- Where are the plots? (the tool's subplot map, with the page's filters)
ui.gap(16)
c1, c2 = st.columns([3, 1], vertical_alignment="bottom")
with c1:
    q = st.text_input(
        "Search a key to zoom to its plot", key="map_q", placeholder="Paste a plot, subplot or vegetation key"
    )
with c2:
    st.button("Search key", key="map_go")
cov_on = st.checkbox("Show plots with coverage only", key="map_cov")
sel = maps.find_plot(model, q) if q else None
if q and sel is None:
    st.html('<span style="font-size:13px;color:#B3261E">No plot matches this key.</span>')
f = filters(model)
keys = maps.plot_keys_in(model, f)
cov = maps.coverage_keys(model, f) if cov_on else None
gt = load_data("gt")
if gt is not None and "subplots" in gt:
    from streamlit_folium import st_folium

    fm = maps.subplot_map(
        gt["subplots"], model, keys, selected_key=model["plots"][sel]["key"] if sel is not None else None, coverage=cov
    )
    if fm is None:
        st.info("No subplot outlines to show for the current filters.")
    else:
        label = (
            f"Zoomed to {model['enums'][model['plots'][sel]['e']]} · {model['plots'][sel]['date']}"
            if sel is not None
            else f"All plots · {sum(1 for p in model['plots'] if p['lat'] is None)} plots without a usable outline not shown"
        )
        st.html(f'<div style="font-size:12px;color:rgba(49,51,63,.7);margin:8px 0">Map · {ui._esc(label)}</div>')
        st_folium(fm, height=520, use_container_width=True, returned_objects=[], key="valmap")
if cov_on:
    st.html(
        '<div style="padding:12px 16px;border-radius:8px;background:rgba(106,61,154,.1);color:#4A2470;font-size:14px;text-wrap:pretty;margin-top:12px">'
        f"{len(cov or [])} plots have at least one subplot with coverage only (vegetation recorded, 0 trees counted). "
        "Check subplot_comments or terrain_difficulties to confirm it is real, e.g. a crop field; if trees were missed, the subplot must be corrected.</div>"
    )
