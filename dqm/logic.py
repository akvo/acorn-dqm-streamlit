"""What each page shows: the case model, filtered by the sidebar, turned into template values.

Everything here is plain Python on the model dict, so it can be tested without Streamlit
(the filters are passed in or read from the session by dqm.store).
"""

from __future__ import annotations

import math
from collections import OrderedDict

from dqm.model import RULES, TREE_CODES
from dqm.store import ALL, filters as _filters, plot_in
from dqm.ui import FAIL, HOLD, NEU, PASS, chip, f1, pc

LEVELS = [
    (0.95, "Exceeds requirements", "100%", "Quality bonus if all bonus conditions are met"),
    (0.90, "Meets requirements", "100%", "None"),
    (0.80, "Partly meets", "75%", "Failed batches are corrected"),
    (0.70, "Partly meets, below standard", "50%", "Failed batches corrected; improvement plan within 10 days"),
    (0, "Does not meet", "0%", "Failed batches corrected; new work may be suspended"),
]
RULE_LABEL = {k: lab for k, lab, _ in RULES}
RULE_REASON = {k: why for k, _, why in RULES}


def pkey(model, i) -> str:
    return "uuid:" + model["plots"][i]["k"]


def skey(model, i, n) -> str:
    return pkey(model, i) + f"/sub_plot[{n}]"


def dq_pkey(model, dk) -> str:
    return "uuid:" + model["dqk"][dk]


def _f(model, f):
    return f if f is not None else _filters(model)


# ------------------------------------------------------------------------------ summary
def summary(model: dict, f: dict | None = None) -> dict:
    """Shared numbers: validity, DQ pass rate, batches and sampling (port of the design's logic)."""
    f = _f(model, f)
    enums = model["enums"]
    plots = model["plots"]
    PL = [dict(p, id=i, en=enums[p["e"]]) for i, p in enumerate(plots) if plot_in(model, p, f)]
    n_pl, n_plv = len(PL), sum(1 for p in PL if p["valid"])
    meas = sum(p["meas"] for p in PL)
    subv = sum(min(p["nv"], p["meas"]) for p in PL)
    plots_pct = n_plv / max(1, n_pl)
    subs_pct = subv / max(1, meas)
    DQ = []
    for r in model["dqr"]:
        p = plots[r["gi"]]
        if plot_in(model, p, f):
            DQ.append(dict(r, en=enums[p["e"]], date=p["date"], day=p["day"]))
    # as in the official script (v2.3): a timing problem is flagged (batch "DQ on hold")
    # but the plot still counts in the DQ pass rate
    counted = DQ
    n_pass = sum(1 for r in counted if r["pass_"])
    n_fail = sum(1 for r in counted if not r["pass_"])
    on_hold = [r for r in DQ if not r["timingOk"]]
    rate = n_pass / (n_pass + n_fail) if (n_pass + n_fail) else None
    lv = -1 if rate is None else next(i for i, lvl in enumerate(LEVELS) if rate >= lvl[0] - 1e-12)

    # batches and sampling: each enumerator's plots in collection order (enumerator filter only)
    dq_by_plot = {r["gi"]: r for r in model["dqr"]}
    batch_rows, samp_rows = [], []
    for e in enums:
        if f["enum"] != ALL and e != f["enum"]:
            continue
        ps = sorted(
            [dict(p, id=i) for i, p in enumerate(plots) if enums[p["e"]] == e], key=lambda p: (p["day"], p["id"])
        )
        cur, bn = [], 0
        for p in ps:
            cur.append(p)
            r = dq_by_plot.get(p["id"])
            if r:
                bn += 1
                st = "DQ on hold" if not r["timingOk"] else ("Pass" if r["pass_"] else "Fail")
                batch_rows.append({"e": e, "bn": bn, "plots": cur, "closer": p, "status": st})
                cur = []
        if cur:
            batch_rows.append({"e": e, "bn": bn + 1, "plots": cur, "closer": None, "status": "Pending"})
        req = math.ceil(len(ps) / 5)
        mine = [x for x in model["dqr"] if enums[plots[x["gi"]]["e"]] == e]
        valid = sum(1 for x in mine if x["timingOk"])
        samp_rows.append(
            {
                "e": e,
                "n": len(ps),
                "req": req,
                "all": len(mine),
                "valid": valid,
                "missing": max(0, req - valid),
                "ok": valid >= req,
            }
        )
    failed_batches = sum(1 for b in batch_rows if b["status"] == "Fail")
    return dict(
        PL=PL,
        n_plots=n_pl,
        n_plots_valid=n_plv,
        meas=meas,
        subv=subv,
        plots_pct=plots_pct,
        subs_pct=subs_pct,
        case_valid=plots_pct >= 0.8 and subs_pct >= 0.8,
        DQ=DQ,
        n_pass=n_pass,
        n_fail=n_fail,
        on_hold=on_hold,
        rate=rate,
        lv=lv,
        batch_rows=batch_rows,
        samp_rows=samp_rows,
        failed_batches=failed_batches,
        samp_ok=sum(1 for r in samp_rows if r["ok"]),
        filters=f,
    )


def _case_cards(s):
    return [
        {
            "label": "Plots valid",
            "value": pc(s["plots_pct"]),
            "sub": f"{s['n_plots_valid']} of {s['n_plots']} plots · need ≥ 80%",
            **chip("Meets" if s["plots_pct"] >= 0.8 else "Below", PASS if s["plots_pct"] >= 0.8 else FAIL),
            "w": pc(s["plots_pct"], 0),
        },
        {
            "label": "Measured subplots valid",
            "value": pc(s["subs_pct"]),
            "sub": f"{s['subv']} of {s['meas']} measured · need ≥ 80%",
            **chip("Meets" if s["subs_pct"] >= 0.8 else "Below", PASS if s["subs_pct"] >= 0.8 else FAIL),
            "w": pc(s["subs_pct"], 0),
        },
    ]


# ------------------------------------------------------------------------------ case result
def overview(model, f=None) -> dict:
    s = summary(model, f)
    rate, lv = s["rate"], s["lv"]
    acc = [
        {
            "label": "DQ pass rate",
            "value": "n/a" if rate is None else pc(rate, 0),
            "sub": f"{s['n_pass']} pass ÷ {s['n_pass'] + s['n_fail']} pass or fail",
        },
        {
            "label": "Payment factor on retention",
            "value": "n/a" if lv < 0 else LEVELS[lv][2],
            "sub": "Applied to the 20% retention",
        },
        {
            "label": "Failed batches",
            "value": str(s["failed_batches"]),
            "sub": "Each must be corrected" if s["failed_batches"] else "Needed for the quality bonus",
        },
        {
            "label": "DQ on hold (timing)",
            "value": str(len(s["on_hold"])),
            "sub": "Still counted in the pass rate; batch on hold until explained",
        },
        {
            "label": "Enumerators meeting DQ sampling",
            "value": f"{s['samp_ok']} / {len(s['samp_rows'])}",
            "sub": "At least 1 DQ check in every 5 plots",
        },
    ]
    levels = []
    for i, lvl_ in enumerate(LEVELS):
        rng = "≥ 95%" if i == 0 else "< 70%" if i == 4 else f"{pc(lvl_[0], 0)} to < {pc(LEVELS[i - 1][0], 0)}"
        levels.append(
            {
                "range": rng,
                "level": lvl_[1],
                "factor": lvl_[2],
                "cons": lvl_[3],
                "bg": "rgba(255,193,7,.18)" if i == lv else "transparent",
                "fw": 700 if i == lv else 400,
                "mark": "◀ this case" if i == lv else "",
            }
        )
    vc = veg_counts(model, s["filters"])
    veg_total = sum(sum(vc.get(code, [])) for code in ["MISS_SUB", "REVERTED", "HI_DENS", "UNCLASS"] + TREE_CODES)
    todo = [
        (
            "Invalid plots",
            s["n_plots"] - s["n_plots_valid"],
            "Not paid until re-collected (within 30 days) and valid.",
            "validity",
        ),
        ("Failed DQ plots", s["n_fail"], "Each fail closes a failed batch that must be remediated.", "dqgt"),
        (
            "DQ on hold (timing)",
            len(s["on_hold"]),
            "Explain the timing; their batches stay on hold until then.",
            "batches",
        ),
        (
            "DQ checks missing",
            sum(r["missing"] for r in s["samp_rows"]),
            "Enumerators below 1 DQ check per 5 plots.",
            "batches",
        ),
        (
            "Vegetation QC findings",
            veg_total,
            "Not part of payment, but fix them before delivery: they can make plots fail.",
            "vegqc",
        ),
    ]
    return dict(
        caseCards=_case_cards(s),
        caseChip=chip("Case valid" if s["case_valid"] else "Case not valid", PASS if s["case_valid"] else FAIL),
        accCards=acc,
        levelRows=levels,
        todo=todo,
        s=s,
    )


# ------------------------------------------------------------------------------ validity
def validity(model, f=None) -> dict:
    s = summary(model, f)
    PL = s["PL"]
    count = OrderedDict((k, 0) for k, _, _ in RULES)
    for p in PL:
        for _, fails in p["fails"]:
            for k in fails:
                count[k] = count.get(k, 0) + 1
    mx = max([1] + list(count.values()))
    bars = sorted(
        [{"label": RULE_LABEL[k], "n": n, "w": f"{n / mx * 100:.1f}%"} for k, n in count.items() if n > 0],
        key=lambda b: -b["n"],
    )
    enums = []
    for e in model["enums"]:
        ps = [p for p in PL if p["en"] == e]
        if not ps:
            continue
        m = sum(p["meas"] for p in ps)
        v = sum(min(p["nv"], p["meas"]) for p in ps)
        nv = sum(1 for p in ps if p["valid"])
        pr = nv / len(ps)
        rows = []
        for j, p in enumerate(ps):
            pv = p["nv"] / p["meas"] if p["meas"] else 0
            rows.append(
                {
                    "num": j + 1,
                    "date": p["date"],
                    "measured": p["meas"],
                    "nValid": p["nv"],
                    "pct": pc(pv, 0),
                    "pctFg": PASS["fg"] if pv >= 0.8 else FAIL["fg"],
                    "six": "Yes" if p["nv"] >= 6 else "No",
                    "sixFg": PASS["fg"] if p["nv"] >= 6 else FAIL["fg"],
                    **chip("Valid" if p["valid"] else "Invalid", PASS if p["valid"] else FAIL),
                    "bad": len(p["fails"]),
                    "hasBad": bool(p["fails"]),
                    "kFull": pkey(model, p["id"]),
                    "subs": [
                        {
                            "n": n,
                            "reasons": ", ".join(RULE_REASON.get(k, k) for k in fails) or "Invalid",
                            "kFull": skey(model, p["id"], n),
                        }
                        for n, fails in p["fails"]
                    ],
                }
            )
        enums.append(
            {
                "e": e,
                "_pr": pr,
                "_r": v / m if m else 0,
                "n": len(ps),
                "nv": nv,
                "m": m,
                "v": v,
                "rate": pc(pr),
                "fg": PASS["fg"] if pr >= 0.8 else FAIL["fg"],
                "plots": rows,
            }
        )
    enums.sort(key=lambda x: (x["_pr"], x["_r"]))
    cov = [i for i in model["cov"] if plot_in(model, model["plots"][i], s["filters"])]
    return dict(valCards=_case_cards(s), ruleBars=bars, valEnums=enums, s=s, covPlots=cov)


def validity_csv(model, f=None):
    s = summary(model, f)
    head = [
        "Enumerator",
        "Date collected",
        "Plot key",
        "Subplot",
        "Subplot key",
        "Why the subplot is invalid",
        "Plot valid",
        "Valid subplots of measured",
    ]
    rows = []
    for p in sorted(s["PL"], key=lambda p: (p["day"], p["en"])):
        for n, fails in p["fails"]:
            rows.append(
                [
                    p["en"],
                    p["date"],
                    pkey(model, p["id"]),
                    n,
                    skey(model, p["id"], n),
                    "; ".join(RULE_REASON.get(k, k) for k in fails),
                    "yes" if p["valid"] else "no",
                    f"{min(p['nv'], p['meas'])} of {p['meas']}",
                ]
            )
    return head, rows


# ------------------------------------------------------------------------------ vegetation
QC_GENERAL = [
    (
        "Subplots and plots",
        [
            (
                "MISS_SUB",
                "Missing subplots (no vegetation recorded)",
                "sub",
                (
                    "A subplot is flagged when:",
                    [
                        "no trees or other vegetation were recorded in it",
                        'check the comment: it should explain why (for example "bareland"). If there is no comment, it is highlighted in yellow',
                    ],
                ),
            ),
            (
                "REVERTED",
                "Reverted vegetation answers",
                "sub",
                (
                    "A subplot is flagged when:",
                    [
                        "it was marked as coverage only, but still has tree measurements",
                        "this usually means the enumerator changed the answer halfway and the old data stayed",
                    ],
                ),
            ),
            (
                "HI_DENS",
                "High-density plots (> 1000 trees)",
                "plot",
                (
                    "A plot is flagged when:",
                    [
                        "more than 1000 trees were recorded in it",
                        "check the dominant species: is it a real dense crop (like coffee or tea), or a typing mistake?",
                    ],
                ),
            ),
        ],
    ),
    (
        "Species",
        [
            (
                "UNCLASS",
                "Unclassified species (all categories)",
                "veg",
                (
                    "Flagged when:",
                    [
                        'Recorded as "other" (primary, young or non-primary trees, palms, bamboo, coverage) and still needs a proper species name.'
                    ],
                ),
            ),
        ],
    ),
]
MATRIX_COLS = [
    ("Measurement methods", ["PARAMS"]),
    ("No vegetation", ["MISS_SUB"]),
    ("Changed answers", ["REVERTED"]),
    ("High density", ["HI_DENS"]),
    ("Height issues", ["T_H"]),
    ("Stem issues", ["T_S"]),
    ("Circumference issues", ["T_C"]),
]


def veg_counts(model, f) -> dict:
    """Findings per enumerator ({code: [count per enumerator]}) for the plots passing the filters."""
    enums, plots = model["enums"], model["plots"]
    out = {}

    def add(code, pi, n=1):
        p = plots[pi]
        if plot_in(model, p, f):
            out.setdefault(code, [0] * len(enums))[p["e"]] += n

    for code, rows in model["gen"].items():
        for r in rows:
            add(code, r[0])
    for r in model["uncl"]:
        add("UNCLASS", r[0])
    trc = model["trc"]
    for t in model["tr"]:
        mask = t[17]
        for i, c in enumerate(trc):
            if mask >> i & 1:
                add(c, t[0])
        for tk, lo, hi in (("T_H", 0, 8), ("T_S", 8, 13), ("T_C", 13, len(trc))):
            if any(mask >> i & 1 for i in range(lo, hi)):
                add(tk, t[0])
    return out


def _pflag(p):
    return p.get("dm") == "diameter" or p.get("du") == "inches" or p.get("hm") == "other"


def vegetation(model, f=None) -> dict:
    s = summary(model, f)
    f = s["filters"]
    plots, enums = model["plots"], model["enums"]
    PLset = {p["id"] for p in s["PL"]}

    vc = veg_counts(model, f)

    def cnt(code, ei):
        if code == "PARAMS":
            return sum(1 for i, p in enumerate(plots) if p["e"] == ei and _pflag(p) and i in PLset)
        return vc.get(code, [0] * len(enums))[ei]

    matrix = []
    for ei, e in enumerate(enums):
        if f["enum"] != ALL and e != f["enum"]:
            continue
        cells, tot = [], 0
        for _, codes in MATRIX_COLS:
            v = sum(cnt(c, ei) for c in codes)
            tot += v
            cells.append(
                {
                    "v": v or "·",
                    "bg": HOLD["bg"] if v else "transparent",
                    "fg": HOLD["fg"] if v else "rgba(49,51,63,.3)",
                }
            )
        matrix.append({"e": e, "cells": cells, "tot": tot})
    matrix.sort(key=lambda r: -r["tot"])
    params = []
    for p in s["PL"]:
        if not _pflag(p):
            continue
        dm, u, hm = p.get("dm"), p.get("du"), p.get("hm")
        params.append(
            {
                "num": len(params) + 1,
                "e": p["en"],
                "measured": p["meas"],
                "dbh": dm,
                "dbhBg": HOLD["bg"] if dm == "diameter" else "transparent",
                "dbhFg": HOLD["fg"] if dm == "diameter" else "#31333F",
                "unit": u,
                "unitBg": HOLD["bg"] if u == "inches" else "transparent",
                "unitFg": HOLD["fg"] if u == "inches" else "#31333F",
                "hm": hm,
                "hmBg": HOLD["bg"] if hm == "other" else "transparent",
                "hmFg": HOLD["fg"] if hm == "other" else "#31333F",
                "kFull": pkey(model, p["id"]),
            }
        )
    groups = []
    for gname, checks in QC_GENERAL:
        out = []
        for code, name, lvl, (head, plain) in checks:
            rows = []
            for pi, sub, finding, detail in model["gen"].get(code, []):
                p = plots[pi]
                if not plot_in(model, p, f):
                    continue
                none = code == "MISS_SUB" and detail == "None"
                rows.append(
                    {
                        "e": enums[p["e"]],
                        "date": p["date"],
                        "dd": p["day"],
                        "finding": finding,
                        "detail": detail,
                        "detailBg": "rgba(255,193,7,.28)" if none else "transparent",
                        "detailFg": "#5C4300" if none else "rgba(49,51,63,.75)",
                        "kFull": pkey(model, pi) if lvl == "plot" or not sub else skey(model, pi, sub),
                    }
                )
            rows.sort(key=lambda r: (r["e"].lower(), r["dd"]))
            for i, r in enumerate(rows):
                r["num"] = i + 1
            others = []
            if code == "UNCLASS":
                gg = {}
                for pi, nm, cat, n in model["uncl"]:
                    p = plots[pi]
                    if not plot_in(model, p, f):
                        continue
                    g = gg.setdefault(nm + "|" + cat, {"name": nm, "cat": cat, "n": 0, "entries": []})
                    g["n"] += n
                    g["entries"].append(
                        {"e": enums[p["e"]], "day": p["date"], "dd": p["day"], "n": n, "kFull": pkey(model, pi)}
                    )
                others = sorted(gg.values(), key=lambda o: o["name"])
                for o in others:
                    o["entries"].sort(key=lambda x: x["dd"])
                n = sum(len(o["entries"]) for o in others)
            else:
                n = len(rows)
            out.append(
                {
                    "code": code,
                    "name": name,
                    "plainHead": head,
                    "plain": plain,
                    "isOther": code == "UNCLASS",
                    "rows": rows,
                    "others": others,
                    "count": n,
                    "countBg": HOLD["bg"] if n else PASS["bg"],
                    "countFg": HOLD["fg"] if n else PASS["fg"],
                    "detailLabel": "Comment"
                    if code == "MISS_SUB"
                    else "Dominant species"
                    if code == "HI_DENS"
                    else "Detail",
                }
            )
        groups.append({"g": gname, "checks": out})
    return dict(
        qcCols=[c[0] for c in MATRIX_COLS],
        qcMatrix=matrix,
        params=params,
        paramsFlag=f"{len(params)} to confirm",
        groups=groups,
        s=s,
    )


# ------------------------------------------------------------------------------ flagged trees
ST = {
    "high": {"bg": "rgba(255,189,69,.35)", "fg": "#7A5A00", "t": "Too high"},
    "low": {"bg": "rgba(28,131,225,.2)", "fg": "#004280", "t": "Too low"},
    "tall": {"bg": "rgba(255,43,43,.18)", "fg": "#B3261E", "t": "Above the limit"},
    "chg": {"bg": "rgba(106,61,154,.18)", "fg": "#4A2470", "t": "Stems don't match circumferences"},
}
_RANK = {"chg": 3, "tall": 2, "high": 1, "low": 1}
TREE_COLS = [
    ("h", "Height"),
    ("cop", "Coppiced / pollarded"),
    ("sb", "Stems at 1.3 m"),
    ("nb", "Circumferences recorded at 1.3 m"),
    ("s10", "Stems at 10 cm"),
    ("n10", "Circumferences recorded at 10 cm"),
    ("cm", "Largest stem at 1.3 m"),
    ("cb", "All stems combined at 1.3 m"),
    ("c10", "All stems combined at 10 cm"),
    ("yr", "Year planted"),
]


def trees(model, f=None) -> list:
    """Every flagged tree (filtered), with display values and, per cell, the flag colour and reasons."""
    f = _f(model, f)
    TRC, TSP = model["trc"], model["tsp"]
    plots, enums = model["plots"], model["enums"]
    out = []

    def ref(i):
        n = TSP[i]
        return n[0].lower() + n[1:] if "(pooled)" in n else n

    for t in model["tr"]:
        (
            pi,
            sb_,
            vg,
            mm,
            spx,
            h,
            cop,
            sb,
            nb,
            s10,
            n10,
            cb,
            cmax,
            c10,
            c10max,
            y,
            y_est,
            mask,
            gmh,
            smh,
            gmc,
            gmcb,
            smc,
            rfx,
        ) = t[:24]
        cmi, c10i = (t[24], t[25]) if len(t) >= 26 else (None, None)
        p = plots[pi]
        if not plot_in(model, p, f):
            continue

        def has(c):
            return bool(mask >> TRC.index(c) & 1)

        fl, why = {}, {}

        def add(col, kind, text):
            if col not in fl or _RANK[kind] > _RANK[fl[col]]:
                fl[col] = kind
            why[col] = (text + " · " + why[col] if kind == "chg" else why[col] + " · " + text) if col in why else text

        if has("H_MAX"):
            add("h", "tall", "Above 40 m")
        if has("H_SPP_HI"):
            add("h", "high", f"At least 3 × the usual height for {ref(rfx)} ({f1(smh)} m)")
        if has("H_SPP_LO"):
            add("h", "low", f"A quarter or less of the usual height for {ref(rfx)} ({f1(smh)} m)")
        if has("H_GRP_HI"):
            add("h", "high", f"More than 4 × the median of its group ({f1(gmh)} m)")
        if has("H_GRP_LO"):
            add("h", "low", f"Less than ¼ of the median of its group ({f1(gmh)} m)")
        if has("H_YR"):
            add("h", "high", f"Taller than 3 m but planted in {y}")
            add("yr", "high", "Planted 2024 or later, height above 3 m")
        if has("COP_HI"):
            add("cop", "high", f"More than 4 × the median of its group ({f1(gmc)} m)")
        if has("COP_LO"):
            add("cop", "low", f"Less than ¼ of the median of its group ({f1(gmc)} m)")
        if has("S_BH"):
            add("sb", "tall", "More than 20 stems at 1.3 m")
        if has("S_10"):
            add("s10", "tall", "More than 10 stems at 10 cm")
        if has("CHG_BH"):
            w = f"{'—' if sb is None else sb} stems typed, but {nb} circumferences recorded"
            add("sb", "chg", w)
            add("nb", "chg", w)
        if has("CHG_10"):
            w = f"{'—' if s10 is None else s10} stems typed at 10 cm, but {n10} circumferences recorded"
            add("s10", "chg", w)
            add("n10", "chg", w)
        if has("S_NOMEAS"):
            w = f"{sb} stems typed, but no circumference recorded at 1.3 m or 10 cm"
            for c in ("sb", "nb", "n10"):
                add(c, "chg", w)
        if has("C_MAX"):
            add("cm", "tall", "Largest stem above 500 cm")
        if has("C_SPP_HI"):
            add("cm", "high", f"At least 3 × the usual largest stem for {ref(rfx)} ({smc} cm)")
        if has("C_SPP_LO"):
            add("cm", "low", f"A quarter or less of the usual largest stem for {ref(rfx)} ({smc} cm)")
        if has("C_MISMATCH"):
            if (cmax or 0) > 100:
                add("cm", "high", "Largest stem above 100 cm on a tree under 2 m tall")
            else:
                add("cm", "low", "Largest stem under 10 cm on a tree over 15 m tall")
        if has("C_YR_BH"):
            add("cm", "high", f"Above 100 cm but planted in {y}")
            add("yr", "high", "Planted 2024 or later, largest stem above 100 cm")
        if has("C_GRP_HI"):
            add("cb", "high", f"More than 4 × the median of its group ({gmcb} cm)")
        if has("C_GRP_LO"):
            add("cb", "low", f"Less than ¼ of the median of its group ({gmcb} cm)")
        if has("C_YR_10"):
            add("c10", "high", f"Largest stem at 10 cm is {c10max} cm (above 60 cm) but planted in {y}")
            add("yr", "high", "Planted 2021 or later, largest stem at 10 cm above 60 cm")

        def m1(v):
            return "—" if v is None else f"{v:.1f} m"

        def cm_(v):
            return "—" if v is None else f"{v} cm"

        def n_(v):
            return "—" if v is None else str(v)

        vals = {
            "h": m1(h),
            "cop": m1(cop),
            "sb": n_(sb),
            "nb": str(nb),
            "s10": n_(s10),
            "n10": str(n10),
            "cm": cm_(cmax),
            "cb": cm_(cb),
            "c10": cm_(c10),
            "yr": "—" if y is None else f"{y}{' (est.)' if y_est else ''}",
        }
        num = {
            "h": h,
            "cop": cop,
            "sb": sb,
            "nb": nb,
            "s10": s10,
            "n10": n10,
            "cm": cmax,
            "cb": cb,
            "c10": c10,
            "c10max": c10max,
            "yr": y,
        }
        key = skey(model, pi, sb_) + f"/new_vegetation[{vg}]/vegetation_measurements[{mm}]"
        out.append(
            {
                "e": enums[p["e"]],
                "date": p["date"],
                "dd": p["day"],
                "species": TSP[spx],
                "key": key,
                "pkey": p.get("key") or pkey(model, pi),
                "eid": p.get("eid"),
                "iso": p.get("iso"),
                "cmi": cmi,
                "c10i": c10i,
                "vals": vals,
                "num": num,
                "flags": fl,
                "why": why,
                "codes": [c for c in TRC if has(c)],
                "tH": any(has(c) for c in TRC[0:8]),
                "tS": any(has(c) for c in TRC[8:13]),
                "tC": any(has(c) for c in TRC[13:]),
            }
        )
    out.sort(key=lambda r: (r["e"].lower(), r["dd"]))
    return out


def tree_reasons(r) -> str:
    return " | ".join(f"{lab}: {r['why'][c]}" for c, lab in TREE_COLS if c in r["why"])


# ------------------------------------------------------------------------------ DQ vs GT
def _ba_missing_reason(r) -> str:
    """Why the plot's basal area is missing, from the official fail reason, in plain words."""
    part = next((x for x in str(r.get("why") or "").split("; ") if x.startswith("basal area:")), "")
    words = {
        "no stems measured in": "no circumference recorded in",
        "not calculable in": "no usable circumference in",
        "no matched subplots in": "no matched subplots in",
    }
    sides = {}
    for bit in part.replace("basal area:", "").split(" and "):
        bit = bit.strip()
        for k, v in words.items():
            if bit.startswith(k):
                sides.setdefault(v, []).append(bit[len(k) :].strip())
    if not sides:
        return "no circumference recorded"
    return "; ".join(f"{v} {' and '.join(x)}" for v, x in sides.items())


def _fmt(v) -> str:
    """A number as typed: 7 rather than 7.0."""
    try:
        v = float(v)
    except (TypeError, ValueError):
        return str(v)
    return str(int(v)) if v.is_integer() else f"{v:g}"


def _okc(ok, t):
    return {"t": t, **(PASS if ok else FAIL)}


def dq_vs_gt(model, f=None, base=None, corrections=None) -> dict:
    """base: the model as collected, when `model` is the simulation with corrections; changed
    numbers then say what they were. corrections: the corrections used (key, species, attribute,
    current, correct), to tag the plots they touch."""
    s = summary(model, f)
    s0 = summary(base, f) if base else None
    was_by_gi = {r["gi"]: r for r in base["dqr"]} if base else {}
    rows = []
    for r in s["DQ"]:
        o = was_by_gi.get(r["gi"])

        def changed(field, _o=o, _r=r):
            return _o is not None and _o[field] != _r[field]

        pk = pkey(model, r["gi"]) + "/"
        mine = [x for x in (corrections or []) if x["key"].startswith(pk)]
        match_pct = r["matched"] / r["validGT"] if r["validGT"] else 0
        res = (
            ("Timing · pass" if r["pass_"] else "Timing · fail")
            if not r["timingOk"]
            else ("Pass" if r["pass_"] else "Fail")
        )
        reasons = []
        c = r["c"]
        if not c["match"]:
            reasons.append(f"Subplot matching {pc(match_pct, 0)} < 80%")
        if not c["tree"]:
            reasons.append(f"Tree count deviation {pc(r['treeDev'])} > 10%")
        if not c["sp"]:
            reasons.append(
                f"Species composition: {pc(r['found'], 0)} of GT species found"
                + ("" if r["domOk"] else ", dominant species differs")
            )
        ba_na = r["baD"] is None or r["baG"] is None
        ba_why = _ba_missing_reason(r) if ba_na else ""
        if not c["ba"]:
            reasons.append(
                f"Basal area could not be calculated ({ba_why})"
                if ba_na
                else f"Basal area deviation {pc(r['baDev'])} > 15%"
            )
        if not c["spl"]:
            reasons.append(f"Species level: {pc(r['spPass'], 0)} passed, {r['fail4a']} species failing 4a")
        dd = "n/a" if r["days"] is None else f"{r['days']} day" + ("" if r["days"] == 1 else "s")
        hok = False
        if r["hG"] is not None and r["hD"] is not None:
            dh = abs(r["hD"] - r["hG"])
            hok = (bool(r["hG"]) and dh / r["hG"] <= 0.15) or dh <= 1
        height = {
            "t": f"{f1(r['hD'])} / {f1(r['hG'])} m" + (f" (GT was {f1(o['hG'])})" if changed("hG") else ""),
            **(NEU if hok else HOLD),
        }
        SR = r["sp"]
        gt_sp = [x for x in SR if x["gt"] > 0]
        fnd = [x for x in gt_sp if x["dq"] > 0]
        shr = len(fnd) / len(gt_sp) if gt_sp else 0

        def card(q, ok, a):
            return {
                "q": q,
                "a": a,
                "bg": PASS["bg"] if ok else FAIL["bg"],
                "fg": PASS["fg"] if ok else FAIL["fg"],
                "bd": PASS["fg"] if ok else FAIL["fg"],
            }

        comp = {}
        for x in SR:
            g, d = x["gt"] > 0, x["dq"] > 0
            rk = 2 if g and d else 0 if g else 1
            st = PASS if rk == 2 else FAIL if rk == 0 else {"bg": "rgba(255,193,7,.22)", "fg": "#7A5A00"}
            dg, ddq = x["name"] in r["dG"], x["name"] in r["dD"]
            dm = "Both" if dg and ddq else "GT" if dg else "DQ" if ddq else ""
            ds = PASS if dm == "Both" else FAIL
            comp[x["name"]] = {
                "rec": "Both" if rk == 2 else "GT only" if rk == 0 else "DQ only",
                "recBg": st["bg"],
                "recFg": st["fg"],
                "dom": dm,
                "domBg": ds["bg"],
                "domFg": ds["fg"],
            }
        bt = []
        for x in sorted(SR, key=lambda x: (0 if x["test"] == "4a" else 1, 1 if x["pass_"] else 0, x["name"] or "")):
            g, d = x["baG"], x["baD"]
            dv = abs((d or 0) - g) / g if g else None
            dt = x["dq"] - x["gt"]
            bt.append(
                {
                    "name": x["name"],
                    "judged": "Basal area" if x["test"] == "4a" else "Tree count",
                    "baD": f1(d, 2),
                    "baG": f1(g, 2),
                    "baDev": "n/a" if dv is None else pc(dv),
                    "tD": str(x["dq"]),
                    "tG": str(x["gt"]),
                    "dT": ("+" if dt > 0 else "") + str(dt),
                    "tb": "rgba(28,131,225,.08)" if x["test"] == "4a" else "transparent",
                    "tt": "rgba(255,193,7,.14)" if x["test"] == "4b" else "transparent",
                    **chip("Pass" if x["pass_"] else "Fail", PASS if x["pass_"] else FAIL),
                    **comp.get(x["name"], {}),
                }
            )
        n_ok = sum(1 for x in SR if x["pass_"])
        big = [x for x in SR if x["test"] == "4a"]
        big_ok = [x for x in big if x["pass_"]]
        sm = [x for x in SR if x["test"] == "4b"]
        sm_ok = [x for x in sm if x["pass_"]]
        sm_ok_b = (len(sm_ok) / len(sm) >= 0.8) if sm else True
        c4 = c["spl"]
        unm = [
            {"side": "GT", "e": r["en"], "n": f"Subplot {n}", "kFull": skey(model, r["gi"], n)} for n in r["unG"]
        ] + [
            {"side": "DQ", "e": r["dqE"], "n": f"Subplot {n}", "kFull": dq_pkey(model, r["dk"]) + f"/sub_plot[{n}]"}
            for n in r["unD"]
        ]
        rows.append(
            {
                "enums": f"{r['en']} / {r['dqE']}",
                "days": dd,
                "daysSt": PASS if r["timingOk"] else HOLD,
                "match": _okc(c["match"], f"{r['matched']}/{r['validGT']} · {pc(match_pct, 0)}"),
                "tree": _okc(c["tree"], f"{r['tD']} / {r['tG']} · {pc(r['treeDev'])}"),
                "sp": _okc(c["sp"], f"{pc(r['found'], 0)} · " + ("dominant ✓" if r["domOk"] else "dominant ✗")),
                "ba": _okc(
                    c["ba"],
                    f"not calculated · {ba_why}"
                    if ba_na
                    else (
                        f"{f1(r['baD'], 2)} / {f1(r['baG'], 2)} · {pc(r['baDev'])}"
                        + f" (GT was {f1(o['baG'], 2)} · {pc(o['baDev'])})"
                        if changed("baG")
                        else f"{f1(r['baD'])} / {f1(r['baG'])} · {pc(r['baDev'])}"
                    ),
                ),
                "spl": _okc(
                    c["spl"],
                    pc(r["spPass"], 0)
                    + (f" · {r['fail4a']} 4a ✗" if r["fail4a"] else "")
                    + (f" (was {pc(o['spPass'], 0)})" if changed("spPass") else ""),
                ),
                "res": chip(
                    res + (f" (was {'pass' if o['pass_'] else 'fail'})" if changed("pass_") else ""),
                    PASS if res == "Pass" else FAIL if res == "Fail" else HOLD,
                ),
                "corrN": f"{len(mine)} correction{'' if len(mine) == 1 else 's'}" if mine else "",
                "corrNote": (
                    "Corrections applied to this plot's GT data: "
                    + " · ".join(
                        f"{x['species']} {x['attribute']} {_fmt(x['current'])} → {_fmt(x['correct'])}" for x in mine
                    )
                    + "."
                )
                if mine
                else "",
                "height": height,
                "dqK": dq_pkey(model, r["dk"]),
                "gtK": pkey(model, r["gi"]),
                "why": " · ".join(reasons) if reasons else "All criteria pass.",
                "whyFg": FAIL["fg"] if reasons else PASS["fg"],
                "timingNote": ""
                if r["timingOk"]
                else (
                    "Timing flagged: DQ measured "
                    + ("on the same day as GT" if r["days"] == 0 else f"{r['days']} days after GT")
                    + ". It still counts in the pass rate; its batch is on hold until the timing is explained."
                ),
                "unmRows": unm,
                "bt": bt,
                "btTot": {
                    "baD": f1(r["baD"], 2),
                    "baG": f1(r["baG"], 2),
                    "baDev": pc(r["baDev"]),
                    "tD": str(r["tD"]),
                    "tG": str(r["tG"]),
                    "tDev": pc(r["treeDev"]),
                    "baBg": PASS["bg"] if c["ba"] else FAIL["bg"],
                    "baFg": PASS["fg"] if c["ba"] else FAIL["fg"],
                    "tBg": PASS["bg"] if c["tree"] else FAIL["bg"],
                    "tFg": PASS["fg"] if c["tree"] else FAIL["fg"],
                    "c4t": "Pass" if c4 else "Fail",
                    "c4bg": PASS["bg"] if c4 else FAIL["bg"],
                    "c4fg": PASS["fg"] if c4 else FAIL["fg"],
                    "c4tip": f"Species level: {n_ok} of {len(SR)} species match ({round(n_ok / max(1, len(SR)) * 100)}%, need 80%)"
                    + (
                        f"; {r['fail4a']} species with 10+ GT trees {'does' if r['fail4a'] == 1 else 'do'} not match on basal area."
                        if r["fail4a"]
                        else "; all species with 10+ GT trees match on basal area."
                    ),
                },
                "cc1": card(
                    "Are at least 80% of the GT species found in DQ?",
                    shr >= 0.8,
                    ("Yes" if shr >= 0.8 else "No") + f" · {round(shr * 100)}% ({len(fnd)} out of {len(gt_sp)})",
                ),
                "cc2": card("Same dominant species?", r["domOk"], "Yes" if r["domOk"] else "No"),
                "bc1": card(
                    "Does the basal area of all species with 10+ trees match?",
                    len(big_ok) == len(big),
                    (
                        "n/a · no species with 10+ trees"
                        if not big
                        else ("Yes" if len(big_ok) == len(big) else "No") + f" · {len(big_ok)} of {len(big)} match"
                    ),
                ),
                "bc2": card(
                    "Does the tree count of the other species match?",
                    sm_ok_b,
                    ("Yes" if sm_ok_b else "No") + f" · {len(sm_ok)} of {len(sm)} match",
                ),
                "_rk": (3 if r["pass_"] else 0) if r["timingOk"] else (2 if r["pass_"] else 1),
                "_nf": sum(1 for v in c.values() if not v),
            }
        )
    rows.sort(key=lambda x: (x["_rk"], -x["_nf"]))
    for i, x in enumerate(rows):
        x["num"] = i + 1
    rate = s["rate"]

    def rate_t(x):
        return "n/a" if x is None else pc(x, 0)

    def was(now, then):
        if s0 is None:
            return ""
        return "unchanged" if now == then else f"as collected: {then}"

    cards = [
        {"label": "DQ-checked plots", "value": str(len(s["DQ"]))},
        {"label": "Pass", "value": str(s["n_pass"]), "fg": PASS["fg"], "sub": was(s["n_pass"], s0 and s0["n_pass"])},
        {"label": "Fail", "value": str(s["n_fail"]), "fg": FAIL["fg"], "sub": was(s["n_fail"], s0 and s0["n_fail"])},
        {"label": "Timing flagged", "value": str(len(s["on_hold"])), "fg": HOLD["fg"]},
        {
            "label": "DQ pass rate",
            "value": rate_t(rate),
            "sub": was(rate_t(rate), rate_t(s0["rate"]) if s0 else None),
        },
    ]
    unm = [dict(u, kFull="uuid:" + u["k"]) for u in model["unmatchedDQ"]]
    return dict(dqRows=rows, dqCards=cards, unmDQ=unm, s=s)


# ------------------------------------------------------------------------------ batches
def batches(model, f=None) -> dict:
    s = summary(model, f)

    def st_style(t):
        return PASS if t == "Pass" else FAIL if t == "Fail" else HOLD if t == "DQ on hold" else NEU

    sampling = [
        dict(
            r,
            **chip("Meets" if r["ok"] else "Issue", PASS if r["ok"] else FAIL),
            missFg=FAIL["fg"] if r["missing"] else "rgba(49,51,63,.5)",
        )
        for r in s["samp_rows"]
    ]
    sampling.sort(key=lambda r: (-r["missing"], r["valid"] / max(1, r["req"]), -r["n"]))
    rows = []
    for b in sorted(s["batch_rows"], key=lambda b: (b["e"].lower(), b["bn"])):
        ps = b["plots"]
        rows.append(
            {
                "e": b["e"],
                "bn": f"Batch {b['bn']}",
                "n": f"{len(ps)} plots",
                "from": f"{ps[0]['date']} – {ps[-1]['date']}",
                "closer": f"DQ on plot collected {b['closer']['date']}" if b["closer"] else "Not closed yet",
                **chip(b["status"], st_style(b["status"])),
                "plots": [
                    {
                        "num": j + 1,
                        "date": p["date"],
                        "role": "DQ-checked (closes batch)" if b["closer"] is p else "GT only",
                        "kFull": pkey(model, p["id"]),
                    }
                    for j, p in enumerate(ps)
                ],
            }
        )
    return dict(sampling=sampling, batches=rows, s=s)
