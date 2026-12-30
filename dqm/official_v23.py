"""Official DQ quality report logic (dq_quality_report v2.3, 2026-11-12), adapted to run on
in-memory sheets instead of Excel paths.

Every function that took an Excel path now takes a "source": a list of the survey's sheets in
export order [plots, sub_plot, new_vegetation, vegetation_measurements, circumference_bh_group],
each with the export's own KEY / PARENT_KEY columns. Use dqm.sheets.to_source() to build one from
the tool's loaded data. The checks and thresholds themselves are unchanged from the script.
"""

from __future__ import annotations

import json
import functools
import math
import warnings
from typing import Optional, Union

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from geojson_rewind import rewind
from pyproj import CRS, Geod, Transformer
from shapely.geometry import GeometryCollection, MultiPolygon, Point, Polygon, shape
from shapely.geometry.polygon import orient
from shapely.lib import ShapelyError

import utm


# ---- CELL
def _sheet(source, index: int) -> pd.DataFrame:
    """Sheet `index` of an in-memory source (see module docstring), as a copy."""
    df = source[index]
    return df.copy() if df is not None else pd.DataFrame()


SCRIPT_VERSION = "2.3 (2026-11-12)"
ANNEX_VERSION = "Data Quality Requirements - Contract Annex (11 November 2026)"
CRS_WGS84 = "EPSG:4326"

# --- subplot geometry validity --------------------------------------------------------
MIN_SUBPLOT_AREA_M2 = 450
MAX_SUBPLOT_AREA_M2 = 750
MAX_VERTICES = 4  # subplots need MORE than this many vertices
LENGTH_WIDTH_RATIO_THRESHOLD = 2
PROTRUDING_RATIO_THRESHOLD = 1.55
WITHIN_RADIUS_THRESHOLD_M = 40
GPS_ACCURACY_M = 10  # vertices with worse accuracy are dropped

# --- subplot content validity -----------------------------------------------------------
MAX_OTHER_WITHOUT_NAME = 10  # max. "other" species entries without a written name

# --- plot and case validity -------------------------------------------------------------
PLOT_MIN_VALID_SHARE = 0.80  # share of MEASURED subplots that must be valid
PLOT_MIN_VALID_SUBPLOTS = 6  # and at least this many valid subplots
CASE_MIN_VALID_PLOTS_SHARE = 0.80
CASE_MIN_VALID_SUBPLOTS_SHARE = 0.80

# Species left out of every criterion (testing only - keep EMPTY for contract reporting).
EXCLUDED_SPECIES = []

# --- DQ sampling and timing -------------------------------------------------------------
DQ_SAMPLING_MIN_SHARE = 1 / 5  # at least 1 DQ check in every 5 GT plots per enumerator
DQ_MIN_DAYS_AFTER_GT = 1  # "the day after": 1 calendar day after the GT start date
DQ_MAX_DAYS_AFTER_GT = 1

# --- plot / subplot matching --------------------------------------------------------------
PLOT_MIN_OVERLAP = 0.80
SUBPLOT_MIN_OVERLAP_MATCH = 0.50
SUBPLOT_MAX_CENTROID_DIST_M = 10
SUBPLOT_MIN_MATCHED_SHARE = 0.80  # share of valid GT subplots that must have a matched DQ subplot

# --- criterion 1: tree count --------------------------------------------------------------
TREE_COUNT_MAX_DEV = 0.10  # 10% ...
TREE_COUNT_ABS_TOL = 0  # ... or at most this many trees (0 = no absolute tolerance)

# --- criterion 2: species composition ----------------------------------------------------
SPECIES_MIN_OVERLAP = 0.80

# --- criterion 3: basal area --------------------------------------------------------------
BASAL_AREA_MAX_DEV = 0.15  # 15% ...
BASAL_AREA_ABS_TOL_M2_HA = 0  # ... or at most this many m2/ha (0 = no absolute tolerance)
D10_TO_DBH_DIVISOR = 1.195  # Equation 3: DBH = D10 / 1.195 - 1.488 (cm)
D10_TO_DBH_INTERCEPT = 1.488

# --- criterion 4: species level -----------------------------------------------------------
SPECIES_MIN_TREES_FOR_BA = 10  # 4a (basal area) for species with >= this many GT trees
SPECIES_BA_MAX_DEV = 0.20
SPECIES_BA_ABS_TOL_M2_HA = 0.2
SPECIES_COUNT_TOLERANCE = 1  # 4b (tree count) for the other species
SPECIES_LEVEL_MIN_PASS_SHARE = 0.80  # share of species that must pass 4a/4b

# --- height (reported for monitoring) ------------------------------------------------------
HEIGHT_MAX_DEV = 0.15
HEIGHT_ABS_TOL_M = 1.0

# --- what counts in overall_pass ------------------------------------------------------------
INCLUDE_SPECIES_LEVEL_IN_OVERALL = True
INCLUDE_HEIGHT_IN_OVERALL = False

# --- payment scheme (annex section 5.3): DQ pass rate -> quality level and payment factor ---
# (minimum pass rate, quality level, payment factor on the retention), highest first
PASS_RATE_LEVELS = [
    (0.95, "Exceeds requirements", 1.00),
    (0.90, "Meets requirements", 1.00),
    (0.80, "Partly meets", 0.75),
    (0.70, "Partly meets, below standard", 0.50),
    (0.00, "Does not meet", 0.00),
]


def within_tolerance(gt, dq, max_rel_dev, abs_tol):
    """Returns (relative deviation, passed). Passes when the relative deviation is within
    max_rel_dev OR the absolute difference is within abs_tol (fair for small numbers)."""
    if pd.isna(gt) or pd.isna(dq):
        return np.nan, False
    diff = abs(dq - gt)
    rel = diff / gt if gt > 0 else (0.0 if diff == 0 else np.inf)
    return rel, bool(rel <= max_rel_dev or (abs_tol > 0 and diff <= abs_tol))


def pct(x):
    """Relative deviation -> rounded % for the report (None when not defined)."""
    return round(x * 100, 1) if pd.notna(x) and np.isfinite(x) else None


def tolerance_text(max_rel_dev, abs_tol, unit):
    """'<= 15%' or '<= 20% OR <= 0.2 m2/ha' - the absolute part is left out when it is 0."""
    txt = f"deviation <= {max_rel_dev:.0%}"
    return txt + (f" OR absolute difference <= {abs_tol} {unit}" if abs_tol > 0 else "")


# ---- CELL
class GeometryTypeError(ShapelyError):
    """Raised when a geometry type is unrecognized or inappropriate."""


def mapping(ob):
    return ob.__geo_interface__


def transform(func, geom):
    """Applies `func` to all coordinates of `geom` (same logic as shapely's
    own `shapely.ops.transform`, kept local so behaviour matches the
    original notebooks exactly)."""
    if geom.is_empty:
        return geom
    if geom.geom_type in ("Point", "LineString", "LinearRing", "Polygon"):
        try:
            if geom.geom_type in ("Point", "LineString", "LinearRing"):
                return type(geom)(zip(*func(*zip(*geom.coords))))
            elif geom.geom_type == "Polygon":
                shell = type(geom.exterior)(zip(*func(*zip(*geom.exterior.coords))))
                holes = list(type(ring)(zip(*func(*zip(*ring.coords)))) for ring in geom.interiors)
                return type(geom)(shell, holes)
        except TypeError:
            if geom.geom_type in ("Point", "LineString", "LinearRing"):
                return type(geom)([func(*c) for c in geom.coords])
            elif geom.geom_type == "Polygon":
                shell = type(geom.exterior)([func(*c) for c in geom.exterior.coords])
                holes = list(type(ring)([func(*c) for c in ring.coords]) for ring in geom.interiors)
                return type(geom)(shell, holes)
    elif geom.geom_type.startswith("Multi") or geom.geom_type == "GeometryCollection":
        return type(geom)([transform(func, part) for part in geom.geoms])
    else:
        raise GeometryTypeError(f"Type {geom.geom_type!r} not recognized")


def length_width_ratio(geom: Polygon, geodisic=False) -> Optional[float]:
    if geom.is_empty:
        return None
    if not geodisic:
        geom = geom_to_utm(geom)
    mbb = geom.minimum_rotated_rectangle
    x, y = mbb.exterior.coords.xy
    if geodisic:
        geod = Geod(ellps="WGS84")
        edge_length = (
            geod.inv(x[0], y[0], x[1], y[1])[2],
            geod.inv(x[1], y[1], x[2], y[2])[2],
        )
    else:
        edge_length = (
            Point(x[0], y[0]).distance(Point(x[1], y[1])),
            Point(x[1], y[1]).distance(Point(x[2], y[2])),
        )
    if min(edge_length) == 0:
        ratio = max(edge_length) / 0.00000000001
    else:
        ratio = max(edge_length) / min(edge_length)
    return ratio


def add_length_width_ratio(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    gdf["length_width_ratio"] = gdf.geometry.apply(length_width_ratio, geodisic=True)
    return gdf


def calculate_minimum_rotated_rectangle(gdf: gpd.GeoDataFrame, geodesic=False) -> gpd.GeoDataFrame:
    if not geodesic:
        gdf["minimum_rotated_rectangle_m2"] = gdf.geometry.apply(
            lambda x: geom_to_utm(x).minimum_rotated_rectangle.area
        )
    else:
        geod = Geod(ellps="WGS84")
        gdf["minimum_rotated_rectangle_m2"] = gdf.geometry.apply(
            lambda x: abs(geod.geometry_area_perimeter(x.minimum_rotated_rectangle)[0])
        )
    return gdf


def calculate_area(
    gdf: gpd.GeoDataFrame,
    geodisic=False,
    area_field: str = "area_m2",
    geometry_field: str = "geometry",
) -> gpd.GeoDataFrame:
    if len(gdf) == 0:
        gdf[area_field] = None
        gdf[area_field] = gdf[area_field].astype(float)
        return gdf

    if geodisic:
        if gdf.crs.to_epsg() != 4326:
            gdf_4326 = gdf.to_crs(CRS_WGS84)
        else:
            gdf_4326 = gdf
        geod = Geod(ellps="WGS84")
        gdf[area_field] = gdf_4326[geometry_field].apply(
            lambda x: 0 if x is None or pd.isna(x) else abs(geod.geometry_area_perimeter(x)[0])
        )
    else:
        if gdf.crs.is_projected:
            gdf[area_field] = gdf[geometry_field].area
        else:
            gdf[area_field] = gdf[geometry_field].apply(lambda x: 0 if x is None or pd.isna(x) else geom_to_utm(x).area)
    return gdf


def add_protruding_ratio(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    gdf_shapes = (
        gdf[~gdf.geometry.isna()]
        .pipe(calculate_area, geodisic=True)
        .pipe(calculate_minimum_rotated_rectangle, geodesic=True)
        .assign(mrr_ratio=lambda x: x.minimum_rotated_rectangle_m2 / x.area_m2)
        .drop(columns=["area_m2", "minimum_rotated_rectangle_m2"])
    )
    return gdf_shapes


# ---- CELL
def fix_self_intersecting_square(geom: Polygon) -> Polygon:
    if geom is None:
        return geom
    if geom.is_valid:
        return geom
    coords = geom.exterior.coords.xy
    if len(coords[0]) == 5:
        return geom.convex_hull
    return geom


def fix_with_orient(geom: Polygon) -> Polygon:
    if geom is None:
        return geom
    if geom.is_valid:
        return geom
    new_geom = orient(geom)
    if new_geom.is_valid:
        return new_geom
    return geom


def fix_with_rewind(geom: Polygon) -> Polygon:
    if geom is None:
        return geom
    if geom.is_valid:
        return geom
    new_geom = shape(json.loads(rewind(json.dumps(mapping(geom)))))
    if new_geom.is_valid:
        return new_geom
    return geom


def fix_with_zero_buffer(geom: Polygon) -> Polygon:
    if geom is None:
        return None
    elif geom.is_valid:
        return geom
    new_geom = geom.buffer(0)
    if geom.area > 0:
        ratio = new_geom.area / geom.area
    else:
        ratio = 10000
    if 0.995 <= ratio < 1.005:
        return new_geom
    return geom


def fix_with_2d_polygon(geom: Polygon) -> Polygon:
    if geom is None:
        return Polygon()
    else:
        return shapely.wkb.loads(shapely.wkb.dumps(geom, output_dimension=2))


@functools.lru_cache(maxsize=256)
def _utm_crs(zone: int, south: bool) -> CRS:
    return CRS.from_dict({"proj": "utm", "zone": zone, "south": south})


@functools.lru_cache(maxsize=512)
def _utm_transform(zone: int, south: bool, inverse: bool = False):
    """Cached WGS84 <-> UTM transform. Same result as building a new Transformer for every
    geometry (as the script does), which took most of the run time."""
    a, b = CRS(CRS_WGS84), _utm_crs(zone, south)
    return (
        Transformer.from_crs(b, a, always_xy=True) if inverse else Transformer.from_crs(a, b, always_xy=True)
    ).transform


def geom_to_utm(geom: Polygon) -> Polygon:
    if geom.is_empty:
        return geom
    lon, lat = geom.centroid.x, geom.centroid.y
    if not -80.0 <= lat <= 84.0:
        return Polygon()
    if not -180.0 <= lon <= 180.0:
        return Polygon()
    _, _, zone, _ = utm.from_latlon(lat, lon)
    project = _utm_transform(zone, lat < 0)
    return transform(project, geom)


def geom_to_utm_with_crs(geom: Polygon):
    if geom.is_empty:
        return geom
    lon, lat = geom.centroid.x, geom.centroid.y
    if not -80.0 <= lat <= 84.0:
        return Polygon()
    if not -180.0 <= lon <= 180.0:
        return Polygon()
    _, _, zone, _ = utm.from_latlon(lat, lon)
    crs_dict = (zone, lat < 0)
    project = _utm_transform(zone, lat < 0)
    geom_utm = transform(project, geom)
    return geom_utm, crs_dict


def simplify_geometry(geom, tolerance: float = 0.05, units="meters"):
    assert units in ("meters", "degrees")
    if geom.is_empty:
        return geom
    if units == "meters":
        utm_geom_with_crs = geom_to_utm_with_crs(geom)
        if isinstance(utm_geom_with_crs, tuple):
            utm_geom, utm_crs_dict = utm_geom_with_crs
        else:
            return utm_geom_with_crs
        utm_geom_s = utm_geom.simplify(tolerance, preserve_topology=True)
        project = _utm_transform(utm_crs_dict[0], utm_crs_dict[1], inverse=True)
        simple_geom = transform(project, utm_geom_s)
    else:
        simple_geom = geom.simplify(tolerance, preserve_topology=True)
    if ~simple_geom.is_valid:
        return geom
    return simple_geom


def nr_vertices(geom: Polygon) -> Optional[int]:
    if geom is None or geom.is_empty:
        return 0
    elif isinstance(geom, Polygon):
        return len(geom.exterior.coords.xy[0])
    else:
        return None


def number_of_vertices_per_polygon(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    gdf["nr_vertices"] = gdf.geometry.apply(nr_vertices)
    return gdf


def remove_duplicate_vertices(geom: Polygon) -> Polygon:
    if geom.is_empty:
        return Polygon()
    coords_list = list(geom.exterior.coords)
    if ~len(coords_list) == 0:
        if coords_list[0] == coords_list[-1]:
            coords_list = coords_list[:-1]
        unique_vertices = list(set(coords_list))
        if len(unique_vertices) < len(coords_list):
            unique_vertices.append(unique_vertices[0])
            if len(unique_vertices) > 2:
                return Polygon(unique_vertices)
            else:
                return Polygon()
    return geom


def replace_area_zero(geom: Polygon) -> Polygon:
    if geom is None:
        return None
    elif geom.area == 0 and geom.is_empty:
        return Polygon()
    else:
        return geom


def replace_invalid(geom: Polygon) -> Polygon:
    if geom.is_valid:
        return geom
    elif geom.buffer(0).is_empty:
        return geom.representative_point().buffer(0.00005)
    else:
        return Polygon()


def replace_multipolygons(geom: Union[Polygon, MultiPolygon, GeometryCollection]):
    if isinstance(geom, Polygon):
        return geom
    elif isinstance(geom, MultiPolygon):
        if len(geom.geoms) == 1:
            return geom.geoms[0]
        total_area_geom = geom_to_utm(geom).area
        max_area_geom = max(geom.geoms, key=lambda x: geom_to_utm(x).area)
        max_area = geom_to_utm(max_area_geom).area
        if 0.9 * total_area_geom < max_area:
            return max_area_geom
        return geom
    elif isinstance(geom, GeometryCollection):
        if len(geom.geoms) == 1:
            return geom.geoms[0]
        return geom
    else:
        raise SyntaxError("Geometry is not a Polygon, Multipolygon or GeometryCollection")


def replace_none_geometries(geom: Polygon) -> Polygon:
    if geom is None:
        return Polygon()
    return geom


def replace_out_of_bound_geometries(geom: Polygon) -> Polygon:
    if geom.is_empty:
        return geom
    minx, miny, maxx, maxy = geom.bounds
    if minx <= -180 or 180 <= maxx or miny <= -80 or 84 <= maxy:
        return Polygon()
    return geom


# ---- CELL
class WGS84Point:
    """A point on earth in WGS 84 (EPSG 4326)."""

    __slots__ = ("latitude", "longitude")

    def __init__(self, latitude: float, longitude: float):
        if not (-90.0 <= latitude <= 90.0):
            raise ValueError(f"latitude should be between -90 and 90 but found {latitude!r}")
        if not (-180.0 <= longitude <= 180.0):
            raise ValueError(f"longitude should be between -180 and 180 but found {longitude!r}")
        self.latitude = latitude
        self.longitude = longitude


def gdf_center(gdf: gpd.GeoDataFrame) -> WGS84Point:
    min_lon, min_lat, max_lon, max_lat = gdf.geometry.total_bounds
    return WGS84Point(latitude=(min_lat + max_lat) / 2, longitude=(min_lon + max_lon) / 2)


def epsg_code(lon: float, lat: float) -> str:
    utm_band = str((math.floor((lon + 180) / 6) % 60) + 1)
    if len(utm_band) == 1:
        utm_band = "0" + utm_band
    return ("326" if lat >= 0 else "327") + utm_band


def wgs_to_utm(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    gdf.crs = CRS_WGS84
    centroid = gdf_center(gdf)
    code = epsg_code(centroid.longitude, centroid.latitude)
    return gdf.to_crs(f"EPSG:{code}")


def validate_overlap(
    gdf: gpd.GeoDataFrame,
    id_column: str,
    min_overlap: float,
    buffer: float = -5,
    filter=lambda x: x,
) -> gpd.GeoDataFrame:
    df_overlap = (
        gdf.pipe(lambda x: wgs_to_utm(x))
        .assign(geometry=lambda x: x.geometry.buffer(buffer))
        .to_crs(CRS_WGS84)
        .pipe(filter)
        .pipe(calculate_area, geodisic=True)
        .pipe(lambda x: x.overlay(x, keep_geom_type=False))
        .pipe(lambda x: x[x[f"{id_column}_1"] != x[f"{id_column}_2"]])
        .pipe(calculate_area, geodisic=True)
        .assign(
            min_area=lambda x: x[["area_m2_1", "area_m2_2"]].min(axis=1) if not x.empty else pd.Series(dtype="float64"),
            overlay_ratio=lambda x: x.area_m2 / x.min_area,
            overlap=lambda x: min_overlap < x.overlay_ratio.to_numpy(),
        )
        .pipe(lambda x: x[x.overlap])
    )
    if df_overlap.empty:
        df_overlap_all = gpd.GeoDataFrame(columns=[id_column, "overlap_ids", "percentage_overlap"])
    else:
        df_overlap_ids = (
            df_overlap.groupby(f"{id_column}_1")[f"{id_column}_2"]
            .apply(lambda x: ";".join([str(i) for i in x if i is not None]))
            .reset_index()
            .rename(columns={f"{id_column}_1": id_column, f"{id_column}_2": "overlap_ids"})
        )
        df_overlap_max = (
            df_overlap.groupby(f"{id_column}_1")
            .agg({"overlay_ratio": ["max"]})
            .droplevel(axis=1, level=0)
            .reset_index()
            .rename(columns={f"{id_column}_1": id_column, "max": "percentage_overlap"})
            .round(decimals=2)
        )
        df_overlap_all = df_overlap_ids.merge(df_overlap_max, on=id_column, how="left")
    return gdf.merge(df_overlap_all, how="left").assign(
        overlap_ids=lambda x: x.overlap_ids.fillna(""),
        percentage_overlap_float=lambda x: x.percentage_overlap.astype(float),
        percentage_overlap=lambda x: x.percentage_overlap_float.fillna(""),
    )


# ---- CELL
def is_invalid_polygon_string(polygon_string, pd_row=None, column=None):
    if pd.isna(polygon_string):
        return True
    if len(polygon_string) == 32767:
        return True
    return False


def coordinates_from_vertices(vertices, accuracy_m, accuracy_zero_valid=False):
    coordinates = []
    skip_coordinates_counter = 0
    for vertex in vertices:
        if not vertex.strip():
            skip_coordinates_counter += 1
            continue
        parts = vertex.strip().split(" ")
        accuracy = float(parts[3])
        if accuracy_zero_valid:
            if accuracy > accuracy_m:
                skip_coordinates_counter += 1
                continue
        else:
            if accuracy > accuracy_m or abs(accuracy - 0.0) < 1e-9:
                skip_coordinates_counter += 1
                continue
        lon = float(parts[0])
        lat = float(parts[1])
        coordinates.append((lat, lon))
    return coordinates, skip_coordinates_counter


def geom_from_scto_str(pd_row, column, accuracy_m, accuracy_zero_valid=False):
    polygon_string = pd_row[column]
    if is_invalid_polygon_string(polygon_string, pd_row, column):
        return Polygon()
    vertices = polygon_string.split(";")
    coordinates, skip_coordinates_counter = coordinates_from_vertices(vertices, accuracy_m, accuracy_zero_valid)
    if len(coordinates) < 3 or (len(coordinates) < (skip_coordinates_counter * 4)):
        return Polygon()
    return Polygon(coordinates)


def collect_reasons(row: pd.Series) -> str:
    if row.geometry is None:
        return "Geometry missing"
    if row.geometry.is_empty:
        return "Empty geometry"
    if not row.geometry.is_valid:
        return "Invalid geometry"
    reasons = [
        "Overlapping polygons" if "overlap_ids" in row and row.overlap_ids else "",
        "Duplicate plot id" if row.duplicate_id else "",
        "Boundary not in country" if not row.in_country else "",
        "Plot outside of radius" if not row.in_radius else "",
        "Plot too small" if row.area_m2 < MIN_SUBPLOT_AREA_M2 else "",
        "Plot too big" if row.area_m2 > MAX_SUBPLOT_AREA_M2 else "",
        f"Nr vertices <= {MAX_VERTICES}" if row.nr_vertices_too_small else "",
        "Plot is protruding" if row.protruding_ratio_too_big else "",
    ]
    return ";".join(filter(None, reasons))


def assign_geom_valid(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    gdf["reasons"] = gdf.apply(collect_reasons, axis=1)
    gdf["geom_valid"] = gdf["reasons"].apply(lambda x: len(x) == 0)
    return gdf


# ---- CELL
class GeometryFixer:
    """Fixes invalid subplot polygons (self-intersections, winding order,
    multipolygons, out-of-bound points, etc.) before they are validated."""

    def fix_geometry(self, gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
        gdf["original_vertices"] = gdf.geometry.apply(
            lambda x: len(x.exterior.coords) if x.geom_type == "Polygon" else 0
        )
        gdf["geometry"] = gdf.geometry.apply(remove_duplicate_vertices)
        gdf["geometry"] = gdf.geometry.apply(fix_self_intersecting_square)
        gdf["geometry"] = gdf.geometry.apply(fix_with_orient)
        gdf["geometry"] = gdf.geometry.apply(fix_with_rewind)
        gdf["geometry"] = gdf.geometry.apply(fix_with_zero_buffer)
        gdf["geometry"] = gdf.geometry.apply(fix_with_2d_polygon)
        gdf["geometry"] = gdf["geometry"].apply(
            lambda geom: geom if geom.geom_type not in ["Point", "LineString", "MultiLineString"] else Polygon()
        )
        gdf["geometry"] = gdf.geometry.apply(replace_multipolygons)
        gdf["geometry"] = gdf.geometry.apply(simplify_geometry, tolerance=0.1)
        gdf["geometry"] = gdf.geometry.apply(replace_area_zero)
        gdf["geometry"] = gdf.geometry.apply(replace_none_geometries)
        gdf["geometry"] = gdf.geometry.apply(replace_out_of_bound_geometries)
        gdf["geometry"] = gdf.geometry.apply(replace_invalid)
        return gdf


# ---- CELL
class GeometryValidator:
    """Flags subplots that are too small/big, too distorted, have too few
    vertices, sit outside the expected radius, or overlap another subplot
    in the *same* dataset."""

    def __init__(
        self,
        validate_id: str,
        threshold_length_width: float = LENGTH_WIDTH_RATIO_THRESHOLD,
        threshold_protruding_ratio: float = PROTRUDING_RATIO_THRESHOLD,
        threshold_within_radius: float = WITHIN_RADIUS_THRESHOLD_M,
        min_area_size: float = MIN_SUBPLOT_AREA_M2,
        max_area_size: float = MAX_SUBPLOT_AREA_M2,
        max_vertices: float = MAX_VERTICES,
    ):
        self.validate_id = validate_id
        self.threshold_length_width = threshold_length_width
        self.threshold_protruding_ratio = threshold_protruding_ratio
        self.threshold_within_radius = threshold_within_radius
        self.min_area_size = min_area_size
        self.max_area_size = max_area_size
        self.max_vertices = max_vertices

    def validate_geometry(self, gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
        if "index" in gdf.columns:
            gdf = gdf.drop(columns=["index"])
        if gdf.geometry.is_empty.all():
            return gdf
        gdf = (
            gdf.pipe(self.validate_length_width_ratio)
            .pipe(self.validate_protruding_ratio)
            .assign(in_country=True)
            .assign(duplicate_id=False)
            .pipe(calculate_area, geodisic=True)
            .pipe(self.validate_nr_vertices)
            .pipe(self.validate_within_radius)
            .pipe(
                validate_overlap,
                id_column=self.validate_id,
                min_overlap=0.5,
                buffer=-5,
                filter=self.overlap_filter,
            )
        )
        return gdf

    def validate_length_width_ratio(self, gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
        return gdf.pipe(add_length_width_ratio).assign(
            length_width_ratio_too_big=lambda x: x.length_width_ratio > self.threshold_length_width
        )

    def validate_protruding_ratio(self, gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
        return gdf.pipe(add_protruding_ratio).assign(
            protruding_ratio_too_big=lambda x: x.mrr_ratio > self.threshold_protruding_ratio
        )

    def validate_nr_vertices(self, gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
        return (
            gdf.pipe(number_of_vertices_per_polygon)
            .assign(vertices_dropped=lambda x: x.original_vertices - x.nr_vertices)
            .assign(vertices_valid_percentage=lambda x: 100 * x.nr_vertices / x.original_vertices)
            .assign(nr_vertices_too_small=lambda x: x.nr_vertices <= self.max_vertices)
        )

    def validate_within_radius(self, gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
        gdf["in_radius"] = gdf.geometry.apply(lambda x: self.all_points_in_radius(x, self.threshold_within_radius))
        return gdf

    def overlap_filter(self, x):
        return x[
            (x.in_country)
            & (x.in_radius)
            & (self.min_area_size < x.area_m2)
            & (x.area_m2 < self.max_area_size)
            & (~x.protruding_ratio_too_big)
            & (~x.nr_vertices_too_small)
        ]

    @staticmethod
    def all_points_in_radius(geom: Polygon, radius: float):
        if geom is not None and geom.is_valid:
            geom_utm = geom_to_utm(geom)
            circle = geom_utm.centroid.buffer(radius)
            return circle.covers(geom_utm)
        return None


# ---- CELL
_REPORT_CACHE: dict = {}
_GROUP_CACHE: dict = {}


def clear_cache() -> None:
    """Forget cached geometry reports and vegetation groups (call before checking a new data load)."""
    _REPORT_CACHE.clear()
    _GROUP_CACHE.clear()


def build_subplot_geometry_report(xlsx_path) -> gpd.GeoDataFrame:
    """Cached per source within one run: the checks ask for the same report several times."""
    key = id(xlsx_path)
    if key not in _REPORT_CACHE:
        _REPORT_CACHE[key] = (xlsx_path, _build_subplot_geometry_report(xlsx_path))
    return _REPORT_CACHE[key][1].copy()


def _build_subplot_geometry_report(xlsx_path: str) -> gpd.GeoDataFrame:
    """Reads the subplot sheet (index 1), builds a Polygon per subplot from the `gt_subplot`
    GPS trace (vertices with accuracy > GPS_ACCURACY_M dropped), fixes and validates it.
    Keeps EVERY subplot with all diagnostic columns (reasons, area_m2, ratios, ...)."""
    subplots_df = _sheet(xlsx_path, 1).rename(columns={"KEY": "subplot_id", "PARENT_KEY": "plot_id"})

    subplots_df["geometry"] = subplots_df.apply(
        lambda row: geom_from_scto_str(row, column="gt_subplot", accuracy_m=GPS_ACCURACY_M, accuracy_zero_valid=False),
        axis=1,
    )

    gdf_subplots = gpd.GeoDataFrame(subplots_df, geometry="geometry", crs=CRS_WGS84)
    gdf_subplots = GeometryFixer().fix_geometry(gdf_subplots)

    validator = GeometryValidator(validate_id="subplot_id")
    gdf_subplots = validator.validate_geometry(gdf_subplots)
    gdf_subplots = assign_geom_valid(gdf_subplots)
    return gdf_subplots


def build_subplot_geometries(xlsx_path: str) -> gpd.GeoDataFrame:
    """Geometrically valid subplots only (subplot_id, geometry, area_m2) - used for matching
    and for the area (ha) that basal area is divided by."""
    report = build_subplot_geometry_report(xlsx_path)
    valid = report.loc[report["geom_valid"] == True, ["subplot_id", "geometry", "area_m2"]].copy()
    return valid.reset_index(drop=True)


# ---- CELL
def build_plot_geometry(xlsx_path: str) -> gpd.GeoDataFrame:
    """Reads the "plots" sheet (sheet index 0), builds a Polygon per plot from the
    `gt_plot` GPS trace, and fixes it (self-intersections, winding order, etc.).
    No area/vertex/shape validity rules are applied at plot level - the brief only
    specifies those for subplots - only the fixer, to repair obviously-broken traces."""
    plots_df = _sheet(xlsx_path, 0).rename(columns={"KEY": "plot_id"})
    plots_df["geometry"] = plots_df.apply(
        lambda row: geom_from_scto_str(row, column="gt_plot", accuracy_m=GPS_ACCURACY_M, accuracy_zero_valid=False),
        axis=1,
    )
    gdf = gpd.GeoDataFrame(plots_df, geometry="geometry", crs=CRS_WGS84)
    gdf = GeometryFixer().fix_geometry(gdf)
    gdf = gdf[~gdf.geometry.is_empty].copy()
    gdf = calculate_area(gdf, geodisic=True)
    return gdf[["plot_id", "geometry", "area_m2"]].reset_index(drop=True)


# ---- CELL
def build_geometry_check(gt_path: str) -> dict:
    """Validity check over the WHOLE GT collection (not only DQ-checked plots).

    Subplot valid = geometry valid (area/shape/GPS/overlap rules) AND content valid
    (<= MAX_OTHER_WITHOUT_NAME 'other' species without a name).

    Plot valid = at least PLOT_MIN_VALID_SHARE of its measured subplots are valid, and at least
    PLOT_MIN_VALID_SUBPLOTS valid subplots. Measured subplots = all subplots recorded in the plot.

    Returns plot_summary (one row per plot), subplot_detail (one row per subplot) and
    case_summary (one row: the contract's case thresholds)."""
    plots_df = _sheet(gt_path, 0).rename(columns={"KEY": "plot_id"})
    subplot_report = build_subplot_geometry_report(gt_path)

    content = build_subplot_content_check(gt_path).rename(columns={"SUBPLOT_KEY": "subplot_id"})
    subplot_report = subplot_report.merge(
        content[["subplot_id", "n_other_without_name", "n_trees", "content_valid", "content_reasons"]],
        on="subplot_id",
        how="left",
    )
    subplot_report["content_valid"] = subplot_report["content_valid"].fillna(True).astype(bool)
    subplot_report["subplot_valid"] = (
        subplot_report["geom_valid"].fillna(False).astype(bool) & subplot_report["content_valid"]
    )

    detail_cols = [
        "plot_id",
        "subplot_id",
        "subplot_valid",
        "geom_valid",
        "reasons",
        "content_valid",
        "content_reasons",
        "n_other_without_name",
        "n_trees",
        "area_m2",
        "nr_vertices",
        "length_width_ratio",
        "length_width_ratio_too_big",
        "mrr_ratio",
        "protruding_ratio_too_big",
        "in_radius",
        "overlap_ids",
    ]
    detail_cols = [c for c in detail_cols if c in subplot_report.columns]
    subplot_detail = (
        subplot_report[detail_cols]
        .rename(columns={"mrr_ratio": "protruding_ratio", "reasons": "geometry_reasons"})
        .merge(plots_df[["plot_id", "enumerator_name"]], on="plot_id", how="left")
    )
    subplot_detail = subplot_detail[
        ["plot_id", "enumerator_name"] + [c for c in subplot_detail.columns if c not in ("plot_id", "enumerator_name")]
    ]

    n_total = subplot_report.groupby("plot_id").size().rename("n_subplots_total")
    n_valid = subplot_report[subplot_report["subplot_valid"]].groupby("plot_id").size().rename("n_subplots_valid")

    plot_summary = (
        plots_df[["plot_id", "enumerator_name", "SubmissionDate", "measured_subplots"]]
        .merge(n_total, on="plot_id", how="left")
        .merge(n_valid, on="plot_id", how="left")
    )
    plot_summary["n_subplots_total"] = plot_summary["n_subplots_total"].fillna(0).astype(int)
    plot_summary["n_subplots_valid"] = plot_summary["n_subplots_valid"].fillna(0).astype(int)
    plot_summary["n_subplots_invalid"] = plot_summary["n_subplots_total"] - plot_summary["n_subplots_valid"]

    # measured subplots = every subplot recorded in the plot. The enumerator's own count
    # (measured_subplots) is kept for reference but is not used: it can be lower than the
    # subplots actually in the data, which would hide invalid subplots.
    plot_summary["measured_subplots_reported"] = plot_summary["measured_subplots"]
    plot_summary["measured_subplots"] = plot_summary["n_subplots_total"]
    measured = plot_summary["measured_subplots"].astype(float)
    plot_summary["pct_valid_of_measured"] = np.where(
        measured > 0, (plot_summary["n_subplots_valid"] / measured * 100).clip(upper=100).round(1), np.nan
    )
    plot_summary["plot_valid"] = (plot_summary["n_subplots_valid"] >= PLOT_MIN_VALID_SHARE * measured) & (
        plot_summary["n_subplots_valid"] >= PLOT_MIN_VALID_SUBPLOTS
    )
    plot_summary["matches_measured_subplots"] = plot_summary["n_subplots_valid"] == plot_summary["measured_subplots"]

    n_plots = len(plot_summary)
    n_plots_valid = int(plot_summary["plot_valid"].sum())
    n_sub_measured = int(measured.sum())
    n_sub_valid = int(np.minimum(plot_summary["n_subplots_valid"], measured).sum())
    share_plots = n_plots_valid / n_plots if n_plots else np.nan
    share_subplots = n_sub_valid / n_sub_measured if n_sub_measured else np.nan
    case_summary = pd.DataFrame(
        [
            {
                "n_plots": n_plots,
                "n_plots_valid": n_plots_valid,
                "pct_plots_valid": pct(share_plots),
                "plots_threshold_pct": CASE_MIN_VALID_PLOTS_SHARE * 100,
                "n_subplots_measured": n_sub_measured,
                "n_subplots_valid": n_sub_valid,
                "pct_subplots_valid": pct(share_subplots),
                "subplots_threshold_pct": CASE_MIN_VALID_SUBPLOTS_SHARE * 100,
                "case_pass": bool(
                    share_plots >= CASE_MIN_VALID_PLOTS_SHARE and share_subplots >= CASE_MIN_VALID_SUBPLOTS_SHARE
                ),
            }
        ]
    )

    return {"plot_summary": plot_summary, "subplot_detail": subplot_detail, "case_summary": case_summary}


# ---- CELL
def match_geometries(
    gdf_dq: gpd.GeoDataFrame,
    gdf_gt: gpd.GeoDataFrame,
    id_col_dq: str,
    id_col_gt: str,
    min_overlap: float,
    max_centroid_dist_m: Optional[float] = None,
) -> pd.DataFrame:
    """Matches each DQ polygon to the GT polygon it overlaps most with, keeping the
    match only if (overlap area / area of the SMALLER of the two polygons) exceeds
    `min_overlap`, and - when given - the two polygons\' centroids are no more than
    `max_centroid_dist_m` apart. Enforces a 1:1 match on both sides."""
    df1 = gdf_dq.rename(columns={id_col_dq: "id_DQ"})[["id_DQ", "geometry"]].copy()
    df2 = gdf_gt.rename(columns={id_col_gt: "id_GT"})[["id_GT", "geometry"]].copy()

    if df1.crs and df2.crs and df1.crs != df2.crs:
        df2 = df2.to_crs(df1.crs)

    candidates = gpd.sjoin(df1, df2, how="inner", predicate="intersects")
    candidates = candidates.rename(columns={"geometry": "geometry_left"})
    candidates["geometry_right"] = df2.loc[candidates.index_right, "geometry"].values
    candidates = candidates[candidates.geometry_left.notna() & candidates.geometry_right.notna()].copy()
    candidates["geometry_left"] = candidates["geometry_left"].buffer(0)
    candidates["geometry_right"] = candidates["geometry_right"].buffer(0)

    candidates["intersection"] = candidates.geometry_left.intersection(candidates.geometry_right)
    candidates = candidates[~candidates["intersection"].is_empty & candidates["intersection"].notna()].copy()

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        candidates["area_intersection"] = candidates["intersection"].area
        candidates["area_left"] = candidates.geometry_left.area
        candidates["area_right"] = candidates.geometry_right.area

    candidates["min_area"] = candidates[["area_left", "area_right"]].min(axis=1)
    candidates["overlap_ratio"] = np.where(
        candidates["min_area"] > 0, candidates["area_intersection"] / candidates["min_area"], 0.0
    )

    # centroid distance is always computed (also reported for plots); it is only used as a
    # matching condition when max_centroid_dist_m is given
    if len(candidates):
        geod = Geod(ellps="WGS84")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            left_centroids = df1.set_index("id_DQ").geometry.centroid
            right_centroids = df2.set_index("id_GT").geometry.centroid

        def centroid_dist(row):
            c1 = left_centroids[row["id_DQ"]]
            c2 = right_centroids[row["id_GT"]]
            return geod.inv(c1.x, c1.y, c2.x, c2.y)[2]

        candidates["centroid_dist_m"] = candidates.apply(centroid_dist, axis=1)
    else:
        candidates["centroid_dist_m"] = np.nan

    ok = candidates["overlap_ratio"] > min_overlap
    if max_centroid_dist_m is not None:
        ok &= candidates["centroid_dist_m"] <= max_centroid_dist_m
    matched = candidates.loc[ok].copy()

    # keep each DQ\'s single best GT match, then each GT\'s single best remaining DQ match
    matched = matched.sort_values("overlap_ratio", ascending=False).drop_duplicates(subset="id_DQ", keep="first")
    matched = matched.sort_values("overlap_ratio", ascending=False).drop_duplicates(subset="id_GT", keep="first")

    return matched[["id_DQ", "id_GT", "overlap_ratio", "centroid_dist_m"]].reset_index(drop=True)


# ---- CELL
SPECIES_COLUMNS = [
    "woody_species",
    "non_woody_species",
    "banana_species",
    "bamboo_species",
    "palm_species",
    "living_fences_species",
]


def _col(df: pd.DataFrame, name: str) -> pd.Series:
    """Column as string Series, or an all-missing Series when the column does not exist."""
    if name in df.columns:
        return df[name].astype("string")
    return pd.Series(pd.NA, index=df.index, dtype="string")


def get_species_detail(vegetation_df: pd.DataFrame) -> pd.DataFrame:
    """Adds to a copy of vegetation_df:
    - species_name: the scientific name picked, or the text written in other_species
    - species_key: what species are matched on = the exact scientific name (NOT the genus),
      lower-cased with spaces turned into underscores, so "Theobroma cacao" == "theobroma_cacao";
      for an "other" pick, the written name normalised the same way
    - species_is_other / other_has_name: for the "other without a name" validity rule
    - species_is_countable_tree: above 1.3 m and not a % coverage estimate
    """
    cols = [c for c in SPECIES_COLUMNS if c in vegetation_df.columns]
    picked = (
        vegetation_df[cols].bfill(axis=1).iloc[:, 0].astype("string")
        if cols
        else pd.Series(pd.NA, index=vegetation_df.index, dtype="string")
    )
    is_other = picked.str.strip().str.lower().eq("other").fillna(False)
    other_text = _col(vegetation_df, "other_species").str.strip()
    other_has_name = other_text.notna() & other_text.ne("")

    species_name = picked.str.strip().where(~is_other, other_text)
    species_key = species_name.str.lower().str.replace(r"[\s_]+", "_", regex=True).str.strip("_")

    is_above_1_3m = _col(vegetation_df, "vegetation_type_height").eq("yes_above_1.3").fillna(False)
    is_coverage_entry = _col(vegetation_df, "vegetation_type_woody").eq("nonwoody_coverage").fillna(False)
    if "coverage_vegetation" in vegetation_df.columns:
        is_coverage_entry = is_coverage_entry | vegetation_df["coverage_vegetation"].notna()

    out = vegetation_df.copy()
    out["species_name"] = species_name
    out["species_key"] = species_key
    out["species_is_other"] = is_other
    out["other_has_name"] = other_has_name
    out["species_is_countable_tree"] = is_above_1_3m & ~is_coverage_entry
    return out


def _read_vegetation(xlsx_path: str) -> pd.DataFrame:
    veg = _sheet(xlsx_path, 2).rename(columns={"PARENT_KEY": "SUBPLOT_KEY", "KEY": "VEGETATION_KEY"})
    return get_species_detail(veg)


def _is_excluded(species_key: pd.Series) -> pd.Series:
    excluded = {s.strip().lower().replace(" ", "_") for s in EXCLUDED_SPECIES}
    return species_key.isin(excluded)


def build_subplot_content_check(xlsx_path: str) -> pd.DataFrame:
    """Content validity per subplot: number of 'other' species entries without a written name,
    and number of trees (above 1.3 m, reported but not checked). Invalid when
    > MAX_OTHER_WITHOUT_NAME."""
    subplot_df = _sheet(xlsx_path, 1).rename(columns={"PARENT_KEY": "PLOT_KEY", "KEY": "SUBPLOT_KEY"})
    veg = _read_vegetation(xlsx_path)
    veg["other_without_name"] = veg["species_is_other"] & ~veg["other_has_name"]
    trees = veg[veg["species_is_countable_tree"]]

    n_other = veg.groupby("SUBPLOT_KEY")["other_without_name"].sum().rename("n_other_without_name")
    n_trees = trees.groupby("SUBPLOT_KEY")["vegetation_type_number"].sum().rename("n_trees")

    out = (
        subplot_df[["SUBPLOT_KEY", "PLOT_KEY"]]
        .merge(n_other, on="SUBPLOT_KEY", how="left")
        .merge(n_trees, on="SUBPLOT_KEY", how="left")
    )
    out[["n_other_without_name", "n_trees"]] = out[["n_other_without_name", "n_trees"]].fillna(0)
    # .astype(bool): older pandas returns an object-dtype mask here, which np.select rejects
    too_many_other = (pd.to_numeric(out["n_other_without_name"]) > MAX_OTHER_WITHOUT_NAME).astype(bool)
    out["content_reasons"] = np.select(
        [too_many_other.to_numpy()],
        [f"> {MAX_OTHER_WITHOUT_NAME} 'other' without name"],
        default="",
    )
    out["content_valid"] = ~too_many_other
    return out


def build_group_measurements(xlsx_path) -> pd.DataFrame:
    """Cached per vegetation, measurement and circumference sheet within one run (the comparison
    asks for the same groups more than once). See _build_group_measurements."""
    key = tuple(id(xlsx_path[i]) for i in (2, 3, 4))
    if key not in _GROUP_CACHE:
        _GROUP_CACHE[key] = ([xlsx_path[i] for i in (2, 3, 4)], _build_group_measurements(xlsx_path))
    return _GROUP_CACHE[key][1].copy()


def _build_group_measurements(xlsx_path: str) -> pd.DataFrame:
    """One row per vegetation group (species group in a subplot) with:
    - n_trees: trees in the group (vegetation_type_number)
    - median_ba_tree_m2: median basal area of the MEASURED trees
    - group_ba_m2 = median_ba_tree_m2 x n_trees  -> the measured trees represent the whole group
    - mean_height_m: mean height of the measured trees

    Circumferences are converted to diameters in cm. For each measured tree, Equation 1
    estimates a multi-stem diameter as sqrt(sum of squares) of its measured stems.
    Breast-height measurements take precedence; when only 10 cm diameters are available,
    Equation 3 converts the estimated 10 cm diameter to DBH. Negative DBH estimates are set
    to 0 and counted. Basal area is pi x DBH^2 / 4 in m2. Groups without any measured stem
    get group_ba_m2 = NaN (reported as trees_without_ba)."""
    veg = _read_vegetation(xlsx_path)
    meas = _sheet(xlsx_path, 3).rename(columns={"PARENT_KEY": "VEGETATION_KEY", "KEY": "MEASUREMENT_KEY"})
    circ = _sheet(xlsx_path, 4).rename(columns={"PARENT_KEY": "MEASUREMENT_KEY", "KEY": "CIRCUMFERENCE_KEY"})

    circumference_bh = (
        pd.to_numeric(circ.get("circumference_bh"), errors="coerce")
        if "circumference_bh" in circ
        else pd.Series(np.nan, index=circ.index)
    )
    circumference_10cm = (
        pd.to_numeric(circ.get("circumference_10cm"), errors="coerce")
        if "circumference_10cm" in circ
        else pd.Series(np.nan, index=circ.index)
    )
    circ["diameter_bh_cm"] = circumference_bh / math.pi
    circ["diameter_10cm_cm"] = circumference_10cm / math.pi

    def multi_stem_diameter(diameters: pd.Series) -> float:
        stems = diameters.dropna().tolist()
        return math.sqrt(sum(d**2 for d in stems)) if stems else np.nan

    per_tree = circ.groupby("MEASUREMENT_KEY").agg(
        n_stems_bh=("diameter_bh_cm", "count"),
        n_stems_10cm=("diameter_10cm_cm", "count"),
    )
    per_tree["dbh_cm"] = circ.groupby("MEASUREMENT_KEY")["diameter_bh_cm"].apply(multi_stem_diameter)
    uses_10cm = per_tree["n_stems_bh"].eq(0) & per_tree["n_stems_10cm"].gt(0)
    d10_equivalent_cm = circ.groupby("MEASUREMENT_KEY")["diameter_10cm_cm"].apply(multi_stem_diameter)
    dbh_from_10cm = d10_equivalent_cm / D10_TO_DBH_DIVISOR - D10_TO_DBH_INTERCEPT
    per_tree.loc[uses_10cm, "dbh_cm"] = dbh_from_10cm.loc[uses_10cm].clip(lower=0)
    per_tree["n_trees_from_10cm"] = uses_10cm.astype(int)
    per_tree["n_trees_eq3_negative"] = (uses_10cm & dbh_from_10cm.lt(0)).astype(int)
    per_tree["basal_area_m2"] = math.pi * (per_tree["dbh_cm"] / 100) ** 2 / 4
    height_col = "tree_height_m" if "tree_height_m" in meas.columns else None
    trees = meas[["MEASUREMENT_KEY", "VEGETATION_KEY"] + ([height_col] if height_col else [])].merge(
        per_tree[["basal_area_m2", "n_trees_from_10cm", "n_trees_eq3_negative"]], on="MEASUREMENT_KEY", how="left"
    )
    if height_col is None:
        trees["tree_height_m"] = np.nan

    groups = (
        trees.groupby("VEGETATION_KEY")
        .agg(
            n_trees_measured=("MEASUREMENT_KEY", "size"),
            n_trees_with_ba=("basal_area_m2", "count"),
            median_ba_tree_m2=("basal_area_m2", "median"),
            mean_height_m=("tree_height_m", "mean"),
            n_trees_from_10cm=("n_trees_from_10cm", "sum"),
            n_trees_eq3_negative=("n_trees_eq3_negative", "sum"),
        )
        .reset_index()
    )

    out = veg[
        ["VEGETATION_KEY", "SUBPLOT_KEY", "species_key", "species_is_countable_tree", "vegetation_type_number"]
    ].merge(groups, on="VEGETATION_KEY", how="left")
    out["n_trees"] = pd.to_numeric(out["vegetation_type_number"], errors="coerce").fillna(0)
    out["group_ba_m2"] = out["median_ba_tree_m2"] * out["n_trees"]
    for c in ["n_trees_measured", "n_trees_with_ba", "n_trees_from_10cm", "n_trees_eq3_negative"]:
        out[c] = out[c].fillna(0).astype(int)

    out = out[out["species_is_countable_tree"] & ~_is_excluded(out["species_key"])]
    return out.drop(columns=["vegetation_type_number"]).reset_index(drop=True)


# ---- CELL
def load_plot_metadata(xlsx_path: str) -> pd.DataFrame:
    """One row per plot: enumerator, collection date (from starttime; SubmissionDate if missing),
    submission date, duration in hours and the enumerator's running plot number.
    Plots are ordered by COLLECTION date (submission date only breaks ties), so a late upload
    does not move a plot into a later batch."""
    plots_df = _sheet(xlsx_path, 0).rename(columns={"KEY": "plot_id"})
    plots_df["SubmissionDate"] = pd.to_datetime(plots_df["SubmissionDate"])
    start = pd.to_datetime(plots_df["starttime"]) if "starttime" in plots_df.columns else plots_df["SubmissionDate"]
    plots_df["collection_start"] = start.fillna(plots_df["SubmissionDate"])
    plots_df["collection_date"] = plots_df["collection_start"].dt.normalize()
    plots_df["duration_hours"] = plots_df["duration"] / 3600
    plots_df = plots_df.sort_values(["collection_start", "SubmissionDate"])
    plots_df["enumerator_plot_number"] = plots_df.groupby("enumerator_name").cumcount() + 1
    return plots_df[
        [
            "plot_id",
            "enumerator_name",
            "collection_start",
            "collection_date",
            "SubmissionDate",
            "duration_hours",
            "enumerator_plot_number",
        ]
    ]


# ---- CELL
def _valid_subplot_geometries(xlsx_path: str) -> gpd.GeoDataFrame:
    """Subplots that are valid on geometry AND content (see build_subplot_content_check)."""
    geoms = build_subplot_geometries(xlsx_path)
    content = build_subplot_content_check(xlsx_path)
    ok = set(content.loc[content["content_valid"], "SUBPLOT_KEY"])
    return geoms[geoms["subplot_id"].isin(ok)].reset_index(drop=True)


def _weighted_mean_height(groups: pd.DataFrame) -> float:
    g = groups[groups["mean_height_m"].notna() & (groups["n_trees"] > 0)]
    return (g["mean_height_m"] * g["n_trees"]).sum() / g["n_trees"].sum() if len(g) else np.nan


def _dominant_species(sp_count: pd.Series) -> set:
    """All species that share the highest tree count (more than one when there is a tie)."""
    if not len(sp_count):
        return set()
    return set(sp_count[sp_count == sp_count.max()].index)


def _basal_area_reason(ba_gt, ba_dq, ba_dev, area_gt_ha, area_dq_ha, no_stems_gt, no_stems_dq):
    """Readable fail reason for criterion 3 (also when basal area cannot be calculated)."""
    if pd.notna(ba_gt) and pd.notna(ba_dq):
        if ba_gt == 0 and ba_dq == 0:
            return "basal area is 0 in both GT and DQ"
        return f"basal area {ba_gt:.2f} vs {ba_dq:.2f} m2/ha ({pct(ba_dev)}%)"
    missing = []
    for side, value, area, no_stems in (("GT", ba_gt, area_gt_ha, no_stems_gt), ("DQ", ba_dq, area_dq_ha, no_stems_dq)):
        if pd.isna(value):
            if not area > 0:
                missing.append(f"no matched subplots in {side}")
            elif no_stems:
                missing.append(f"no stems measured in {side}")
            else:
                missing.append(f"not calculable in {side}")
    return "basal area: " + " and ".join(missing)


def _data_issues(side: str, groups: pd.DataFrame, n_other_without_name: int) -> list:
    """Input-data issues of one side (GT or DQ). Reported for information; they do not change the
    result by themselves (they may cause a criterion to fail)."""
    issues = []
    n_no_ba = groups.loc[groups["n_trees_with_ba"] == 0, "n_trees"].sum()
    if groups["n_trees"].sum() > 0 and groups["n_trees_with_ba"].sum() == 0:
        issues.append(f"{side}: no stems measured in the plot")
    elif n_no_ba > 0:
        issues.append(f"{side}: {n_no_ba:.0f} trees in groups without stem measurements")
    if n_other_without_name > 0:
        issues.append(f"{side}: {n_other_without_name:.0f} 'other' species without a name")
    n_10cm = int(groups["n_trees_from_10cm"].sum())
    if n_10cm > 0:
        issues.append(f"{side}: {n_10cm} trees estimated from 10 cm diameter")
    n_neg = int(groups["n_trees_eq3_negative"].sum())
    if n_neg > 0:
        issues.append(f"{side}: {n_neg} trees with negative DBH estimate (set to 0)")
    return issues


# pass/fail columns kept as TRUE/FALSE/blank dtype (object) rather than being coerced to 1.0/0.0
CRITERIA_PASS_COLS = [
    "subplot_match_pass",
    "tree_count_pass",
    "species_composition_pass",
    "basal_area_pass",
    "species_level_pass",
    "overall_pass",
]


def compare_quality(gt_path: str, dq_path: str) -> dict:
    print("Building & validating GT / DQ subplot geometries...")
    gdf_subplots_gt = _valid_subplot_geometries(gt_path)
    gdf_subplots_dq = _valid_subplot_geometries(dq_path)
    print(f"  {len(gdf_subplots_gt)} valid GT subplots, {len(gdf_subplots_dq)} valid DQ subplots")

    gdf_plots_gt = build_plot_geometry(gt_path)
    gdf_plots_dq = build_plot_geometry(dq_path)

    subplot_matches = match_geometries(
        gdf_subplots_dq,
        gdf_subplots_gt,
        "subplot_id",
        "subplot_id",
        min_overlap=SUBPLOT_MIN_OVERLAP_MATCH,
        max_centroid_dist_m=SUBPLOT_MAX_CENTROID_DIST_M,
    ).rename(columns={"id_DQ": "subplot_id_DQ", "id_GT": "subplot_id_GT"})
    plot_matches = match_geometries(
        gdf_plots_dq,
        gdf_plots_gt,
        "plot_id",
        "plot_id",
        min_overlap=PLOT_MIN_OVERLAP,
        max_centroid_dist_m=None,
    ).rename(columns={"id_DQ": "plot_id_DQ", "id_GT": "plot_id_GT"})
    print(f"  {len(subplot_matches)} matched subplot pairs, {len(plot_matches)} matched plot pairs")

    def subplot_to_plot(path):
        return (
            _sheet(path, 1)
            .rename(columns={"PARENT_KEY": "PLOT_KEY", "KEY": "SUBPLOT_KEY"})[["SUBPLOT_KEY", "PLOT_KEY"]]
            .drop_duplicates()
        )

    sp2p_gt = subplot_to_plot(gt_path)
    area_gt = gdf_subplots_gt.set_index("subplot_id")["area_m2"]
    area_dq = gdf_subplots_dq.set_index("subplot_id")["area_m2"]
    valid_gt = set(gdf_subplots_gt["subplot_id"])
    other_gt = build_subplot_content_check(gt_path).set_index("SUBPLOT_KEY")["n_other_without_name"]
    other_dq = build_subplot_content_check(dq_path).set_index("SUBPLOT_KEY")["n_other_without_name"]

    print("Building vegetation groups (trees >= 1.3 m, basal area scaled to group size)...")
    groups_gt = build_group_measurements(gt_path)
    groups_dq = build_group_measurements(dq_path)
    meta_gt = load_plot_metadata(gt_path).set_index("plot_id")
    meta_dq = load_plot_metadata(dq_path).set_index("plot_id")

    plot_rows, species_rows = [], []

    for _, prow in plot_matches.iterrows():
        pid_gt, pid_dq = prow["plot_id_GT"], prow["plot_id_DQ"]

        # --- subplots used: valid GT subplots of this plot and their matched DQ subplots ---
        valid_this_gt = set(sp2p_gt.loc[sp2p_gt["PLOT_KEY"] == pid_gt, "SUBPLOT_KEY"]) & valid_gt
        pairs = subplot_matches[subplot_matches["subplot_id_GT"].isin(valid_this_gt)]
        used_gt, used_dq = set(pairs["subplot_id_GT"]), set(pairs["subplot_id_DQ"])
        n_valid, n_matched = len(valid_this_gt), len(used_gt)
        area_gt_ha = area_gt.reindex(list(used_gt)).sum() / 10000
        area_dq_ha = area_dq.reindex(list(used_dq)).sum() / 10000

        # --- subplot matching: enough of the valid GT subplots must have a matched DQ subplot ---
        matched_share = n_matched / n_valid if n_valid else np.nan
        match_pass = bool(pd.notna(matched_share) and matched_share >= SUBPLOT_MIN_MATCHED_SHARE)

        g_gt = groups_gt[groups_gt["SUBPLOT_KEY"].isin(used_gt)]
        g_dq = groups_dq[groups_dq["SUBPLOT_KEY"].isin(used_dq)]

        # --- criterion 1: tree count ---
        count_gt, count_dq = g_gt["n_trees"].sum(), g_dq["n_trees"].sum()
        count_dev, count_pass = within_tolerance(count_gt, count_dq, TREE_COUNT_MAX_DEV, TREE_COUNT_ABS_TOL)

        # --- criterion 2: species composition (exact scientific name) ---
        sp_count_gt = g_gt.groupby("species_key")["n_trees"].sum()
        sp_count_dq = g_dq.groupby("species_key")["n_trees"].sum()
        sp_set_gt = set(sp_count_gt.index)
        share_found = len(sp_set_gt & set(sp_count_dq.index)) / len(sp_set_gt) if sp_set_gt else np.nan
        # dominant species: on a tie, every tied species is dominant; the check passes when any
        # dominant species of GT is also a dominant species of DQ
        dom_set_gt, dom_set_dq = _dominant_species(sp_count_gt), _dominant_species(sp_count_dq)
        dom_gt = " / ".join(sorted(dom_set_gt)) or None
        dom_dq = " / ".join(sorted(dom_set_dq)) or None
        dom_match = bool(dom_set_gt & dom_set_dq)
        species_pass = bool(pd.notna(share_found) and share_found >= SPECIES_MIN_OVERLAP and dom_match)

        # --- criterion 3: basal area per ha of the subplot area actually used ---
        ba_gt_ha = g_gt["group_ba_m2"].sum(min_count=1) / area_gt_ha if area_gt_ha > 0 else np.nan
        ba_dq_ha = g_dq["group_ba_m2"].sum(min_count=1) / area_dq_ha if area_dq_ha > 0 else np.nan
        ba_dev, ba_pass = within_tolerance(ba_gt_ha, ba_dq_ha, BASAL_AREA_MAX_DEV, BASAL_AREA_ABS_TOL_M2_HA)
        if pd.notna(ba_gt_ha) and pd.notna(ba_dq_ha) and ba_gt_ha == 0 and ba_dq_ha == 0:
            ba_pass = False
        no_stems_gt = g_gt["n_trees"].sum() > 0 and g_gt["n_trees_with_ba"].sum() == 0
        no_stems_dq = g_dq["n_trees"].sum() > 0 and g_dq["n_trees_with_ba"].sum() == 0

        # --- criterion 4: species level ---
        # 4a: species with >= SPECIES_MIN_TREES_FOR_BA GT trees -> basal area per ha
        # 4b: other species (also species only in DQ) -> tree count within SPECIES_COUNT_TOLERANCE
        # passes when >= SPECIES_LEVEL_MIN_PASS_SHARE of species pass AND every 4a species passes
        ba_sp_gt = (
            g_gt.groupby("species_key")["group_ba_m2"].sum(min_count=1) / area_gt_ha
            if area_gt_ha > 0
            else pd.Series(dtype=float)
        )
        ba_sp_dq = (
            g_dq.groupby("species_key")["group_ba_m2"].sum(min_count=1) / area_dq_ha
            if area_dq_ha > 0
            else pd.Series(dtype=float)
        )
        plot_species_rows = []
        for sp in sorted(s for s in sp_set_gt | set(sp_count_dq.index) if pd.notna(s)):
            n_gt, n_dq = sp_count_gt.get(sp, 0), sp_count_dq.get(sp, 0)
            if n_gt >= SPECIES_MIN_TREES_FOR_BA:
                b_gt, b_dq = ba_sp_gt.get(sp, 0.0), ba_sp_dq.get(sp, 0.0)
                dev, ok = within_tolerance(b_gt, b_dq, SPECIES_BA_MAX_DEV, SPECIES_BA_ABS_TOL_M2_HA)
                if pd.notna(b_gt) and pd.notna(b_dq) and b_gt == 0 and b_dq == 0:
                    ok = False
                row = {
                    "criterion": "basal_area",
                    "basal_area_GT_m2_ha": round(b_gt, 3) if pd.notna(b_gt) else None,
                    "basal_area_DQ_m2_ha": round(b_dq, 3) if pd.notna(b_dq) else None,
                    "pct_dev": pct(dev),
                }
            else:
                ok = abs(n_dq - n_gt) <= SPECIES_COUNT_TOLERANCE
                row = {
                    "criterion": "tree_count",
                    "basal_area_GT_m2_ha": None,
                    "basal_area_DQ_m2_ha": None,
                    "pct_dev": None,
                }
            plot_species_rows.append(
                {
                    "plot_id_GT": pid_gt,
                    "plot_id_DQ": pid_dq,
                    "species": sp,
                    "n_trees_GT": n_gt,
                    "n_trees_DQ": n_dq,
                    **row,
                    "pass": bool(ok),
                }
            )
        n_species = len(plot_species_rows)
        n_species_passed = sum(r["pass"] for r in plot_species_rows)
        big_species = [r for r in plot_species_rows if r["criterion"] == "basal_area"]
        n_big_failed = sum(not r["pass"] for r in big_species)
        species_pass_share = n_species_passed / n_species if n_species else np.nan
        species_level_pass = bool(
            n_species and species_pass_share >= SPECIES_LEVEL_MIN_PASS_SHARE and n_big_failed == 0
        )

        # --- height (monitoring) ---
        h_gt, h_dq = _weighted_mean_height(g_gt), _weighted_mean_height(g_dq)
        h_dev, h_pass = within_tolerance(h_gt, h_dq, HEIGHT_MAX_DEV, HEIGHT_ABS_TOL_M)

        # --- timing ---
        m_gt = meta_gt.loc[pid_gt] if pid_gt in meta_gt.index else None
        m_dq = meta_dq.loc[pid_dq] if pid_dq in meta_dq.index else None
        if m_gt is not None and m_dq is not None:
            days = (m_dq["collection_date"] - m_gt["collection_date"]).days
            timing_pass = DQ_MIN_DAYS_AFTER_GT <= days <= DQ_MAX_DAYS_AFTER_GT
        else:
            days, timing_pass = None, False

        # --- overall ---
        checks = {
            "subplot matching": match_pass,
            "tree count": count_pass,
            "species composition": species_pass,
            "basal area": ba_pass,
        }
        if INCLUDE_SPECIES_LEVEL_IN_OVERALL:
            checks["species level"] = species_level_pass
        if INCLUDE_HEIGHT_IN_OVERALL:
            checks["height"] = h_pass
        overall_pass = all(checks.values())

        reasons = []
        if not match_pass:
            reasons.append(
                f"only {n_matched} of {n_valid} valid GT subplots matched to DQ (min {SUBPLOT_MIN_MATCHED_SHARE:.0%})"
            )
        if not count_pass:
            reasons.append(f"tree count {count_gt:.0f} vs {count_dq:.0f} ({pct(count_dev)}%)")
        if not species_pass:
            parts = []
            if not (pd.notna(share_found) and share_found >= SPECIES_MIN_OVERLAP):
                parts.append(f"{pct(share_found)}% of GT species found in DQ")
            if not dom_match:
                parts.append(f"dominant species {dom_gt} vs {dom_dq}")
            reasons.append("species composition: " + ", ".join(parts))
        if not ba_pass:
            reasons.append(
                _basal_area_reason(ba_gt_ha, ba_dq_ha, ba_dev, area_gt_ha, area_dq_ha, no_stems_gt, no_stems_dq)
            )
        if INCLUDE_SPECIES_LEVEL_IN_OVERALL and not species_level_pass:
            txt = f"species level: {n_species_passed} of {n_species} species pass ({pct(species_pass_share)}%)"
            if n_big_failed:
                txt += f", {n_big_failed} species with >= {SPECIES_MIN_TREES_FOR_BA} GT trees outside basal-area limits"
            reasons.append(txt)
        if INCLUDE_HEIGHT_IN_OVERALL and not h_pass:
            reasons.append(f"height {h_gt:.1f} vs {h_dq:.1f} m")

        data_issues = _data_issues("GT", g_gt, other_gt.reindex(list(used_gt)).fillna(0).sum()) + _data_issues(
            "DQ", g_dq, other_dq.reindex(list(used_dq)).fillna(0).sum()
        )

        result = "pass" if overall_pass else "fail"

        row = {
            "plot_id_GT": pid_gt,
            "plot_id_DQ": pid_dq,
            "result": result,
            "fail_reason": "; ".join(reasons),
            "data_issues": "; ".join(data_issues),
            "enumerator_GT": m_gt["enumerator_name"] if m_gt is not None else None,
            "collection_date_GT": m_gt["collection_date"] if m_gt is not None else pd.NaT,
            "duration_hours_GT": round(m_gt["duration_hours"], 2) if m_gt is not None else None,
            "enumerator_DQ": m_dq["enumerator_name"] if m_dq is not None else None,
            "collection_date_DQ": m_dq["collection_date"] if m_dq is not None else pd.NaT,
            "duration_hours_DQ": round(m_dq["duration_hours"], 2) if m_dq is not None else None,
            "days_GT_to_DQ": days,
            "timing_pass": timing_pass,
            "n_subplots_valid_GT": n_valid,
            "n_subplots_matched": n_matched,
            "n_subplots_unmatched": n_valid - n_matched,
            "pct_subplots_matched": pct(matched_share),
            "subplot_match_pass": match_pass,
            "area_used_GT_ha": round(area_gt_ha, 3),
            "area_used_DQ_ha": round(area_dq_ha, 3),
            "tree_count_GT": count_gt,
            "tree_count_DQ": count_dq,
            "tree_count_pct_dev": pct(count_dev),
            "tree_count_pass": count_pass,
            "species_pct_found": pct(share_found),
            "dominant_species_GT": dom_gt,
            "dominant_species_DQ": dom_dq,
            "dominant_species_match": dom_match,
            "species_composition_pass": species_pass,
            "basal_area_GT_m2_ha": round(ba_gt_ha, 2) if pd.notna(ba_gt_ha) else None,
            "basal_area_DQ_m2_ha": round(ba_dq_ha, 2) if pd.notna(ba_dq_ha) else None,
            "basal_area_pct_dev": pct(ba_dev),
            "basal_area_pass": ba_pass,
            "n_species": n_species,
            "n_species_passed": n_species_passed,
            "pct_species_passed": pct(species_pass_share),
            "n_species_4a_failed": n_big_failed,
            "species_level_pass": species_level_pass,
            "trees_without_ba_GT": g_gt.loc[g_gt["n_trees_with_ba"] == 0, "n_trees"].sum(),
            "trees_without_ba_DQ": g_dq.loc[g_dq["n_trees_with_ba"] == 0, "n_trees"].sum(),
            "n_trees_from_10cm_GT": int(g_gt["n_trees_from_10cm"].sum()),
            "n_trees_from_10cm_DQ": int(g_dq["n_trees_from_10cm"].sum()),
            "n_trees_eq3_negative_GT": int(g_gt["n_trees_eq3_negative"].sum()),
            "n_trees_eq3_negative_DQ": int(g_dq["n_trees_eq3_negative"].sum()),
            "plot_overlap_pct": round(prow["overlap_ratio"] * 100, 1),
            "plot_centroid_dist_m": round(prow["centroid_dist_m"], 1) if pd.notna(prow["centroid_dist_m"]) else None,
            "mean_height_GT_m": round(h_gt, 2) if pd.notna(h_gt) else None,
            "mean_height_DQ_m": round(h_dq, 2) if pd.notna(h_dq) else None,
            "height_pct_dev": pct(h_dev),
            "height_pass": h_pass,
            "overall_pass": overall_pass,
        }

        plot_rows.append(row)
        species_rows.extend(plot_species_rows)

    species_cols = [
        "plot_id_GT",
        "plot_id_DQ",
        "species",
        "n_trees_GT",
        "n_trees_DQ",
        "criterion",
        "basal_area_GT_m2_ha",
        "basal_area_DQ_m2_ha",
        "pct_dev",
        "pass",
    ]
    plot_df = pd.DataFrame(plot_rows)
    species_df = pd.DataFrame(species_rows, columns=species_cols)
    # keep TRUE / FALSE / blank (pandas would otherwise turn a column with blanks into 1.0 / 0.0)
    for c in CRITERIA_PASS_COLS:
        if c in plot_df.columns:
            plot_df[c] = pd.Series([r[c] for r in plot_rows], index=plot_df.index, dtype=object)
    species_df["pass"] = pd.Series([r["pass"] for r in species_rows], index=species_df.index, dtype=object)
    return {"plot_summary": plot_df, "species_level": species_df}


# ---- CELL
def build_enumerator_batches(plot_meta_gt: pd.DataFrame, plot_summary: pd.DataFrame) -> pd.DataFrame:
    """Plot-level batches (sheet 'batch_plots'). Groups each enumerator's GT plots, in order of
    COLLECTION date, into sequential batches: every plot collected since the previous batch, up to
    and INCLUDING the next DQ-checked plot.

    batch_status:
    - "pass" / "fail": from the batch-closing DQ plot's `result` (assessed regardless of timing)
    - "dq_on_hold": the DQ plot was not measured the day after GT (timing_pass is False), so it
      does not count and the DQ check must be repeated
    - "pending": recent plots not yet closed by a DQ check
    """
    indexed = plot_summary.set_index("plot_id_GT")
    status_by_plot = np.where(~indexed["timing_pass"], "dq_on_hold", indexed["result"])
    status_by_plot = pd.Series(status_by_plot, index=indexed.index).to_dict()
    compared = set(plot_summary["plot_id_GT"])

    rows = []
    ordered = plot_meta_gt.sort_values(["collection_start", "SubmissionDate"])
    for enumerator, group in ordered.groupby("enumerator_name", sort=True):
        batch_num, batch_plots = 1, []
        for _, prow in group.iterrows():
            batch_plots.append(prow)
            if prow["plot_id"] in compared:
                status = status_by_plot.get(prow["plot_id"], "fail")
                for bp in batch_plots:
                    rows.append(
                        {
                            "enumerator": enumerator,
                            "batch_id": f"{enumerator}_{batch_num}",
                            "plot_id_GT": bp["plot_id"],
                            "collection_date_GT": bp["collection_date"],
                            "is_dq_checked_plot": bp["plot_id"] in compared,
                            "batch_status": status,
                        }
                    )
                batch_num += 1
                batch_plots = []
        for bp in batch_plots:
            rows.append(
                {
                    "enumerator": enumerator,
                    "batch_id": f"{enumerator}_{batch_num}",
                    "plot_id_GT": bp["plot_id"],
                    "collection_date_GT": bp["collection_date"],
                    "is_dq_checked_plot": False,
                    "batch_status": "pending",
                }
            )

    return pd.DataFrame(
        rows,
        columns=["enumerator", "batch_id", "plot_id_GT", "collection_date_GT", "is_dq_checked_plot", "batch_status"],
    )


def summarize_batches(batch_plots: pd.DataFrame) -> pd.DataFrame:
    """One row per batch (sheet 'batches')."""
    if batch_plots.empty:
        return pd.DataFrame(
            columns=[
                "enumerator",
                "batch_id",
                "batch_status",
                "n_plots",
                "first_collection_date",
                "last_collection_date",
                "dq_checked_plot_id_GT",
            ]
        )
    closing = (
        batch_plots[batch_plots["is_dq_checked_plot"]]
        .groupby("batch_id")["plot_id_GT"]
        .first()
        .rename("dq_checked_plot_id_GT")
    )
    out = (
        batch_plots.groupby(["enumerator", "batch_id"], sort=False)
        .agg(
            batch_status=("batch_status", "first"),
            n_plots=("plot_id_GT", "size"),
            first_collection_date=("collection_date_GT", "min"),
            last_collection_date=("collection_date_GT", "max"),
        )
        .reset_index()
        .merge(closing, on="batch_id", how="left")
    )
    return out


def build_dq_sampling(plot_meta_gt: pd.DataFrame, plot_summary: pd.DataFrame, batches: pd.DataFrame) -> pd.DataFrame:
    """Per enumerator: GT plots, DQ checks and whether at least DQ_SAMPLING_MIN_SHARE of the plots
    were DQ-checked. Only DQ checks with valid timing count (a DQ not measured the day after GT must
    be repeated)."""
    n_plots = plot_meta_gt.groupby("enumerator_name").size().rename("n_plots_GT")
    ps = plot_summary.rename(columns={"enumerator_GT": "enumerator_name"})
    n_dq = ps.groupby("enumerator_name").size().rename("n_dq_checks")
    n_dq_valid = ps[ps["timing_pass"] == True].groupby("enumerator_name").size().rename("n_dq_checks_valid_timing")
    largest = batches.groupby("enumerator")["n_plots"].max().rename("largest_batch_n_plots")

    out = pd.concat([n_plots, n_dq, n_dq_valid], axis=1).fillna(0).astype(int)
    out.index.name = "enumerator"
    out = out.join(largest)
    out["n_dq_checks_required"] = np.ceil(out["n_plots_GT"] * DQ_SAMPLING_MIN_SHARE - 1e-9).astype(int)
    out["sampling_pass"] = out["n_dq_checks_valid_timing"] >= out["n_dq_checks_required"]
    out["dq_checks_missing"] = (out["n_dq_checks_required"] - out["n_dq_checks_valid_timing"]).clip(lower=0)
    cols = [
        "n_plots_GT",
        "n_dq_checks",
        "n_dq_checks_valid_timing",
        "n_dq_checks_required",
        "dq_checks_missing",
        "largest_batch_n_plots",
        "sampling_pass",
    ]
    return out[cols].reset_index()


def quality_level(pass_rate: float):
    """DQ pass rate -> (quality level, payment factor on the retention) from PASS_RATE_LEVELS."""
    if pd.isna(pass_rate):
        return "not available (no DQ-checked plots with pass/fail)", None
    for min_rate, level, factor in PASS_RATE_LEVELS:
        if pass_rate >= min_rate - 1e-12:
            return level, factor
    return PASS_RATE_LEVELS[-1][1], PASS_RATE_LEVELS[-1][2]


def build_case_result(
    case_validity: pd.DataFrame, plot_summary: pd.DataFrame, batches: pd.DataFrame, dq_sampling: pd.DataFrame
) -> pd.DataFrame:
    """The case result of annex section 4 / 5 in one sheet: validity, DQ pass rate, quality level,
    payment factor, batches and DQ sampling."""
    v = case_validity.iloc[0]
    results = plot_summary["result"].value_counts()
    n_pass, n_fail = int(results.get("pass", 0)), int(results.get("fail", 0))
    n_timing = int((~plot_summary["timing_pass"].astype(bool)).sum())
    pass_rate = n_pass / (n_pass + n_fail) if (n_pass + n_fail) else np.nan
    level, factor = quality_level(pass_rate)
    status = batches["batch_status"].value_counts()
    n_enum_ok = int(dq_sampling["sampling_pass"].sum())
    n_enum = len(dq_sampling)
    plots_ok = bool(pd.notna(v["pct_plots_valid"]) and v["pct_plots_valid"] >= CASE_MIN_VALID_PLOTS_SHARE * 100)
    subplots_ok = bool(
        pd.notna(v["pct_subplots_valid"]) and v["pct_subplots_valid"] >= CASE_MIN_VALID_SUBPLOTS_SHARE * 100
    )

    rows = [
        (
            "Validity (3.1)",
            "Valid plots",
            f"{v['n_plots_valid']} of {v['n_plots']} ({v['pct_plots_valid']}%)",
            f">= {CASE_MIN_VALID_PLOTS_SHARE:.0%}",
            plots_ok,
        ),
        (
            "Validity (3.1)",
            "Valid measured subplots",
            f"{v['n_subplots_valid']} of {v['n_subplots_measured']} ({v['pct_subplots_valid']}%)",
            f">= {CASE_MIN_VALID_SUBPLOTS_SHARE:.0%}",
            subplots_ok,
        ),
        (
            "Validity (3.1)",
            "Case validity",
            "valid" if bool(v["case_pass"]) else "not valid",
            "both rules above",
            bool(v["case_pass"]),
        ),
        (
            "Accuracy (3.2)",
            "DQ-checked plots",
            f"{len(plot_summary)} ({n_pass} pass, {n_fail} fail, {n_timing} with timing flagged, still counted)",
            "",
            None,
        ),
        (
            "Accuracy (3.2)",
            "DQ pass rate",
            f"{pct(pass_rate)}%" if pd.notna(pass_rate) else "n/a",
            "pass / (pass + fail); timing issues do not exclude a plot",
            None,
        ),
        ("Payment (5.3)", "Quality level", level, "", None),
        ("Payment (5.3)", "Payment factor on retention", f"{factor:.0%}" if factor is not None else "n/a", "", None),
        (
            "Batches (4)",
            "Batches",
            f"{len(batches)} ({int(status.get('pass', 0))} pass, "
            f"{int(status.get('fail', 0))} fail, {int(status.get('dq_on_hold', 0))} DQ on hold, "
            f"{int(status.get('pending', 0))} pending)",
            "",
            None,
        ),
        (
            "Batches (4)",
            "Failed batches (to remediate, 5.4)",
            int(status.get("fail", 0)),
            "0 for the quality bonus",
            int(status.get("fail", 0)) == 0,
        ),
        (
            "DQ sampling (4)",
            "Enumerators with enough DQ checks",
            f"{n_enum_ok} of {n_enum}",
            f">= 1 in {round(1 / DQ_SAMPLING_MIN_SHARE)} plots per enumerator",
            n_enum_ok == n_enum,
        ),
    ]
    return pd.DataFrame(rows, columns=["section", "item", "value", "requirement", "pass"])
