---
name: field-season-storyline
description: One aligned field-season dashboard per field-year (Sentinel-2 NDVI, daily precipitation, temperature extremes, cumulative GDD on a shared date axis) with CDL crop selection, rule-based event annotations, generated captions and a JSON event summary. Works for any field in a My Farm Advisor data-pipeline.
version: 0.2.0
author: Max Hoeffel
tags: [eda, ndvi, sentinel-2, weather, gdd, cdl, dashboard, events]
---

# Workflow: field-season-storyline

## What it answers

What seasonal weather and vegetation patterns show up for this field-year, and can an advisor read
that story quickly from one image?

The caller chooses the field and the years. **There is no default field**, and no field, grower or
state is written into the code. The crop comes from the CDL table for that field-year.

## Required: offset-corrected NDVI

> **Fork correction.** This fork corrects the pipeline's Sentinel-2 NDVI calculation by removing
> the processing offset where required. It otherwise keeps the original NDVI method. Previously
> generated results must be rebuilt.

**The problem:** Sentinel-2 L2A products processed from 2022-01-25 (processing baseline 04.00)
store Red and NIR with 1000 added. The upstream pipeline did not subtract it. A ratio does not
cancel an added constant, so summer NDVI came out far too low (about 0.6 instead of 0.9).

**The fix** (`data-pipeline/src/scripts/lib/satellite_imagery.py`, `compute_sentinel_ndvi`): read
the processing date at the end of the scene id; if it is 2022-01-25 or later, subtract 1000 from
Red and NIR; exclude stored 0 (no data) first; set negative results to 0. It records
`NDVI_CORRECTION` and `S2_OFFSET_SUBTRACTED_DN` inside each NDVI file.

**This skill stops if an NDVI file lacks that label.** For data downloaded before the fix, run
once (no downloads; band files are not changed, so reruns are safe):

```bash
R=my-farm-advisor/data-pipeline/src/scripts/ingest/recompute_sentinel_ndvi.py
python $R --dry-run      # report only
python $R                # rewrite the Sentinel *_ndvi.tif files
```

NDVI composites, cards, posters and farm reports built earlier must be rebuilt separately.
The fix assumes saved Red and NIR files keep the source's stored values.

## Run

```bash
source pipeline-env.sh                 # sets DATA_PIPELINE_DATA_ROOT (or pass --data-root)
S=my-farm-advisor/eda/field-season-storyline/src/field_season_storyline.py
python $S --list                       # every field and its CDL crop by year
python $S --field <field_id> --year <YYYY>
python $S --field <field_id> --all-years
```

| Option | Default | Meaning |
|---|---|---|
| `--field` | none, required | field id, or a unique ending of at least 4 characters |
| `--year` / `--all-years` | one is required | seasons to build |
| `--season-start`, `--season-end` | `04-01`, `10-31` | calendar window and GDD start (not planting dates) |
| `--min-valid` | `0.7` | share of field pixels that need a valid NDVI value to use an image |
| `--out` | `data-pipeline/shared/eda/field-season-storyline/<grower>/<field>/` | output folder |

Needs Python with pandas, numpy, geopandas, rasterio and matplotlib.

## Inputs (all inside `data-pipeline`, read only)

| File | Used for |
|---|---|
| `growers/<g>/farms/<f>/derived/tables/*_cdl_*_full_composition.csv` | crop for the field-year (largest CDL share; warns below 80 %) |
| `.../fields/<id>/weather/daily_weather.csv` | `T2M_MAX`, `T2M_MIN` (°C), `PRECTOTCORR` (mm/day), NASA POWER |
| `.../fields/<id>/satellite/sentinel/manifest.json` and per-image `*_ndvi.tif` | offset-corrected NDVI |
| `.../fields/<id>/boundary/field_boundary.geojson` | pixels inside the field; `county_name` and `state_fips` for the title |

## Outputs, per field-year

`<field>_<year>_<crop>_` followed by `dashboard.png`, `events.json` (metrics, rules, captions,
events, input paths), `ndvi.csv` (every scene, used or not) and `daily_weather.csv` (plotted values).

## Method

* **NDVI:** median of the valid pixels inside the field in the pipeline's corrected NDVI file. The
  pipeline blanks scene classes 3 and 8-11 (cloud shadow, clouds, cirrus, snow). An image is used
  when at least `--min-valid` of the field's pixels have a value.
* **GDD (°F):** each day's high and low are limited to 50-86, averaged, minus 50. Only corn and
  soybeans are supported; other CDL crops stop with a message. The corn guide gives base 50 F; the
  86 F cap, and using the same limits for soybeans, are choices of this workflow.
* **Captions:** five to eight, covering NDVI changes, rain, heat, GDD, data gaps and one line of
  crop context from the strategy guides. The JSON file keeps every detected event.
* **Comparison:** season rain and GDD are compared with the same window in the other complete years
  of the same weather file. This is a short local reference, not a climate normal.

## Event rules (`RULES` in `src/events.py`)

| Event | Rule |
|---|---|
| Heavy rain | at least 1.0 in in a day (the three largest are labelled on the plot) |
| Dry spell | 14 or more days in a row under 0.1 in/day |
| Heat spell | 3 or more days in a row with a high of 90 °F or more |
| Cool spell | 3 or more days in a row with highs under 60 °F, May 15 - Sep 15 |
| Freeze | last spring and first fall day with a low of 32 °F or less, inside the window |
| NDVI rise / fall | largest change between neighboring clear scenes, if at least 0.15 |
| NDVI dip | June-August scene at least 0.05 below both neighbors |
| Data gap | more than 30 days without a clear scene |

These are screening thresholds chosen for this workflow, not agronomic damage thresholds, and they
are the same for every crop.

## Known limitations

* Sentinel scenes are sparse (the pipeline keeps at most 9 per year). Peaks and turning points can
  fall between scenes, and the dotted line is not an observation.
* Scene classification can miss haze or thin cloud, or reject good pixels. The pipeline's mask
  keeps classes such as dark and unclassified pixels.
* The pipeline resamples bands, including the SCL class labels, to latitude/longitude with
  bilinear resampling, which is not suited to class labels. This fix leaves that step unchanged.
* Where a Red value is at or below the offset it is set to 0, so a few pixels can read NDVI 1.0.
* NASA POWER is a coarse grid (about 50 km), so nearby fields can share the same weather and local
  storms can be missed.
* CDL is itself a satellite classification.
* The season is a fixed calendar window. It does not suit crops that cross calendar years, such as
  winter wheat.
* Captions report timing overlap only. They do not show that weather caused an NDVI change.
