"""Turn the tool's loaded survey data into the sheet list the DQ checks run on.

Both loaders (SurveyCTO API via read_json_to_sheets, Excel upload via read_excel_all_sheets)
return a dict of renamed sheets (PLOT_KEY, SUBPLOT_KEY, ...). The checks use the survey
export's own KEY / PARENT_KEY columns, so this module restores them.
"""

from __future__ import annotations

import pandas as pd

# (sheet name in the tool, own key column, parent key column)
_SHEETS = [
    ("plots", "PLOT_KEY", None),
    ("subplots", "SUBPLOT_KEY", "PLOT_KEY"),
    ("vegetation", "VEGETATION_KEY", "SUBPLOT_KEY"),
    ("measurements", "MEASUREMENT_KEY", "VEGETATION_KEY"),
    ("circumference", "CIRCUMFERENCE_KEY", "MEASUREMENT_KEY"),
]


# The SurveyCTO API returns every value as text; the Excel export has numbers and dates.
_NUMERIC = [
    ["duration", "measured_subplots", "gt_plot_nr", "sub_plot_count"],
    [],
    ["vegetation_type_number", "coverage_vegetation", "coverage_height"],
    ["tree_height_m", "nr_stems_bh", "nr_stems_10cm", "coppiced_height", "prune_height"],
    ["circumference_bh", "circumference_10cm"],
]
_DATES = [["starttime", "endtime", "SubmissionDate"], [], ["tree_year_planted"], [], []]

_TOOL_KEYS = ["PLOT_KEY", "SUBPLOT_KEY", "VEGETATION_KEY", "MEASUREMENT_KEY", "CIRCUMFERENCE_KEY"]


def to_source(sheets: dict) -> list:
    """Tool sheets dict -> [plots, sub_plot, new_vegetation, vegetation_measurements,
    circumference_bh_group] with KEY / PARENT_KEY columns, as in the survey export."""
    out = []
    for name, own, parent in _SHEETS:
        df = sheets.get(name) if sheets else None
        df = pd.DataFrame() if df is None else df.copy()
        if own in df.columns:
            df["KEY"] = df[own]
        if parent and parent in df.columns:
            df["PARENT_KEY"] = df[parent]
        # the tool's renamed key columns would clash with the checks' own renames
        df = df.drop(columns=[c for c in _TOOL_KEYS if c in df.columns])
        df = df.loc[:, ~df.columns.duplicated()]
        i = len(out)
        for c in _NUMERIC[i]:
            if c in df.columns and not pd.api.types.is_numeric_dtype(df[c]):
                df[c] = pd.to_numeric(df[c], errors="coerce")
        for c in _DATES[i]:
            if c in df.columns and not pd.api.types.is_datetime64_any_dtype(df[c]):
                df[c] = pd.to_datetime(df[c], format="mixed", errors="coerce")
        out.append(df)
    return out


def from_excel(path) -> list:
    """Read a survey Excel export straight into a source list (used for tests and dev mode)."""
    return [pd.read_excel(path, sheet_name=i) for i in range(5)]
