#!/usr/bin/env python3
"""One aligned field-season dashboard (NDVI, rain, temperature, GDD) per field-year.

The field is always chosen by the caller; there is no default field.
"""
from __future__ import annotations

import argparse
import json
import os
import textwrap
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import pandas as pd

import events as E
import inputs as I

VERSION = "0.2.0"
CDL_WARN_PCT = 80
INK, GREEN, BLUE, RED, NAVY, ORANGE = "#222222", "#2E7D32", "#1F77B4", "#C0392B", "#34568B", "#D17A00"


def season_window(year: int, start_md: str, end_md: str) -> tuple[pd.Timestamp, pd.Timestamp]:
    start, end = pd.Timestamp(f"{year}-{start_md}"), pd.Timestamp(f"{year}-{end_md}")
    if start >= end:
        raise SystemExit("--season-start must be before --season-end (same calendar year)")
    return start, end


def other_year_curves(w: pd.DataFrame, crop: str, year: int, start_md: str, end_md: str) -> pd.DataFrame:
    """Cumulative GDD and season rain for every other complete year in the weather file."""
    out = {}
    for y in sorted(set(w.index.year) - {year}):
        s, e = season_window(y, start_md, end_md)
        part = w.loc[s:e]
        if len(part) == (e - s).days + 1 and not part[["T2M_MAX", "T2M_MIN", "PRECTOTCORR"]].isna().any().any():
            m = E.daily_metrics(part, crop)
            m.index = m.index.strftime("%m-%d")
            out[y] = m[["gdd_cum", "rain_cum_in"]]
    return pd.concat(out, axis=1) if out else pd.DataFrame()


def plot(path: Path, title: str, subtitle: str, d, ndvi, events, gaps, others, notes, crop, start, end):
    wrapped = [textwrap.fill(n, 165, subsequent_indent="    ") for n in notes]
    note_lines = sum(n.count("\n") + 1 for n in wrapped)
    note_h = 0.215 * note_lines + 0.75
    height = 13.0 + note_h
    fig = plt.figure(figsize=(14, height), dpi=130)
    gs = fig.add_gridspec(4, 1, height_ratios=[1.25, 1, 1, 0.95], hspace=0.2,
                          left=0.065, right=0.935, top=1 - 0.95 / height, bottom=(note_h + 0.45) / height)
    ax = [fig.add_subplot(gs[0])]
    ax += [fig.add_subplot(gs[i], sharex=ax[0]) for i in (1, 2, 3)]
    fig.text(0.065, 1 - 0.3 / height, title, fontsize=17, weight="bold", color=INK, va="center")
    fig.text(0.065, 1 - 0.62 / height, subtitle, fontsize=10, color="#555", va="center")

    def label(a, text):
        a.set_title(text, loc="left", fontsize=11.5, weight="bold")
        a.grid(alpha=0.25)

    def tag(a, text, x, y, dx, dy, color):
        a.annotate(text, (x, y), xytext=(dx, dy), textcoords="offset points", fontsize=8.5, color=color,
                   ha="center", va="center", bbox=dict(boxstyle="round,pad=0.25", fc="white", ec=color, lw=0.7),
                   arrowprops=dict(arrowstyle="-", color=color, lw=0.7), annotation_clip=False, zorder=6)

    # 1 NDVI
    a = ax[0]
    label(a, "1. Sentinel-2 NDVI, offset-corrected (field median; bar = 10th–90th percentile of pixels)")
    for g0, g1, n in gaps:
        a.axvspan(g0, g1, color="#999", alpha=0.13, lw=0)
        a.text(g0 + (g1 - g0) / 2, 1.13, f"{n}-day gap", ha="center", va="center", fontsize=8.5, color="#555")
    used, rejected = ndvi[ndvi.used], ndvi[~ndvi.used & ndvi.ndvi.notna()]
    if len(used):
        a.plot(used.date, used.ndvi, ls=":", color=GREEN, lw=1.4, label="straight line between images (not observed)")
        a.errorbar(used.date, used.ndvi, yerr=[used.ndvi - used.ndvi_p10, used.ndvi_p90 - used.ndvi],
                   fmt="o", color=GREEN, ms=6, capsize=3, lw=1, label="usable image")
        for i, r in enumerate(used.itertuples()):
            # put the label on the left when the next scene is close enough to collide with it
            crowded = i + 1 < len(used) and (used.date.iloc[i + 1] - r.date).days <= 10
            a.annotate(f"{r.ndvi:.2f}", (r.date, r.ndvi), xytext=(-7 if crowded else 7, -12),
                       textcoords="offset points", ha="right" if crowded else "left",
                       fontsize=8, color=GREEN)
    else:
        a.text(0.5, 0.5, "No usable Sentinel image in this window", transform=a.transAxes, ha="center")
    if len(rejected):
        a.scatter(rejected.date, rejected.ndvi, marker="x", color="#888", label="too few valid pixels (not used)")
    a.set_ylim(0, 1.34)
    a.set_yticks([0, 0.2, 0.4, 0.6, 0.8, 1.0])
    a.set_ylabel("NDVI (unitless)")
    for e in events:
        if e["type"] in ("ndvi_largest_rise", "ndvi_largest_fall"):
            s, t = pd.Timestamp(e["start"]), pd.Timestamp(e["end"])
            ys = used.set_index("date").ndvi
            word = "Largest rise" if e["type"].endswith("rise") else "Largest fall"
            tag(a, f"{word} {e['value']:+.2f}\n{s:%b %-d} → {t:%b %-d}", s + (t - s) / 2,
                (ys[s] + ys[t]) / 2, -62 if word == "Largest rise" else 66, 10, GREEN)
    a.legend(fontsize=8, loc="upper left", ncol=3, framealpha=0.95)

    # 2 precipitation
    a = ax[1]
    label(a, "2. Precipitation (bars = daily total, line = season cumulative; shading = dry spell)")
    for e in events:
        if e["type"] == "dry_spell":
            a.axvspan(pd.Timestamp(e["start"]), pd.Timestamp(e["end"]), color=ORANGE, alpha=0.13, lw=0)
    a.bar(d.index, d.rain_in, width=0.85, color=BLUE, label="daily rain")
    top = max(float(d.rain_in.max()), 1.0) * 1.6
    a.set_ylim(0, top)
    a.axhline(E.RULES["heavy_rain_in"], color=BLUE, lw=0.8, ls="--", alpha=0.6,
              label=f"heavy-rain rule ({E.RULES['heavy_rain_in']:g} in)")
    a.set_ylabel("Daily rain (in)")
    heavy = sorted((e for e in events if e["type"] == "heavy_rain"), key=lambda e: -e["value"])[:3]
    days = sorted(pd.Timestamp(e["start"]) for e in heavy)
    level, previous = 0, None
    for day in days:
        value = float(d.rain_in[day])
        level = level + 1 if previous is not None and (day - previous).days < 16 else 0
        previous = day
        before = any(0 < (day - other).days < 16 for other in days)
        after = any(0 < (other - day).days < 16 for other in days)
        dx = 38 if before and not after else -38 if after and not before else 0
        tag(a, f"{day:%b %-d}: {value:.1f} in", day, value, dx, 15 + 19 * level, BLUE)
    twin = a.twinx()
    twin.plot(d.index, d.rain_cum_in, color=NAVY, lw=1.6, label="cumulative")
    if len(others):
        mean = others.xs("rain_cum_in", axis=1, level=1).mean(axis=1).reindex(d.index.strftime("%m-%d"))
        twin.plot(d.index, mean.values, color=NAVY, lw=1, ls="--", alpha=0.55, label="cumulative, other-year mean")
    twin.set_ylim(0)
    twin.set_ylabel("Cumulative (in)")
    h1, l1 = a.get_legend_handles_labels()
    h2, l2 = twin.get_legend_handles_labels()
    a.legend(h1 + h2, l1 + l2, fontsize=8, loc="upper left")

    # 3 temperature
    a = ax[2]
    label(a, "3. Temperature and extremes (daily low to high)")
    a.fill_between(d.index, d.tmin_f, d.tmax_f, color="#E8B4A8", alpha=0.55, label="daily range")
    a.plot(d.index, d.tmax_f, color=RED, lw=0.9, label="daily high")
    a.plot(d.index, d.tmin_f, color=NAVY, lw=0.9, label="daily low")
    hot = d[d.tmax_f >= E.RULES["hot_tmax_f"]]
    a.scatter(hot.index, hot.tmax_f, color=RED, s=16, zorder=3, label=f"hot day (≥{E.RULES['hot_tmax_f']:.0f}°F)")
    a.axhline(E.RULES["hot_tmax_f"], color=RED, lw=0.7, ls="--", alpha=0.6)
    a.axhline(E.RULES["freeze_tmin_f"], color=NAVY, lw=0.7, ls="--", alpha=0.6)
    for e in events:
        if e["type"] in ("heat_spell", "cool_spell"):
            color = RED if e["type"] == "heat_spell" else NAVY
            a.axvspan(pd.Timestamp(e["start"]), pd.Timestamp(e["end"]) + pd.Timedelta(days=1),
                      color=color, alpha=0.1, lw=0)
    heats = [e for e in events if e["type"] == "heat_spell"]
    if heats:
        e = max(heats, key=lambda e: (pd.Timestamp(e["end"]) - pd.Timestamp(e["start"]), e["value"]))
        s, t = pd.Timestamp(e["start"]), pd.Timestamp(e["end"])
        tag(a, f"Longest heat spell\n{s:%b %-d} – {t:%b %-d}", s + (t - s) / 2, d.tmax_f[s:t].max(), 0, 24, RED)
    for e in events:
        if e["type"] in ("last_spring_freeze", "first_fall_freeze"):
            day = pd.Timestamp(e["start"])
            tag(a, f"{'Last spring' if e['type'].startswith('last') else 'First fall'} freeze\n{day:%b %-d}",
                day, e["value"], 38 if day.month <= 6 else -38, -18, NAVY)
    a.set_ylim(min(d.tmin_f.min(), 32) - 14, max(d.tmax_f.max(), 90) + 22)
    a.set_ylabel("Temperature (°F)")
    a.legend(fontsize=8, loc="lower center", ncol=4)

    # 4 GDD
    a = ax[3]
    base, cap = E.CROP_GDD[crop]
    label(a, f"4. Cumulative growing degree days from {start:%b %-d} (base {base:.0f}°F, cap {cap:.0f}°F)")
    if len(others):
        g = others.xs("gdd_cum", axis=1, level=1).reindex(d.index.strftime("%m-%d"))
        a.fill_between(d.index, g.min(axis=1).values, g.max(axis=1).values, color="#bbb", alpha=0.4,
                       label=f"range of {g.shape[1]} other years (not a long-term normal)")
        a.plot(d.index, g.mean(axis=1).values, color="#666", ls="--", lw=1, label="other-year mean")
    a.plot(d.index, d.gdd_cum, color=ORANGE, lw=2.2, label=f"{start.year}")
    for mark in range(1000, int(d.gdd_cum.iloc[-1]) + 1, 1000):
        day = d.index[d.gdd_cum >= mark][0]
        tag(a, f"{mark:,} GDD\n{day:%b %-d}", day, d.gdd_cum[day], -34, 22, ORANGE)
    tag(a, f"Total\n{d.gdd_cum.iloc[-1]:,.0f}", d.index[-1], d.gdd_cum.iloc[-1], -28, -34, ORANGE)
    a.set_ylim(0, a.get_ylim()[1] * 1.08)
    a.set_ylabel("GDD (°F·days)")
    a.legend(fontsize=8, loc="upper left")

    # shared date axis; scene dates run through all panels so they can be compared vertically
    for panel in ax:
        for day in used.date:
            panel.axvline(day, color=GREEN, lw=0.6, alpha=0.3, zorder=0)
    ax[0].set_xlim(start - pd.Timedelta(days=2), end + pd.Timedelta(days=2))
    for panel in ax[:-1]:
        panel.tick_params(labelbottom=False)
    ax[-1].xaxis.set_major_locator(mdates.MonthLocator())
    ax[-1].xaxis.set_major_formatter(mdates.DateFormatter("%b 1"))
    ax[-1].xaxis.set_minor_locator(mdates.WeekdayLocator(byweekday=mdates.MO))
    ax[-1].set_xlabel(f"Date, {start.year} (thin green lines = usable Sentinel image dates)")

    fig.text(0.065, (note_h - 0.05) / height, "Season callouts (generated from the plotted data; "
             "timing overlap does not show cause)", fontsize=11, weight="bold", va="top")
    fig.text(0.065, (note_h - 0.35) / height, "\n".join(wrapped), fontsize=9.5, va="top", linespacing=1.45)
    fig.savefig(path, metadata={"Software": None})
    plt.close(fig)


def run_year(pipeline: Path, field: I.Field, year: int, cdl, cdl_path, wx, wx_path, args, out: Path) -> Path:
    if year not in cdl.index:
        raise SystemExit(f"no CDL record for {field.field_id} in {year}")
    crop, code, pct = cdl.loc[year, ["crop_name", "crop_code", "pct"]]
    if crop not in E.CROP_GDD:
        raise SystemExit(f"{field.field_id} {year}: CDL crop is {crop}; this skill supports only "
                         f"{', '.join(E.CROP_GDD)}")
    start, end = season_window(year, args.season_start, args.season_end)
    season = wx.loc[start:end]
    expected = (end - start).days + 1
    bad = expected - len(season.dropna(subset=["T2M_MAX", "T2M_MIN", "PRECTOTCORR"]))
    if bad:
        raise SystemExit(f"{year}: weather is missing {bad} of {expected} season days; not plotting partial totals")
    d = E.daily_metrics(season, crop)
    ndvi, manifest, ndvi_files = I.sentinel_ndvi(field, year, start, end, args.min_valid)
    used = ndvi[ndvi.used].reset_index(drop=True)
    gaps = E.ndvi_gaps(used, start, end)
    events = E.ndvi_events(used) + E.weather_events(d)
    others = other_year_curves(wx, crop, year, args.season_start, args.season_end)
    n_other = len(others.columns.levels[0]) if len(others) else 0
    normal = {c: float(others.xs(c, axis=1, level=1).iloc[-1].mean()) if n_other else None
              for c in ("gdd_cum", "rain_cum_in")}
    notes = E.captions(d, events, used, gaps, crop, normal["gdd_cum"], normal["rain_cum_in"], n_other)
    warnings = []
    if pct < CDL_WARN_PCT:
        warnings.append(f"Mixed field-year: {crop} covers only {pct:.0f}% of CDL area")

    stem = f"{field.field_id}_{year}_{crop.lower().replace(' ', '-').replace('/', '-')}"
    png = out / f"{stem}_dashboard.png"
    place = I.location(field)
    title = " · ".join(x for x in (place["label"], str(year), crop, field.field_id) if x)
    flag = f" · WARNING: below {CDL_WARN_PCT}%, mixed field-year" if warnings else ""
    subtitle = (f"{field.grower} · CDL dominant class {crop} ({pct:.1f}% of field){flag} · window {start:%b %-d}–{end:%b %-d} "
                f"(calendar window, not planting-to-harvest) · {len(used)} of {len(ndvi)} Sentinel images usable · "
                "weather: NASA POWER")
    plot(png, title, subtitle, d, ndvi, events, gaps, others, notes, crop, start, end)

    rel = lambda p: p.relative_to(pipeline).as_posix()
    summary = {
        "skill": "field-season-storyline", "version": VERSION, "field_id": field.field_id,
        "grower": field.grower, "farm": field.farm, "year": year,
        "location": {"county": place["county"], "state": place["state"]},
        "cdl": {"crop": crop, "code": int(code), "pct": float(pct)},
        "season": {"start": f"{start:%Y-%m-%d}", "end": f"{end:%Y-%m-%d}", "weather_days": len(season)},
        "inputs": {"cdl": rel(cdl_path), "weather": rel(wx_path), "sentinel_manifest": rel(manifest),
                   "ndvi_files": [rel(f) for f in ndvi_files]},
        "metrics": {"rain_total_in": round(float(d.rain_in.sum()), 2),
                    "gdd_total": round(float(d.gdd_cum.iloc[-1])),
                    "hot_days": int((d.tmax_f >= E.RULES["hot_tmax_f"]).sum()),
                    "max_tmax_f": round(float(d.tmax_f.max()), 1),
                    "wettest_7d_in": round(float(d.rain_7d_in.max()), 2),
                    "usable_images": len(used), "images_in_window": len(ndvi),
                    "longest_gap_days": int(max([(b - a).days for a, b in
                                                 zip([start, *used.date], [*used.date, end])]))},
        "rules": {**E.RULES, "min_valid_fraction": args.min_valid, "ndvi_correction": I.NDVI_CORRECTION},
        "warnings": warnings, "captions": notes, "events": events,
    }
    (out / f"{stem}_events.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n")
    ndvi.round({"ndvi": 4, "ndvi_p10": 4, "ndvi_p90": 4}).to_csv(out / f"{stem}_ndvi.csv", index=False, date_format="%Y-%m-%d")
    d.round(3).to_csv(out / f"{stem}_daily_weather.csv", date_format="%Y-%m-%d")
    print(f"{year} {crop:<10} {len(used)}/{len(ndvi)} usable images -> {png}")
    return png


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--field", help="field id, or a unique ending of it (required unless --list)")
    when = p.add_mutually_exclusive_group()
    when.add_argument("--year", type=int, nargs="+", help="one or more seasons")
    when.add_argument("--all-years", action="store_true", help="every year with a CDL record and Sentinel data")
    p.add_argument("--list", action="store_true", help="list available fields and their CDL crops")
    p.add_argument("--data-root", default=os.environ.get("DATA_PIPELINE_DATA_ROOT"),
                   help="runtime root that contains data-pipeline/ (default: $DATA_PIPELINE_DATA_ROOT)")
    p.add_argument("--out", help="output folder (default: data-pipeline/shared/eda/field-season-storyline/<grower>/<field>)")
    p.add_argument("--season-start", default="04-01", help="MM-DD (default 04-01)")
    p.add_argument("--season-end", default="10-31", help="MM-DD (default 10-31)")
    p.add_argument("--min-valid", type=float, default=0.7,
                   help="minimum share of field pixels with valid NDVI (default 0.7)")
    args = p.parse_args(argv)
    if not args.data_root:
        p.error("set DATA_PIPELINE_DATA_ROOT or pass --data-root")
    pipeline = Path(args.data_root).expanduser() / "data-pipeline"
    if not (pipeline / "growers").is_dir():
        p.error(f"no growers folder under {pipeline}")

    if args.list:
        for f in I.all_fields(pipeline):
            crops = I.cdl_table(f)[0]
            print(f"{f.grower:<18} {f.field_id:<24} " + " ".join(f"{y}:{r.crop_name}" for y, r in crops.iterrows()))
        return
    if not args.field:
        p.error("--field is required (there is no default field; see --list)")
    if not (args.year or args.all_years):
        p.error("choose --year YYYY or --all-years")

    field = I.find_field(pipeline, args.field)
    cdl, cdl_path = I.cdl_table(field)
    wx, wx_path = I.weather(field)
    if args.all_years:
        have = {y["year"] for y in json.loads(
            (field.path / "satellite" / "sentinel" / "manifest.json").read_text())["years"] if y.get("scenes")}
        years = sorted(set(cdl.index) & have & set(wx.index.year))
    else:
        years = args.year
    out = Path(args.out).expanduser() if args.out else \
        pipeline / "shared" / "eda" / "field-season-storyline" / field.grower / field.field_id
    out.mkdir(parents=True, exist_ok=True)
    for y in years:
        run_year(pipeline, field, int(y), cdl, cdl_path, wx, wx_path, args, out)


if __name__ == "__main__":
    main()
