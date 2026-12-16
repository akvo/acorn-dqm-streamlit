"""The tool's pages and how they are grouped in the sidebar."""

import streamlit as st

CASE = st.Page("views/case_result.py", title="Case result", url_path="case-result", default=True)
VALIDITY = st.Page("views/validity.py", title="Subplot & plot validity", url_path="validity")
VEGETATION = st.Page("views/vegetation.py", title="Vegetation checks", url_path="vegetation")
MAP = st.Page("views/map_view.py", title="Map view", url_path="map")
DQGT = st.Page("views/dq_vs_gt.py", title="DQ vs GT results", url_path="dq-vs-gt")
BATCHES = st.Page("views/batches.py", title="Batches & sampling", url_path="batches")
MANUAL = st.Page("views/how_judged.py", title="How the case is judged", url_path="how-the-case-is-judged")

PAGES = [CASE, VALIDITY, VEGETATION, MAP, DQGT, BATCHES, MANUAL]

NAV_SECTIONS = [
    (None, [(CASE, "overview")]),
    ("Validity · all plots", [(VALIDITY, "validity"), (VEGETATION, "vegqc"), (MAP, "map")]),
    ("Accuracy · DQ-checked plots", [(DQGT, "dqgt"), (BATCHES, "batches")]),
    ("Help", [(MANUAL, "manual")]),
]


def nav_badges(model: dict) -> dict:
    from dqm.logic import summary

    s = summary(model)
    return {
        "validity": str(s["n_plots"] - s["n_plots_valid"]),
        "dqgt": str(s["n_fail"]),
        "batches": str(s["failed_batches"] + len(s["on_hold"])),
    }
