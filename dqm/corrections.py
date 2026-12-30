"""Simulate corrections: put the correct values from filled-in clarifications sheets into a copy
of the GT data and run the DQ comparison again.

Nothing is saved. The simulation exists only in the session of the person who uploaded the sheets;
the case result and every other page keep using the data as collected.

Speed: corrections only change tree measurements, so the subplot outlines are computed once per
loaded case and reused; only the tree measurements and basal area are recomputed (about 2-5 s).
"""

from __future__ import annotations

import io
import time

import pandas as pd

from dqm import official_v23 as off

# attribute in the sheet -> (sheet index in the source, column)
ATTRIBUTES = {
    "height_m": (3, "tree_height_m"),
    "coppiced_height": (3, "coppiced_height"),
    "nr_stems_bh": (3, "nr_stems_bh"),
    "nr_stems_10cm": (3, "nr_stems_10cm"),
    "circumference_bh": (4, "circumference_bh"),
    "circumference_10cm": (4, "circumference_10cm"),
    "tree_year_planted": (None, None),  # does not change the DQ comparison
}


def _norm(c) -> str:
    return str(c).strip().lower().replace(" ", "_")


def read_sheet(name: str, data: bytes) -> tuple[list, list, int]:
    """Rows of one filled-in clarifications sheet: (corrections, problems, blank).

    Reads the GT sheet (or the first sheet if there is none) and needs the columns Key, Attribute
    and Correct Value. A row whose Correct Value is empty means the value is fine: it is counted,
    not used."""
    try:
        book = pd.read_excel(io.BytesIO(data), sheet_name=None)
    except Exception as e:
        return [], [{"file": name, "key": "", "why": f"could not be read as an Excel file ({e})"}], 0
    df = book.get("GT")
    if df is None:
        df = next(iter(book.values()), pd.DataFrame())
    cols = {_norm(c): c for c in df.columns}
    need = {"key": "Key", "attribute": "Attribute", "correct_value": "Correct Value"}
    missing = [label for k, label in need.items() if k not in cols]
    if missing:
        return [], [{"file": name, "key": "", "why": "no column " + ", ".join(missing)}], 0
    out, problems, blank = [], [], 0
    for _, r in df.iterrows():
        key, attr, val = r[cols["key"]], r[cols["attribute"]], r[cols["correct_value"]]
        if pd.isna(key) or not str(key).strip():
            continue
        key, attr = str(key).strip(), str(attr).strip()
        if pd.isna(val) or str(val).strip() == "":
            blank += 1
            continue
        num = pd.to_numeric(pd.Series([val]), errors="coerce").iloc[0]
        if pd.isna(num):
            problems.append({"file": name, "key": key, "why": f"correct value '{val}' is not a number"})
            continue
        if attr not in ATTRIBUTES:
            problems.append({"file": name, "key": key, "why": f"unknown attribute '{attr}'"})
            continue
        cur = r[cols["current_value"]] if "current_value" in cols else None
        species = r[cols["species"]] if "species" in cols else ""
        out.append(
            {
                "file": name,
                "key": key,
                "attribute": attr,
                "current": None if pd.isna(cur) else cur,
                "correct": float(num),
                "species": "" if pd.isna(species) else str(species),
            }
        )
    return out, problems, blank


def apply(gt_source: list, rows: list) -> tuple[list, list, list]:
    """A copy of the GT source with the corrections put in: (corrected source, used, problems).

    The plot and subplot sheets are shared with the original (never changed), so the geometry
    work done for the original can be reused."""
    src = list(gt_source)
    for i in (3, 4):
        src[i] = gt_source[i].copy()
    where = {i: pd.Series(src[i].index, index=src[i]["KEY"].astype(str)) for i in (3, 4) if "KEY" in src[i]}
    used, problems, seen = [], [], {}
    for r in rows:
        sheet, col = ATTRIBUTES[r["attribute"]]
        if sheet is None:
            problems.append({**r, "why": "year planted does not change the DQ comparison, so it is not simulated"})
            continue
        idx = where.get(sheet, pd.Series(dtype=object)).get(r["key"])
        if idx is None:
            problems.append({**r, "why": f"key not found in the GT data for {r['attribute']}"})
            continue
        if col not in src[sheet].columns or src[sheet][col].dtype != "float64":
            src[sheet][col] = pd.to_numeric(src[sheet].get(col), errors="coerce").astype("float64")
        k = (r["key"], r["attribute"])
        if k in seen:  # the same value corrected twice: the later sheet wins
            used[seen[k]] = None
        src[sheet].loc[idx, col] = r["correct"]
        seen[k] = len(used)
        used.append(r)
    return src, [u for u in used if u is not None], problems


def prepare(gt_source: list, dq_source: list) -> dict:
    """The geometry reports of the data as collected, computed once per loaded case."""
    off.clear_cache()
    rg = off.build_subplot_geometry_report(gt_source)
    rd = off.build_subplot_geometry_report(dq_source)
    off.clear_cache()
    return {"gt": rg, "dq": rd}


def simulate(model: dict, gt_source: list, dq_source: list, prepared: dict, rows: list) -> dict:
    """Run the DQ comparison on the corrected GT data. Returns the corrected model (only dqr and
    dqk change), the corrections used and the rows that could not be used."""
    from dqm.model import _dq_rows

    t0 = time.time()
    gt_c, used, problems = apply(gt_source, rows)
    off.clear_cache()
    off._REPORT_CACHE[id(gt_c)] = (gt_c, prepared["gt"])
    off._REPORT_CACHE[id(dq_source)] = (dq_source, prepared["dq"])
    try:
        res = off.compare_quality(gt_c, dq_source)
        PI = {p["key"]: i for i, p in enumerate(model["plots"])}
        dqk, dqr = _dq_rows(gt_c, dq_source, res["plot_summary"], res["species_level"], PI)
    finally:
        off.clear_cache()
    return {
        "model": dict(model, dqr=dqr, dqk=dqk),
        "used": used,
        "problems": problems,
        "seconds": round(time.time() - t0, 1),
    }
