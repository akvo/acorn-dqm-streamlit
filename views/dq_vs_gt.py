"""DQ vs GT results: the five criteria per DQ-checked plot, with species-by-species detail."""

from dqm import logic, ui
from dqm.page import start

model = start(
    "DQ vs GT results",
    "Some plots are measured twice: first by the ground truth (GT) team, then by a data quality (DQ) team. "
    "This page compares the two, using only the subplots both teams measured in the same place.",
)
ui.html("dq.html", **logic.dq_vs_gt(model), has_dq=model.get("has_dq", True))
