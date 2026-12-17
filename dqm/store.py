"""Where the computed case model lives, and the sidebar filters every page applies.

The model is kept in the session and in the tool's shared per-partner store (the same store
utils.session_manager uses for the GT/DQ data), so a colleague opening the case gets it
without recomputing.
"""

from __future__ import annotations

import re
from datetime import date, datetime

import streamlit as st

import config
from utils.session_manager import _get_data_store

ALL = "All enumerators"


def case_name_from_form(form_id: str) -> str:
    """'ground_truth_collection_Solidaridad_Kenya_2026_February' -> 'Solidaridad Kenya 2026 February'."""
    name = re.sub(r"(?i)^(verification_)?ground_truth_collection_", "", form_id or "")
    return name.replace("_", " ").strip() or (form_id or "")


def get_model() -> dict | None:
    m = st.session_state.get("dqm_model")
    if m is not None:
        return m
    entry = _get_data_store()["data"].get(config.PARTNER) or {}
    m = entry.get("dqm_model")
    if m is not None:
        st.session_state["dqm_model"] = m
    return m


def set_model(model: dict | None) -> None:
    st.session_state["dqm_model"] = model
    store = _get_data_store()["data"]
    store.setdefault(config.PARTNER, {"gt": None, "dq": None, "fetched_at": None})
    store[config.PARTNER]["dqm_model"] = model


def compute_and_store(gt_data: dict, dq_data: dict | None, progress=None) -> dict:
    """Run every check on the loaded data and keep the result."""
    from dqm.model import compute_case
    from dqm.sheets import to_source

    gt_src = to_source(gt_data["sheets"])
    dq_src = to_source(dq_data["sheets"]) if dq_data and dq_data.get("sheets") else None
    model = compute_case(gt_src, dq_src, case_name_from_form(config.GT_FORM_ID), progress=progress)
    model["gt_form"], model["dq_form"] = config.GT_FORM_ID, config.DQ_FORM_ID
    model["has_dq"] = dq_src is not None
    set_model(model)
    return model


# ------------------------------------------------------------------------------- filters
def _iso(d) -> str:
    return d.strftime("%Y-%m-%d") if isinstance(d, (date, datetime)) else str(d)


def filters(model: dict) -> dict:
    """The enumerator and date filters set in the sidebar."""
    enum = st.session_state.get("f_enum", ALL)
    if enum not in model["enums"]:
        enum = ALL
    rng = st.session_state.get("f_dates")
    lo = hi = None
    if isinstance(rng, (list, tuple)) and len(rng) == 2:
        lo, hi = _iso(rng[0]), _iso(rng[1])
    return {"enum": enum, "lo": lo, "hi": hi}


def plot_in(model: dict, p: dict, f: dict | None = None) -> bool:
    """Does GT plot `p` pass the sidebar filters?"""
    f = f or filters(model)
    if f["enum"] != ALL and model["enums"][p["e"]] != f["enum"]:
        return False
    if f["lo"] and p["iso"] < f["lo"]:
        return False
    if f["hi"] and p["iso"] > f["hi"]:
        return False
    return True


def enum_in(model: dict, name: str, f: dict | None = None) -> bool:
    f = f or filters(model)
    return f["enum"] == ALL or name == f["enum"]
