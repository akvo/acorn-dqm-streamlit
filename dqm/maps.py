"""The subplot map (folium), as in the tool's Map View, coloured by the official validity check."""

from __future__ import annotations

import html as _html
import re

from dqm.model import RULES

_REASON = {k: why for k, _, why in RULES}
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def find_plot(model: dict, query: str):
    """Plot index for a pasted plot, subplot or vegetation key (GT or DQ), or None."""
    q = (query or "").strip().lower()
    if not q:
        return None
    m = UUID.search(q)
    needle = m.group(0) if m else q.replace("uuid:", "").split("/")[0]
    for i, p in enumerate(model["plots"]):
        if needle in p["k"].lower():
            return i
    for r in model["dqr"]:
        if needle in model["dqk"][r["dk"]].lower():
            return r["gi"]
    return None


def subplot_map(
    gdf, model: dict, plot_keys: set, selected_key: str | None = None, coverage: set | None = None, height: int = 520
):
    """Folium map of the subplots of `plot_keys`. Valid = green, invalid = red (official v2.3 rules);
    plots in `coverage` get a purple outline; `selected_key` zooms to that plot."""
    import folium
    from folium.plugins import Fullscreen

    sub = gdf[gdf["PLOT_KEY"].isin(plot_keys)] if "PLOT_KEY" in gdf.columns else gdf
    sub = sub[~sub.geometry.is_empty & sub.geometry.notna()]
    if selected_key:
        focus = sub[sub["PLOT_KEY"] == selected_key]
    else:
        focus = sub
    if not len(focus):
        focus = sub
    if not len(focus):
        return None
    b = focus.total_bounds
    m = folium.Map(location=[(b[1] + b[3]) / 2, (b[0] + b[2]) / 2], zoom_start=12, tiles=None, control_scale=True)
    folium.TileLayer(
        tiles="https://mt1.google.com/vt/lyrs=y&x={x}&y={y}&z={z}", attr="Google", name="Satellite", show=True
    ).add_to(m)
    folium.TileLayer("OpenStreetMap", name="OpenStreetMap", show=False).add_to(m)
    valid_g = folium.FeatureGroup(name="Valid subplots")
    invalid_g = folium.FeatureGroup(name="Invalid subplots")
    cov_g = folium.FeatureGroup(name="Plots with coverage-only subplots")
    sv, sr = model.get("subplot_valid", {}), model.get("subplot_reasons", {})
    enum_of = {p["key"]: model["enums"][p["e"]] for p in model["plots"]}
    date_of = {p["key"]: p["date"] for p in model["plots"]}
    for _, row in sub.iterrows():
        sid = str(row.get("subplot_id", ""))
        ok = sv.get(sid, bool(row.get("geom_valid", True)))
        reasons = ", ".join(_REASON.get(k, k) for k in sr.get(sid, [])) if not ok else ""
        pk = row.get("PLOT_KEY")
        num = re.search(r"sub_plot\[(\d+)\]", sid)
        tip = f"{enum_of.get(pk, '')} · {date_of.get(pk, '')} · subplot {num.group(1) if num else '?'}"
        pop = (
            f"<div style='font-family:Arial,sans-serif;font-size:12px;min-width:240px'>"
            f"<b style='color:{'#2E7D32' if ok else '#B3261E'}'>{'Valid' if ok else 'Invalid'}</b>"
            + (f"<br><span style='color:#B3261E'>{_html.escape(reasons)}</span>" if reasons else "")
            + f"<br>{_html.escape(tip)}<br>Area: {row.get('area_m2', 0) or 0:.0f} m²"
            f"<br><span style='font-family:monospace;font-size:11px;word-break:break-all'>{_html.escape(sid)}</span></div>"
        )
        geoms = list(row.geometry.geoms) if row.geometry.geom_type == "MultiPolygon" else [row.geometry]
        for g in geoms:
            if g.geom_type != "Polygon":
                continue
            folium.Polygon(
                locations=[(y, x) for x, y in g.exterior.coords],
                tooltip=("" if ok else "Invalid · ") + tip,
                popup=folium.Popup(pop, max_width=320),
                color="#4CAF50" if ok else "#E4572E",
                weight=2 if ok else 2.5,
                fill=True,
                fill_color="#81C784" if ok else "#E57373",
                fill_opacity=0.3 if ok else 0.45,
            ).add_to(valid_g if ok else invalid_g)
        if coverage and pk in coverage:
            for g in geoms:
                if g.geom_type == "Polygon":
                    folium.Polygon(
                        locations=[(y, x) for x, y in g.exterior.coords], color="#6A3D9A", weight=3, fill=False
                    ).add_to(cov_g)
    valid_g.add_to(m)
    invalid_g.add_to(m)
    if coverage:
        cov_g.add_to(m)
    folium.LayerControl(position="topright").add_to(m)
    Fullscreen(position="topleft").add_to(m)
    m.fit_bounds([[b[1], b[0]], [b[3], b[2]]])
    return m


def plot_keys_in(model: dict, f) -> set:
    from dqm.store import plot_in

    return {p["key"] for p in model["plots"] if plot_in(model, p, f)}


def coverage_keys(model: dict, f) -> set:
    from dqm.store import plot_in

    return {model["plots"][i]["key"] for i in model["cov"] if plot_in(model, model["plots"][i], f)}


def filter_gdf(gdf, keys: set):
    if gdf is None or "PLOT_KEY" not in getattr(gdf, "columns", []):
        return gdf
    return gdf[gdf["PLOT_KEY"].isin(keys)]
