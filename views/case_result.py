"""Case result: validity, accuracy, payment, and what to fix first."""

import streamlit as st

from dqm import logic, ui
from dqm.page import start
from dqm.pages import BATCHES, DQGT, VALIDITY, VEGETATION
from dqm.store import get_model

m = get_model()
ctx = logic.overview(m) if m else None
model = start(
    "Case result",
    "The overall picture for this delivery: are enough plots valid, how well do the DQ checks match the ground truth, "
    "and what that means for payment. Start here, then use “What to fix first” to jump to the problems.",
    copy_tip=False,
    chip=ctx["caseChip"] if ctx else None,
)
ui.html("case_result.html", **ctx)

targets = {"validity": VALIDITY, "dqgt": DQGT, "batches": BATCHES, "vegqc": VEGETATION}
with st.container(key="todo"):
    cols = st.columns(4)
    for i, (title, value, desc, target) in enumerate(ctx["todo"]):
        with cols[i % 4]:
            st.page_link(targets[target], label=f"{title} **{value}** *{desc}*")
