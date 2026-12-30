"""The vegetation clarifications sheet (.xlsx) for the trees reviewed as a genuine problem.

Same layout as the clarifications sheet used with partners: a README sheet that explains the
columns, and a GT sheet with one row per flagged value. "Flagged because" says why the tool flagged
the value; "Correct Value", "Type of error" and "Explanation" are left blank for the partner.
"""

import io
from datetime import datetime

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.datavalidation import DataValidation

ATTRIBUTES = [
    "height_m",
    "coppiced_height",
    "nr_stems_bh",
    "nr_stems_10cm",
    "circumference_bh",
    "circumference_10cm",
    "tree_year_planted",
]
ERROR_TYPES = "Typo,Decimal error,Outlier,Wrong column,Wrong unit,Missing data,Other,please specify"
GT_HEAD = [
    "Key",
    "Species",
    "Attribute",
    "Current value",
    "Correct Value",
    "Type of error",
    "Flagged because",
    "Explanation",
    "Enumerator",
    "Plot Location",
    "Date",
]
GT_WIDTHS = [98.0, 23.5, 16.0, 13.4, 13.2, 12.9, 45.5, 40.0, 15.2, 33.4, 10.0]

README_ROWS = [
    (
        "Key",
        "A unique identifier code for each specific measurement",
        "Usually looks like:\u00a0uuid:xxx-xxx/sub_plot[x]/...",
        "uuid:9f5c16f6-edd8-496e-b9fe-96fec47b9f65/sub_plot[6]/new_vegetation[2]/vegetation_measurements[1]",
    ),
    ("Species", "The type of plant/tree that was measured", "Vegetation name", "coffee_arabica"),
    ("Attribute", "What was actually measured (the variable)", "Possible values: " + ", ".join(ATTRIBUTES), None),
    ("Current Value", "The number that was originally recorded in the field", None, None),
    (
        "Correct Value",
        "The corrected/verified measurement after checking",
        "How to use it: Leave blank if Current Value looks correct, or enter the right number if Current Value is wrong",
        "If Current Value says\u00a0150\u00a0(height in cm) but should be\u00a01.5\u00a0(height in m), put\u00a01.5\u00a0here",
    ),
    (
        "Type of Error",
        "Categorize the kind of mistake made, to understand common errors",
        "Common error types:\nTypo: simple typing mistake (e.g., 15 instead of 5)\n"
        "Decimal error: value recorded with wrong decimal placement (e.g., 1.5 instead of 15)\n"
        "Wrong unit: wrong unit used (e.g., cm vs m)\nWrong column: value recorded in the wrong column\n"
        "Outlier: value is too high or low for that species",
        None,
    ),
    (
        "Flagged because",
        "Why the tool flagged this value, filled in by the tool",
        "The age of the tree (if the year planted is known), then each reason the value stands out, with the "
        "usual value for the species or the group it is compared with",
        "Age: 21 years; Above 40 m; More than 4 × the median of its group (11.0 m);",
    ),
    (
        "Explanation",
        "Extra information about this specific measurement that can help in making clarification, in some cases to "
        "clarify why the current value makes sense and is not an error.",
        "Left blank for you to fill in, for example how you got to the correct value, or why the current value is "
        "right",
        "Checked with the enumerator: the tree was measured in cm, not m",
    ),
    (
        "Enumerator",
        "Name of person who collected this data in the field",
        "Name followed by ID number in parentheses",
        "Philip (455189)",
    ),
    (
        "Plot Location",
        "Location of the tree/plant",
        "Usually where the plot is located within a larger area for ease of explaining to the enumerator",
        None,
    ),
    ("Date", "Date when this measurement was submitted", "Year-Month-Day (YYYY-MM-DD)", datetime(2026, 2, 13)),
]

_TEAL = PatternFill("solid", fgColor="FF26A69A")
_GREEN = PatternFill("solid", fgColor="FF356854")
_DARK = "FF0F1115"


def _num(v):
    return None if v is None else v


def _rows_for_tree(t) -> list:
    """One row per flagged value of a tree: (key, attribute, current value, explanation)."""
    why, num = t["why"], t["num"]
    year = int(t["iso"][:4]) if t.get("iso") else None
    age = ""
    if num["yr"] is not None and year:
        est = " (estimated)" if "(est.)" in t["vals"]["yr"] else ""
        age = f"Age: {year - int(num['yr'])} years{est}; "
    mk = t["key"]

    def stem_key(i):
        return f"{mk}/circumference_bh_group[{i}]" if i else mk

    out = []
    if "h" in why:
        out.append((mk, "height_m", num["h"], why["h"]))
    if "cop" in why:
        out.append((mk, "coppiced_height", num["cop"], why["cop"]))
    if "sb" in why:
        out.append((mk, "nr_stems_bh", num["sb"], why["sb"]))
    if "s10" in why:
        out.append((mk, "nr_stems_10cm", num["s10"], why["s10"]))
    if "cm" in why or "cb" in why:
        parts = [f"Largest stem: {why['cm']}"] if "cm" in why else []
        if "cb" in why:
            parts.append(f"All stems combined ({t['vals']['cb']}): {why['cb']}")
        out.append((stem_key(t.get("cmi")), "circumference_bh", num["cm"], "; ".join(parts)))
    if "c10" in why:
        out.append((stem_key(t.get("c10i")), "circumference_10cm", num["c10max"], why["c10"]))
    if "yr" in why:
        out.append((mk, "tree_year_planted", num["yr"], why["yr"]))
    return [(k, a, v, age + e.replace(" · ", "; ") + ";") for k, a, v, e in out]


def build(case_name: str, trees: list) -> bytes:
    """trees: the flagged trees (dicts from logic.trees) that were reviewed as a genuine problem."""
    wb = Workbook()

    # ---------------------------------------------------------------- README
    rd = wb.active
    rd.title = "README"
    rd["A1"] = "Data Quality Check Clarification Worksheet - Variable/Columns Explanations"
    rd["A1"].font = Font(name="Roboto Condensed", size=24, bold=True, color=_DARK)
    rd.row_dimensions[1].height = 51.75
    for r, label, value in ((2, "Case name", case_name), (3, "Name of data quality manager", None)):
        rd.cell(r, 1, label).font = Font(name="Roboto Condensed", size=12, bold=True, color="FFFFFFFF")
        rd.cell(r, 1).fill = _TEAL
        rd.cell(r, 2, value).font = Font(name="Roboto Condensed", size=12, color=_DARK)
    for c, h in enumerate(["Column name", "What is it", "Format", "Example"], 1):
        cell = rd.cell(5, c, h)
        cell.font = Font(name="Roboto Condensed", size=12, bold=(c == 1), color="FFFFFFFF")
        cell.fill = _TEAL
    top = Border(top=Side(style="thin", color="FFD0D0D0"))
    for i, row in enumerate(README_ROWS):
        r = 6 + i
        for c, v in enumerate(row, 1):
            cell = rd.cell(r, c, v)
            cell.font = Font(name="Assistant", size=11, bold=(c == 1), color=_DARK)
            cell.alignment = Alignment(wrap_text=True, vertical="top")
            cell.border = top
            if isinstance(v, datetime):
                cell.number_format = "yyyy-mm-dd"
    for col, w in zip("ABCD", [29.9, 45.0, 50.1, 38.6]):
        rd.column_dimensions[col].width = w

    # ---------------------------------------------------------------- GT
    gt = wb.create_sheet("GT")
    for c, h in enumerate(GT_HEAD, 1):
        cell = gt.cell(1, c, h)
        cell.font = Font(name="Assistant", size=10, color="FFFFFFFF")
        cell.fill = _GREEN
    rows = []
    for t in trees:
        en = t["e"] + (f" ({t['eid']})" if t.get("eid") else "")
        date = datetime.strptime(t["iso"], "%Y-%m-%d") if t.get("iso") else t["date"]
        for key, attr, val, expl in _rows_for_tree(t):
            rows.append([key, t["species"], attr, _num(val), None, None, expl, None, en, t["pkey"], date])
    rows.sort(key=lambda r: (r[0], ATTRIBUTES.index(r[2])))
    for i, row in enumerate(rows, 2):
        for c, v in enumerate(row, 1):
            cell = gt.cell(i, c, v)
            cell.font = Font(name="Assistant", size=10, color="FF000000")
        gt.cell(i, len(GT_HEAD)).number_format = "d-mmm-yy"
    for i, w in enumerate(GT_WIDTHS):
        gt.column_dimensions[chr(65 + i)].width = w

    last = max(len(rows) + 1, 2) + 500  # room for rows added by hand
    dv_err = DataValidation(type="list", formula1=f'"{ERROR_TYPES}"', allow_blank=True)
    dv_attr = DataValidation(type="list", formula1='"' + ",".join(ATTRIBUTES) + '"', allow_blank=True)
    dv_num = DataValidation(type="decimal", operator="greaterThanOrEqual", formula1="0", allow_blank=True)
    dv_num.error, dv_num.errorTitle = "Enter a number.", "Number expected"
    for dv, rng in ((dv_err, f"F2:F{last}"), (dv_attr, f"C2:C{last}"), (dv_num, f"D2:E{last}")):
        gt.add_data_validation(dv)
        dv.add(rng)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
