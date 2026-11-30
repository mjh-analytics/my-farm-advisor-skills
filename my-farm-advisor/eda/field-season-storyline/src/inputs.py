"""Load one field's inputs from a My Farm Advisor ``data-pipeline`` folder.

Nothing is specific to a grower, state or field: the requested field is looked up under
``growers/*/farms/*/fields/``. Every file read is inside ``data-pipeline`` and is never modified.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from rasterio.features import geometry_mask

# Label the pipeline writes into offset-corrected Sentinel NDVI files.
NDVI_CORRECTION = "s2-boa-offset-v1"


# Standard U.S. Census state FIPS codes.
STATE_NAMES = {
    "01": "Alabama",
    "02": "Alaska",
    "04": "Arizona",
    "05": "Arkansas",
    "06": "California",
    "08": "Colorado",
    "09": "Connecticut",
    "10": "Delaware",
    "11": "District of Columbia",
    "12": "Florida",
    "13": "Georgia",
    "15": "Hawaii",
    "16": "Idaho",
    "17": "Illinois",
    "18": "Indiana",
    "19": "Iowa",
    "20": "Kansas",
    "21": "Kentucky",
    "22": "Louisiana",
    "23": "Maine",
    "24": "Maryland",
    "25": "Massachusetts",
    "26": "Michigan",
    "27": "Minnesota",
    "28": "Mississippi",
    "29": "Missouri",
    "30": "Montana",
    "31": "Nebraska",
    "32": "Nevada",
    "33": "New Hampshire",
    "34": "New Jersey",
    "35": "New Mexico",
    "36": "New York",
    "37": "North Carolina",
    "38": "North Dakota",
    "39": "Ohio",
    "40": "Oklahoma",
    "41": "Oregon",
    "42": "Pennsylvania",
    "44": "Rhode Island",
    "45": "South Carolina",
    "46": "South Dakota",
    "47": "Tennessee",
    "48": "Texas",
    "49": "Utah",
    "50": "Vermont",
    "51": "Virginia",
    "53": "Washington",
    "54": "West Virginia",
    "55": "Wisconsin",
    "56": "Wyoming",
}


@dataclass(frozen=True)
class Field:
    field_id: str
    grower: str
    farm: str
    path: Path
    farm_path: Path


def all_fields(pipeline: Path) -> list[Field]:
    return [Field(p.name, p.parents[3].name, p.parents[1].name, p, p.parents[1])
            for p in sorted(pipeline.glob("growers/*/farms/*/fields/*")) if p.is_dir()]


def find_field(pipeline: Path, spec: str) -> Field:
    """Match a full field id, or a unique ending of at least 4 characters."""
    fields = all_fields(pipeline)
    hits = [f for f in fields if f.field_id == spec] or \
           [f for f in fields if len(spec) >= 4 and f.field_id.endswith(spec)]
    if len(hits) != 1:
        raise SystemExit(f"--field '{spec}' matches {len(hits)} fields under {pipeline}; "
                         "run with --list to see field ids")
    return hits[0]


def location(field: Field) -> dict:
    """County and state from the field boundary file; empty strings when it has none.
    Louisiana parishes and Alaska areas are shown without the word "County"."""
    path = field.path / "boundary" / "field_boundary.geojson"
    props = json.loads(path.read_text())["features"][0]["properties"]
    county = str(props.get("county_name") or "").strip()
    state = STATE_NAMES.get(str(props.get("state_fips") or "").zfill(2), "")
    suffix = {"Louisiana": " Parish", "Alaska": ""}.get(state, " County")
    parts = [county + suffix if county else "", state]
    return {"county": county, "state": state, "label": ", ".join(x for x in parts if x)}


def cdl_table(field: Field) -> tuple[pd.DataFrame, Path]:
    """Dominant CDL class per year for the field, from the farm's CDL composition table."""
    hits = sorted((field.farm_path / "derived" / "tables").glob("*_cdl_*_full_composition.csv"))
    if not hits:
        raise SystemExit(f"no CDL composition table for farm {field.farm}")
    path = hits[-1]
    t = pd.read_csv(path)
    t = t[t.field_id.astype(str) == field.field_id]
    if t.empty:
        raise SystemExit(f"{path.name} has no rows for {field.field_id}")
    top = t.sort_values(["year", "pct", "crop_code"], ascending=[True, False, True]) \
        .drop_duplicates("year")
    return top.set_index("year")[["crop_name", "crop_code", "pct"]], path


def weather(field: Field) -> tuple[pd.DataFrame, Path]:
    path = field.path / "weather" / "daily_weather.csv"
    if not path.exists():
        raise SystemExit(f"missing {path}")
    w = pd.read_csv(path, parse_dates=["date"]).replace(-999.0, np.nan)
    missing = {"date", "T2M_MAX", "T2M_MIN", "PRECTOTCORR"} - set(w.columns)
    if missing:
        raise SystemExit(f"{path} lacks columns: {', '.join(sorted(missing))}")
    if w.date.duplicated().any():
        raise SystemExit(f"{path} has duplicate dates")
    return w.sort_values("date").set_index("date"), path


def sentinel_ndvi(field: Field, year: int, start: pd.Timestamp, end: pd.Timestamp,
                  min_valid: float) -> tuple[pd.DataFrame, Path, list[Path]]:
    """One row per Sentinel image in the window: field-median NDVI from the pipeline's
    offset-corrected ``*_ndvi.tif``. Stops if a file does not carry the correction label.

    The pipeline already blanked cloud-shadow, cloud, cirrus and snow pixels, so the usable
    share is the share of pixels inside the field that still have a value.
    """
    manifest = field.path / "satellite" / "sentinel" / "manifest.json"
    if not manifest.exists():
        raise SystemExit(f"missing {manifest}")
    pipeline = field.farm_path.parents[3]
    years = {y["year"]: y for y in json.loads(manifest.read_text())["years"]}
    boundary = gpd.read_file(field.path / "boundary" / "field_boundary.geojson")
    rows, files = [], []
    for scene in years.get(year, {}).get("scenes", []):
        date = pd.Timestamp(scene["scene_date"])
        if not start <= date <= end or scene.get("status") != "complete":
            continue
        path = pipeline / scene["ndvi_tif"]
        if not path.exists():
            raise SystemExit(f"missing NDVI file {path}")
        with rasterio.open(path) as src:
            tags = src.tags()
            if tags.get("NDVI_CORRECTION") != NDVI_CORRECTION:
                raise SystemExit(
                    f"{path} lacks the '{NDVI_CORRECTION}' label, so it may still contain the Sentinel "
                    "processing offset. Recalculate saved NDVI first:\n  python "
                    "my-farm-advisor/data-pipeline/src/scripts/ingest/recompute_sentinel_ndvi.py")
            values = src.read(1)
            inside = geometry_mask(boundary.to_crs(src.crs).geometry, values.shape,
                                   src.transform, invert=True)
        ndvi = values[inside & np.isfinite(values)]
        fraction = float(ndvi.size / max(inside.sum(), 1))
        files.append(path)
        rows.append({"date": date, "ndvi": float(np.median(ndvi)) if ndvi.size else np.nan,
                     "ndvi_p10": float(np.percentile(ndvi, 10)) if ndvi.size else np.nan,
                     "ndvi_p90": float(np.percentile(ndvi, 90)) if ndvi.size else np.nan,
                     "valid_fraction": round(fraction, 3),
                     "used": bool(fraction >= min_valid and ndvi.size),
                     "offset_subtracted_dn": int(tags["S2_OFFSET_SUBTRACTED_DN"]),
                     "scene_id": scene["scene_id"]})
    cols = ["date", "ndvi", "ndvi_p10", "ndvi_p90", "valid_fraction", "used",
            "offset_subtracted_dn", "scene_id"]
    return pd.DataFrame(rows, columns=cols).sort_values("date").reset_index(drop=True), manifest, files
