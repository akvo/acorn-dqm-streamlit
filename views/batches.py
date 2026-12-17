"""Batches & sampling: the 1-in-5 DQ sampling rule and the status of every batch."""

from dqm import logic, ui
from dqm.page import start

model = start(
    "Batches & sampling",
    "Each enumerator's work is judged in batches: the DQ check on one plot decides the result for that plot and the plots collected before it. "
    "This page shows whether each enumerator was checked often enough, and how each batch turned out.",
)
ui.html("batches.html", **logic.batches(model))
