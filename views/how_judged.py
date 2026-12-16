"""How the case is judged: what each page checks and which survey fields it uses."""

from dqm import ui
from dqm.page import start

model = start(
    "How the case is judged", "A summary of what each page checks and where its numbers come from.", copy_tip=False
)
ui.html("manual.html", gt_form=model.get("gt_form", ""), dq_form=model.get("dq_form", ""))
