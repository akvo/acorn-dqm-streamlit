"""Build the case model that every page of the tool reads.

compute_case() runs, once per data load:
- the official quality report logic (dqm.official_v23): subplot and plot validity, DQ vs GT
  comparison per DQ-checked plot, species-level tests;
- the vegetation QC checks of the per-enumerator QC report (missing subplots, reverted answers,
  high density, unclassified "other" species);
- the revised flagged-tree checks (height, stems, circumference) agreed for this tool.

The result is a plain dict (JSON-friendly lists and dicts) so it can be cached and shared
between sessions. Pages filter it by enumerator and date; nothing here depends on Streamlit.
"""

from __future__ import annotations

import re
import warnings
from datetime import datetime

import numpy as np
import pandas as pd
from pyproj import Geod
from shapely.geometry import Polygon

from dqm import official_v23 as off

warnings.filterwarnings("ignore")

RULES = [
    # key, label on the validity page, reason text
    ("rad", "Position: within 40 m of centroid", "Plot outside of radius"),
    ("ovl", "Overlap: ≤ 50% with another subplot", "Overlapping polygons"),
    ("area", "Area: 450–750 m²", "Plot too small / too big"),
    ("prot", "Protruding ratio: ≤ 1.55", "Plot is protruding"),
    ("vert", "Vertices: more than 4 after GPS filter", "Nr vertices ≤ 4"),
    ("gps", "GPS accuracy: vertices ≤ 10 m kept", "Empty geometry (inaccurate GPS)"),
    ("oth", 'Unnamed species: ≤ 10 "other" without a name', 'More than 10 unnamed "other" species'),
]
_REASON_CODE = {
    "Plot outside of radius": "rad",
    "Overlapping polygons": "ovl",
    "Plot too small": "area",
    "Plot too big": "area",
    "Plot is protruding": "prot",
    "Nr vertices <= 4": "vert",
    "Empty geometry": "gps",
    "Geometry missing": "gps",
    "Invalid geometry": "gps",
}

# flagged-tree checks, in display order (bit position = index)
TREE_CODES = [
    "H_SPP_HI",
    "H_SPP_LO",
    "H_MAX",
    "H_YR",
    "H_GRP_HI",
    "H_GRP_LO",
    "COP_HI",
    "COP_LO",
    "S_BH",
    "S_10",
    "S_NOMEAS",
    "CHG_BH",
    "CHG_10",
    "C_SPP_HI",
    "C_SPP_LO",
    "C_MISMATCH",
    "C_MAX",
    "C_GRP_HI",
    "C_GRP_LO",
    "C_YR_BH",
    "C_YR_10",
]
TOPIC_RANGES = {"T_H": (0, 8), "T_S": (8, 13), "T_C": (13, 21)}
GENERAL_CODES = ["MISS_SUB", "REVERTED", "HI_DENS", "UNCLASS"]
_FORM_LABEL = {
    "general_species": "rarely recorded woody species",
    "banana": "rarely recorded bananas",
    "palms": "palms",
    "living_fences": "living fences",
    "bamboo": "bamboo",
    "non_woody": "rarely recorded non-woody species",
}
_GROUP_COLS = [
    ("woody_species", "Woody"),
    ("banana_species", "Banana"),
    ("palm_species", "Palm"),
    ("bamboo_species", "Bamboo"),
    ("non_woody_species", "Non-woody"),
    ("living_fences_species", "Living fence"),
]
_GROUP_BY_TYPE = {
    "general_species": "Woody",
    "banana": "Banana",
    "palms": "Palm",
    "bamboo": "Bamboo",
    "living_fences": "Living fence",
}


# --------------------------------------------------------------------------------------- helpers
def pretty(s) -> str | None:
    if s is None or (isinstance(s, float) and np.isnan(s)) or str(s) == "nan":
        return None
    t = str(s).replace("_", " ").strip()
    return t[:1].upper() + t[1:]


def _num(v, d=None):
    if v is None:
        return None
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    v = float(v)
    return round(v, d) if d is not None else v


def _exact(v):
    """A recorded value as typed: whole numbers as int, otherwise up to 3 decimals."""
    v = _num(v, 3)
    return None if v is None else int(v) if float(v).is_integer() else v


def _int(v):
    v = _num(v)
    return None if v is None else int(round(v))


def subplot_number(key) -> int:
    m = re.search(r"sub_plot\[(\d+)\]$", str(key))
    return int(m.group(1)) if m else 0


def _col(df, name):
    return df[name] if name in df.columns else pd.Series(np.nan, index=df.index)


def _merged(source):
    P = source[0].rename(columns={"KEY": "PLOT_KEY"})
    S = source[1].rename(columns={"PARENT_KEY": "PLOT_KEY", "KEY": "SUBPLOT_KEY"})
    V = source[2].rename(columns={"PARENT_KEY": "SUBPLOT_KEY", "KEY": "VEGETATION_KEY"})
    M = source[3].rename(columns={"PARENT_KEY": "VEGETATION_KEY", "KEY": "MEASUREMENT_KEY"})
    P = P.loc[:, ~P.columns.duplicated()]
    S = S.loc[:, ~S.columns.duplicated()]
    V = V.loc[:, ~V.columns.duplicated()]
    M = M.loc[:, ~M.columns.duplicated()]
    for df, cols in (
        (S, ["subplot_comments"]),
        (
            V,
            [
                "vegetation_type_number",
                "vegetation_type_primary",
                "vegetation_type_youngtree",
                "vegetation_type_woody",
                "vegetation_species_type",
                "other_species",
            ]
            + [c for c, _ in _GROUP_COLS],
        ),
    ):
        for c in cols:
            if c not in df.columns:
                df[c] = np.nan
    S = S.drop(columns=[c for c in S.columns if c in P.columns and c != "PLOT_KEY"])
    mp = pd.merge(P[["PLOT_KEY"]], S, on="PLOT_KEY")
    V = V.drop(columns=[c for c in V.columns if c in mp.columns and c != "SUBPLOT_KEY"])
    mv = pd.merge(mp, V, on="SUBPLOT_KEY")
    mm = pd.merge(mv[["SUBPLOT_KEY", "VEGETATION_KEY"]], M[["VEGETATION_KEY", "MEASUREMENT_KEY"]], on="VEGETATION_KEY")
    mv["vegetation_type_number"] = pd.to_numeric(mv["vegetation_type_number"], errors="coerce")
    return mp, mv, mm


def _group_label(r) -> str:
    for c, label in _GROUP_COLS:
        if str(r.get(c)) == "other":
            return label
    for c, label in _GROUP_COLS:
        v = r.get(c)
        if v is not None and not (isinstance(v, float) and np.isnan(v)):
            return label
    return _GROUP_BY_TYPE.get(r.get("vegetation_species_type"), "Unknown")


# --------------------------------------------------------------------------------------- main
def compute_case(gt_source: list, dq_source: list | None = None, case_name: str = "", progress=None) -> dict:
    """Run every check on the GT (and, if given, DQ) data and return the case model."""

    def step(pct, text):
        if progress:
            progress(pct, text)

    off.clear_cache()
    step(5, "Checking subplot and plot validity…")
    meta = off.load_plot_metadata(gt_source)
    m = meta.sort_values(["collection_start", "SubmissionDate"]).reset_index(drop=True)
    m = m[m["collection_date"].notna()].reset_index(drop=True)
    enums = sorted(m["enumerator_name"].astype(str).unique(), key=lambda z: z.lower())
    d0 = m["collection_date"].min()
    val = off.build_geometry_check(gt_source)
    psum = val["plot_summary"].set_index("plot_id")
    sd = val["subplot_detail"]
    raw = gt_source[0].drop_duplicates("KEY").set_index("KEY")
    geo = off.build_plot_geometry(gt_source).set_index("plot_id")

    def codes(r):
        out = []
        for t in (str(r.geometry_reasons or "") + ";" + str(r.content_reasons or "")).split(";"):
            t = t.strip()
            if not t or t == "nan":
                continue
            c = _REASON_CODE.get(t, "oth" if "other" in t.lower() else None)
            if c and c not in out:
                out.append(c)
        return out

    invalid_subs = sd[~sd["subplot_valid"].astype(bool)]
    fails_by_plot: dict = {}
    for x in invalid_subs.itertuples():
        fails_by_plot.setdefault(x.plot_id, []).append([subplot_number(x.subplot_id), codes(x)])
    subplot_valid = {str(k): bool(v) for k, v in zip(sd["subplot_id"], sd["subplot_valid"])}
    subplot_reasons = {str(x.subplot_id): codes(x) for x in invalid_subs.itertuples()}

    plots, PI = [], {}
    for i, r in m.iterrows():
        k = r["plot_id"]
        PI[k] = i
        s = psum.loc[k] if k in psum.index else None
        rw = raw.loc[k] if k in raw.index else {}
        lat = lon = None
        if k in geo.index:
            c = geo.loc[k].geometry.centroid
            lat, lon = round(c.y, 5), round(c.x, 5)

        def g(col):
            v = rw.get(col) if hasattr(rw, "get") else None
            return None if v is None or (isinstance(v, float) and np.isnan(v)) else v

        plots.append(
            dict(
                k=str(k).replace("uuid:", "", 1),
                key=str(k),
                e=enums.index(str(r["enumerator_name"])),
                day=int((r["collection_date"] - d0).days),
                date=r["collection_date"].strftime("%d/%m/%Y"),
                iso=r["collection_date"].strftime("%Y-%m-%d"),
                meas=int(s["measured_subplots"]) if s is not None and pd.notna(s["measured_subplots"]) else 0,
                nv=int(s["n_subplots_valid"]) if s is not None else 0,
                valid=bool(s["plot_valid"]) if s is not None else False,
                fails=sorted(fails_by_plot.get(k, [])),
                lat=lat,
                lon=lon,
                dm=g("dbh_method"),
                du=g("dbh_unit"),
                hm=g("height_method"),
                eid=None if g("enumerator_id") is None else str(g("enumerator_id")).removesuffix(".0"),
            )
        )
    cs = val["case_summary"].iloc[0]

    # ------------------------------------------------------------------ general vegetation checks
    step(25, "Running the vegetation checks…")
    mp, mv, mm = _merged(gt_source)
    gen = {"MISS_SUB": [], "REVERTED": [], "HI_DENS": []}
    cnt = {c: [0] * len(enums) for c in GENERAL_CODES}

    def E(pk):
        return plots[PI[pk]]["e"]

    miss = mp[~mp["SUBPLOT_KEY"].isin(set(mv["SUBPLOT_KEY"]))].drop_duplicates("SUBPLOT_KEY")
    for r in miss.itertuples():
        if r.PLOT_KEY not in PI:
            continue
        c = r.subplot_comments
        detail = '"' + str(c).strip() + '"' if pd.notna(c) and str(c).strip() and str(c) != "nan" else "None"
        gen["MISS_SUB"].append([PI[r.PLOT_KEY], subplot_number(r.SUBPLOT_KEY), "No vegetation recorded", detail])
        cnt["MISS_SUB"][E(r.PLOT_KEY)] += 1
    dsub = (
        mv.groupby("SUBPLOT_KEY").agg(PLOT_KEY=("PLOT_KEY", "first"), n=("vegetation_type_number", "sum")).reset_index()
    )
    covsub = dsub[dsub["n"] == 0]
    cov = sorted({PI[k] for k in covsub["PLOT_KEY"] if k in PI})
    nomeas = set(mv["SUBPLOT_KEY"]) - set(mm["SUBPLOT_KEY"])
    for r in covsub[~covsub["SUBPLOT_KEY"].isin(nomeas)].itertuples():
        if r.PLOT_KEY not in PI:
            continue
        gen["REVERTED"].append(
            [
                PI[r.PLOT_KEY],
                subplot_number(r.SUBPLOT_KEY),
                "Coverage only, but vegetation measurements recorded",
                "Check which answer is correct",
            ]
        )
        cnt["REVERTED"][E(r.PLOT_KEY)] += 1

    cat_cols = ["woody_species", "banana_species", "palm_species", "bamboo_species", "non_woody_species"]

    def label(r):
        for c in cat_cols:
            v = r[c]
            if pd.notna(v):
                if v == "other":
                    return r["other_species"] if pd.notna(r["other_species"]) else "other (unspecified)"
                return v
        return "unspecified"

    if len(mv):
        mv["species_label"] = mv.apply(label, axis=1)
        dpl = mv.groupby("PLOT_KEY")["vegetation_type_number"].sum()
        for pk, tot in dpl[dpl > 1000].items():
            if pk not in PI:
                continue
            spc = (
                mv[mv["PLOT_KEY"] == pk]
                .groupby("species_label")["vegetation_type_number"]
                .sum()
                .sort_values(ascending=False)
            )
            gen["HI_DENS"].append(
                [
                    PI[pk],
                    0,
                    f"{int(tot)} trees in plot",
                    f"{pretty(spc.index[0])}: {int(spc.iloc[0])} trees ({round(spc.iloc[0] / tot * 100)}%)",
                ]
            )
            cnt["HI_DENS"][E(pk)] += 1

    pt = mv
    parts = [
        pt[(pt["vegetation_type_primary"] == "yes_primary_group") & (pt["woody_species"] == "other")].dropna(
            subset=["vegetation_type_number", "other_species"]
        ),
        pt[(pt["vegetation_type_youngtree"] == "yes_groupbelow1.3") & (pt["woody_species"] == "other")].dropna(
            subset=["vegetation_type_number", "other_species"]
        ),
        pt[(pt["vegetation_type_primary"] == "no") & (pt["woody_species"] == "other")].dropna(
            subset=["vegetation_type_number", "other_species"]
        ),
        pt[pt["vegetation_species_type"] == "palms"].dropna(subset=["vegetation_type_number", "other_species"]),
        pt[pt["vegetation_species_type"] == "bamboo"].dropna(subset=["vegetation_type_number", "other_species"]),
        pt[
            (pt["vegetation_type_woody"] == "nonwoody_coverage") | (pt["vegetation_type_youngtree"] == "no_coverage")
        ].dropna(subset=["other_species"]),
    ]
    uncl = []
    for df in parts:
        for _, r in df.iterrows():
            if r["PLOT_KEY"] not in PI:
                continue
            nn = r["vegetation_type_number"]
            uncl.append(
                [
                    PI[r["PLOT_KEY"]],
                    str(r["other_species"]).strip().lower(),
                    _group_label(r),
                    int(nn) if pd.notna(nn) else 0,
                ]
            )
            cnt["UNCLASS"][E(r["PLOT_KEY"])] += 1

    # ------------------------------------------------------------------ flagged trees
    step(40, "Checking heights, stems and circumferences…")
    trees = _flag_trees(gt_source, PI, plots, len(enums))

    # ------------------------------------------------------------------ DQ vs GT
    dqk, dqr, unm, batches_script = [], [], [], None
    if dq_source is not None and len(dq_source[0]):
        step(55, "Comparing DQ with GT…")
        res = off.compare_quality(gt_source, dq_source)
        ps, sl = res["plot_summary"], res["species_level"]
        step(80, "Matching subplots…")
        dqk, dqr = _dq_rows(gt_source, dq_source, ps, sl, PI)
        step(90, "Checking DQ plots that could not be matched…")
        unm = _unmatched(dq_source, ps, geo, plots, PI, enums)

    cnt.update(trees["cnt"])
    off.clear_cache()
    step(100, "Done")
    return dict(
        case=case_name,
        enums=enums,
        d0=d0.strftime("%Y-%m-%d"),
        plots=plots,
        cov=cov,
        dqk=dqk,
        dqr=dqr,
        unmatchedDQ=unm,
        gen=gen,
        uncl=uncl,
        cnt=cnt,
        tr=trees["rows"],
        trc=TREE_CODES,
        tsp=trees["spn"],
        subplot_valid=subplot_valid,
        subplot_reasons=subplot_reasons,
        case_summary=dict(
            n_plots=int(cs["n_plots"]),
            n_plots_valid=int(cs["n_plots_valid"]),
            n_subplots_measured=int(cs["n_subplots_measured"]),
            n_subplots_valid=int(cs["n_subplots_valid"]),
        ),
        computed_at=datetime.now().strftime("%d/%m/%Y %H:%M"),
        script_version=off.SCRIPT_VERSION,
    )


# --------------------------------------------------------------------------------------- trees
def _flag_trees(source, PI, plots, n_enums) -> dict:
    veg = source[2].rename(columns={"KEY": "VK"})
    mea = source[3].rename(columns={"KEY": "MK", "PARENT_KEY": "VK"})
    cir = source[4].rename(columns={"PARENT_KEY": "MK"})
    for df, cols in (
        (
            veg,
            [
                "woody_species",
                "banana_species",
                "palm_species",
                "bamboo_species",
                "non_woody_species",
                "living_fences_species",
                "other_species",
                "vegetation_species_type",
                "tree_year_planted",
                "age_estimation",
            ],
        ),
        (mea, ["tree_height_m", "coppiced_height", "nr_stems_bh", "nr_stems_10cm"]),
        (cir, ["circumference_bh", "circumference_10cm"]),
    ):
        for c in cols:
            if c not in df.columns:
                df[c] = np.nan
    empty = {"rows": [], "spn": [], "cnt": {c: [0] * n_enums for c in TREE_CODES + list(TOPIC_RANGES)}}
    if not len(mea):
        return empty

    def lab(r):
        for c in [
            "woody_species",
            "banana_species",
            "palm_species",
            "bamboo_species",
            "non_woody_species",
            "living_fences_species",
        ]:
            v = r.get(c)
            if pd.notna(v):
                return r.get("other_species") if v == "other" else v
        return "unspecified"

    veg = veg.copy()
    veg["sp"] = veg.apply(lab, axis=1).astype(str).str.strip()
    veg["spk"] = veg["sp"].str.lower().str.replace(r"[\s_]+", "_", regex=True)
    veg["form"] = np.where(
        veg["non_woody_species"].notna(), "non_woody", veg["vegetation_species_type"].fillna("general_species")
    )
    for c in ["circumference_bh", "circumference_10cm"]:
        cir[c] = pd.to_numeric(cir[c], errors="coerce")

    def ms(s):
        return np.sqrt((s.dropna() ** 2).sum()) if s.notna().any() else np.nan

    g = cir.groupby("MK")
    agg = pd.DataFrame(
        {
            "cb": g["circumference_bh"].apply(ms),
            "cmax": g["circumference_bh"].max(),
            "nb": g["circumference_bh"].count(),
            "c10": g["circumference_10cm"].apply(ms),
            "c10max": g["circumference_10cm"].max(),
            "n10": g["circumference_10cm"].count(),
        }
    )

    # which circumference_bh_group entry holds the largest stem (for the clarifications sheet's key)
    def largest_entry(col):
        if "KEY" not in cir.columns:
            return pd.Series(dtype=float)
        c = cir.dropna(subset=[col]).sort_values(col, ascending=False, kind="stable").drop_duplicates("MK")
        n = c["KEY"].astype(str).str.extract(r"circumference_bh_group\[(\d+)\]$")[0]
        return pd.to_numeric(n, errors="coerce").set_axis(c["MK"].values)

    agg["cmi"] = largest_entry("circumference_bh")
    agg["c10i"] = largest_entry("circumference_10cm")
    t = mea.merge(veg[["VK", "sp", "spk", "form", "tree_year_planted", "age_estimation"]], on="VK", how="left").merge(
        agg, left_on="MK", right_index=True, how="left"
    )

    def num(c):
        return pd.to_numeric(t[c], errors="coerce")

    t["h"], t["cop"], t["sb"], t["s10"] = (
        num("tree_height_m"),
        num("coppiced_height"),
        num("nr_stems_bh"),
        num("nr_stems_10cm"),
    )
    t["nb"] = t["nb"].fillna(0).astype(int)
    t["n10"] = t["n10"].fillna(0).astype(int)
    t["yr"] = pd.to_datetime(t["tree_year_planted"], errors="coerce").dt.year
    t["est"] = t["age_estimation"].astype(str).str.lower().isin(["true", "1", "1.0", "yes"])
    t["gsize"] = t.groupby("VK")["MK"].transform("count")
    t["gmh"] = t.groupby("VK")["h"].transform("median")
    t["gmc"] = t.groupby("VK")["cop"].transform("median")
    t["gmcb"] = t.groupby("VK")["cb"].transform("median")
    sn = t.groupby("spk")["MK"].transform("count")
    t["ref"] = np.where(sn >= 20, "sp:" + t["spk"].astype(str), "form:" + t["form"].astype(str))

    def robust(col):
        v = np.log(t[col].where(t[col] > 0))
        med = v.groupby(t["ref"]).transform("median")
        mad = ((v - med).abs().groupby(t["ref"]).transform("median") * 1.4826).clip(lower=0.2)
        return (v - med) / mad, np.exp(med)

    zh, t["smh"] = robust("h")
    zc, t["smc"] = robust("cmax")
    banana, palm, bamboo = t["form"].eq("banana"), t["form"].eq("palms"), t["form"].eq("bamboo")
    hasc = t["nb"].gt(0) | t["n10"].gt(0)
    F = {
        "H_SPP_HI": (zh > 4) & (t["h"] >= 3 * t["smh"]),
        "H_SPP_LO": (zh < -4) & (t["h"] <= t["smh"] / 4) & hasc,
        "H_MAX": t["h"] > 40,
        "H_YR": (t["h"] > 3) & (t["yr"] >= 2024) & ~t["est"] & ~banana & ~palm,
        "H_GRP_HI": t["h"] > 4 * t["gmh"],
        "H_GRP_LO": t["h"] < t["gmh"] / 4,
        "COP_HI": t["cop"] > 4 * t["gmc"],
        "COP_LO": t["cop"] < t["gmc"] / 4,
        "S_BH": (t["sb"] > 20) & ~bamboo,
        "S_10": (t["s10"] > 10) & ~bamboo,
        "S_NOMEAS": (t["sb"] >= 1) & (t["nb"] == 0) & (t["n10"] == 0),
        "CHG_BH": t["cb"].notna() & (t["sb"] != t["nb"]),
        "CHG_10": t["c10"].notna() & (t["s10"] != t["n10"]),
        "C_SPP_HI": (zc > 4) & (t["cmax"] >= 3 * t["smc"]),
        "C_SPP_LO": (zc < -4) & (t["cmax"] <= t["smc"] / 4),
        "C_MISMATCH": ((t["cmax"] > 100) & (t["h"] < 2)) | ((t["h"] > 15) & (t["cmax"] < 10)),
        "C_MAX": t["cmax"] > 500,
        "C_GRP_HI": (t["cb"] > 4 * t["gmcb"]) & (t["gsize"] >= 3),
        "C_GRP_LO": (t["cb"] < t["gmcb"] / 4) & (t["gsize"] >= 3),
        "C_YR_BH": (t["cmax"] > 100) & (t["yr"] >= 2024) & ~t["est"] & ~banana,
        "C_YR_10": (t["c10max"] > 60) & (t["yr"] >= 2021) & ~t["est"] & ~banana,
    }
    mask = pd.Series(0, index=t.index, dtype="int64")
    for i, c in enumerate(TREE_CODES):
        mask += F[c].fillna(False).astype(bool).astype("int64") * (1 << i)
    t["mask"] = mask
    fl = t[t["mask"] > 0]
    rx = re.compile(r"^(uuid:[^/]+)/sub_plot\[(\d+)\]/new_vegetation\[(\d+)\]/vegetation_measurements\[(\d+)\]$")
    spn, spi = [], {}

    def sid(s):
        s = s.replace("_", " ").strip()
        s = s[:1].upper() + s[1:]
        if s not in spi:
            spi[s] = len(spn)
            spn.append(s)
        return spi[s]

    rows = []
    cnt = {c: [0] * n_enums for c in TREE_CODES + list(TOPIC_RANGES)}
    for _, r in fl.iterrows():
        mt = rx.match(str(r["MK"]))
        if not mt:
            continue
        pi = PI.get(mt.group(1))
        if pi is None:
            continue
        ref = r["sp"] if str(r["ref"]).startswith("sp:") else _FORM_LABEL.get(r["form"], "other") + " (pooled)"
        rows.append(
            [
                pi,
                int(mt.group(2)),
                int(mt.group(3)),
                int(mt.group(4)),
                sid(str(r["sp"])),
                _exact(r["h"]),
                _exact(r["cop"]),
                _int(r["sb"]),
                int(r["nb"]),
                _int(r["s10"]),
                int(r["n10"]),
                _int(r["cb"]),
                _exact(r["cmax"]),
                _int(r["c10"]),
                _exact(r["c10max"]),
                _int(r["yr"]),
                1 if r["est"] else 0,
                int(r["mask"]),
                _num(r["gmh"], 1),
                _num(r["smh"], 1),
                _num(r["gmc"], 1),
                _int(r["gmcb"]),
                _int(r["smc"]),
                sid(str(ref)),
                _int(r["cmi"]),
                _int(r["c10i"]),
            ]
        )
        e = plots[pi]["e"]
        for i, c in enumerate(TREE_CODES):
            if int(r["mask"]) >> i & 1:
                cnt[c][e] += 1
        for tk, (lo, hi) in TOPIC_RANGES.items():
            if any(int(r["mask"]) >> i & 1 for i in range(lo, hi)):
                cnt[tk][e] += 1
    return {"rows": rows, "spn": spn, "cnt": cnt}


# --------------------------------------------------------------------------------------- DQ
def _dq_rows(gt, dq, ps, sl, PI):
    vg, vd = off._valid_subplot_geometries(gt), off._valid_subplot_geometries(dq)
    sm = off.match_geometries(
        vd,
        vg,
        "subplot_id",
        "subplot_id",
        min_overlap=off.SUBPLOT_MIN_OVERLAP_MATCH,
        max_centroid_dist_m=off.SUBPLOT_MAX_CENTROID_DIST_M,
    ).rename(columns={"id_DQ": "sDQ", "id_GT": "sGT"})
    Sg, Sd = gt[1][["KEY", "PARENT_KEY"]], dq[1][["KEY", "PARENT_KEY"]]
    validG = set(vg["subplot_id"])
    grG, grD = off.build_group_measurements(gt), off.build_group_measurements(dq)
    aG, aD = vg.set_index("subplot_id")["area_m2"], vd.set_index("subplot_id")["area_m2"]
    dqk, dqr = [], []

    def pctv(v):
        return None if pd.isna(v) else v / 100

    for r in ps.itertuples():
        if r.plot_id_GT not in PI:
            continue
        dqk.append(str(r.plot_id_DQ).replace("uuid:", "", 1))
        vt = set(Sg[Sg["PARENT_KEY"] == r.plot_id_GT]["KEY"]) & validG
        pr = sm[sm["sGT"].isin(vt)]
        unG = sorted(subplot_number(s) for s in vt - set(pr["sGT"]))
        unD = sorted(
            subplot_number(s)
            for s in (set(Sd[Sd["PARENT_KEY"] == r.plot_id_DQ]["KEY"]) & set(vd["subplot_id"])) - set(pr["sDQ"])
        )
        haG, haD = aG.reindex(list(pr["sGT"])).sum() / 1e4, aD.reindex(list(pr["sDQ"])).sum() / 1e4
        bsG = (
            grG[grG["SUBPLOT_KEY"].isin(set(pr["sGT"]))].groupby("species_key")["group_ba_m2"].sum(min_count=1) / haG
            if haG > 0
            else pd.Series(dtype=float)
        )
        bsD = (
            grD[grD["SUBPLOT_KEY"].isin(set(pr["sDQ"]))].groupby("species_key")["group_ba_m2"].sum(min_count=1) / haD
            if haD > 0
            else pd.Series(dtype=float)
        )
        sp = []
        for q in sl[sl["plot_id_GT"] == r.plot_id_GT].to_dict("records"):
            a = "4a" if q["criterion"] == "basal_area" else "4b"
            if a == "4a":
                bg, bd = _num(q["basal_area_GT_m2_ha"]), _num(q["basal_area_DQ_m2_ha"])
            else:
                bg = (
                    _num(bsG.get(q["species"], np.nan), 3) if q["n_trees_GT"] > 0 and bsG.get(q["species"], 0) else None
                )
                bd = (
                    _num(bsD.get(q["species"], np.nan), 3) if q["n_trees_DQ"] > 0 and bsD.get(q["species"], 0) else None
                )
            sp.append(
                dict(
                    name=pretty(q["species"]),
                    gt=int(q["n_trees_GT"]),
                    dq=int(q["n_trees_DQ"]),
                    baG=bg,
                    baD=bd,
                    test=a,
                    pass_=bool(q["pass"]),
                    dev=None if pd.isna(q["pct_dev"]) else q["pct_dev"] / 100,
                )
            )

        def spl(s):
            return [pretty(t) for t in str(s).split(" / ")] if isinstance(s, str) else []

        dqr.append(
            dict(
                gi=PI[r.plot_id_GT],
                dk=len(dqk) - 1,
                dqE=r.enumerator_DQ,
                days=None if pd.isna(r.days_GT_to_DQ) else int(r.days_GT_to_DQ),
                timingOk=bool(r.timing_pass),
                validGT=int(r.n_subplots_valid_GT),
                matched=int(r.n_subplots_matched),
                tG=int(r.tree_count_GT),
                tD=int(r.tree_count_DQ),
                treeDev=pctv(r.tree_count_pct_dev),
                found=pctv(r.species_pct_found),
                dG=spl(r.dominant_species_GT),
                dD=spl(r.dominant_species_DQ),
                domOk=bool(r.dominant_species_match),
                baG=_num(r.basal_area_GT_m2_ha),
                baD=_num(r.basal_area_DQ_m2_ha),
                baDev=pctv(r.basal_area_pct_dev),
                sp=sp,
                spPass=pctv(r.pct_species_passed),
                fail4a=int(r.n_species_4a_failed),
                c=dict(
                    match=bool(r.subplot_match_pass),
                    tree=bool(r.tree_count_pass),
                    sp=bool(r.species_composition_pass),
                    ba=bool(r.basal_area_pass),
                    spl=bool(r.species_level_pass),
                ),
                pass_=r.result == "pass",
                hG=_num(r.mean_height_GT_m),
                hD=_num(r.mean_height_DQ_m),
                unG=unG,
                unD=unD,
                issues=r.data_issues or "",
                why=r.fail_reason or "",
            )
        )
    return dqk, dqr


def _unmatched(dq, ps, geo, plots, PI, enums):
    gd = off.build_plot_geometry(dq).set_index("plot_id")
    md = off.load_plot_metadata(dq).set_index("plot_id")
    G = Geod(ellps="WGS84")
    rawd = dq[0].drop_duplicates("KEY").set_index("KEY")
    matched = set(ps["plot_id_DQ"])
    out = []
    for k in rawd.index:
        if k in matched:
            continue
        me = md.loc[k] if k in md.index else None
        e = str(me["enumerator_name"]) if me is not None else ""
        dt = me["collection_date"].strftime("%d/%m/%Y") if me is not None and pd.notna(me["collection_date"]) else ""
        kk = str(k).replace("uuid:", "", 1)
        if k not in gd.index:
            rw = rawd.loc[k]
            vs = [v for v in str(rw.get("gt_plot")).split(";") if v.strip()] if pd.notna(rw.get("gt_plot")) else []
            acc = []
            for v in vs:
                try:
                    acc.append(float(v.split()[3]))
                except (IndexError, ValueError):
                    pass
            z = sum(1 for a in acc if a == 0)
            hi = sum(1 for a in acc if a > off.GPS_ACCURACY_M)
            bits = []
            if z:
                bits.append(f"{z} of its {len(acc)} GPS points have accuracy 0 (placed by hand)")
            if hi:
                bits.append(f"{hi} of its {len(acc)} GPS points are less accurate than {off.GPS_ACCURACY_M} m")
            why = (
                "The DQ plot outline was rejected: "
                + (" and ".join(bits) if bits else "its GPS trace is empty or too short")
                + ", and the script drops an outline when more than 1 in 5 points are removed."
            )
            try:
                pts = [(float(v.split()[1]), float(v.split()[0])) for v in vs]
                gp = Polygon(pts).buffer(0) if len(pts) >= 3 else None
                if gp is not None and not gp.is_empty:
                    best = None
                    for pk, row in geo.iterrows():
                        if gp.intersects(row.geometry):
                            ov = gp.intersection(row.geometry).area / min(gp.area, row.geometry.area)
                            if best is None or ov > best[1]:
                                best = (pk, ov)
                    if best and best[1] > 0.5 and best[0] in PI:
                        q = plots[PI[best[0]]]
                        why += f" The trace itself lies on the GT plot of {enums[q['e']]} ({q['date']}, {best[1] * 100:.0f}% overlap)."
            except Exception:
                pass
            out.append(dict(k=kk, e=e, date=dt, reason="DQ outline rejected: inaccurate GPS", why=why))
            continue
        gpoly = gd.loc[k].geometry
        c = gpoly.centroid
        best = None
        for pk, row in geo.iterrows():
            cc = row.geometry.centroid
            dist = G.inv(c.x, c.y, cc.x, cc.y)[2]
            if best is None or dist < best[1]:
                best = (pk, dist, row.geometry)
        if best is None:
            out.append(
                dict(
                    k=kk, e=e, date=dt, reason="No overlapping GT plot", why="There are no GT plots to compare it with."
                )
            )
            continue
        inter = gpoly.intersection(best[2]).area if gpoly.intersects(best[2]) else 0
        ov = inter / min(gpoly.area, best[2].area) if inter else 0
        if ov > 0:
            q = plots[PI[best[0]]] if best[0] in PI else None
            who = f" of {enums[q['e']]} ({q['date']})" if q else ""
            out.append(
                dict(
                    k=kk,
                    e=e,
                    date=dt,
                    reason="Overlap with GT plot too small",
                    why=f"The DQ plot overlaps the nearest GT plot{who} by {ov * 100:.0f}%, below the 80% needed to pair them.",
                )
            )
        else:
            dd = best[1]
            ds = f"{dd / 1000:.1f} km" if dd >= 1000 else f"{dd:.0f} m"
            out.append(
                dict(
                    k=kk,
                    e=e,
                    date=dt,
                    reason="No overlapping GT plot",
                    why=f"No GT plot at this location: the nearest GT plot is {ds} away, so there is nothing to compare it with.",
                )
            )
    return out
