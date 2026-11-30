"""Season weather metrics and rule-based event detection.

Every event comes from a fixed threshold in ``RULES``. Text states what the data show and when;
it does not claim that weather caused an NDVI change.
"""
from __future__ import annotations

import pandas as pd

MM_PER_IN = 25.4

# GDD base and upper cap (deg F). Only these crops are supported.
CROP_GDD = {"Corn": (50.0, 86.0), "Soybeans": (50.0, 86.0)}

# Brief context from strategy/crop-strategy/resources. It is wording only, never data.
CROP_CONTEXT = {
    "Corn": "Peak corn water demand often occurs near tasseling and early reproduction",
    "Soybeans": "Soybean water stress is most damaging from flowering through seed fill",
}

RULES = {
    "heavy_rain_in": 1.0,        # one-day rain at or above this
    "dry_day_in": 0.1,           # a day below this counts as dry
    "dry_spell_days": 14,        # consecutive dry days
    "hot_tmax_f": 90.0,          # hot day
    "heat_spell_days": 3,        # consecutive hot days
    "cool_tmax_f": 60.0,         # cool day, counted May 15 - Sep 15
    "cool_spell_days": 3,        # consecutive cool days
    "freeze_tmin_f": 32.0,
    "ndvi_change": 0.15,         # rise or fall between two clear scenes worth reporting
    "ndvi_dip": 0.05,            # fall followed by recovery
    "gap_days": 30,              # longest acceptable time without a clear scene
}


def daily_metrics(w: pd.DataFrame, crop: str) -> pd.DataFrame:
    base, cap = CROP_GDD[crop]
    d = pd.DataFrame(index=w.index)
    d["tmax_f"] = w.T2M_MAX * 9 / 5 + 32
    d["tmin_f"] = w.T2M_MIN * 9 / 5 + 32
    d["rain_in"] = w.PRECTOTCORR / MM_PER_IN
    d["gdd"] = ((d.tmax_f.clip(base, cap) + d.tmin_f.clip(base, cap)) / 2 - base).clip(lower=0)
    d["gdd_cum"] = d.gdd.fillna(0).cumsum()
    d["rain_cum_in"] = d.rain_in.fillna(0).cumsum()
    d["rain_7d_in"] = d.rain_in.rolling(7, min_periods=7).sum()
    return d


def runs(flag: pd.Series, min_days: int) -> list[tuple[pd.Timestamp, pd.Timestamp, int]]:
    """Runs of consecutive True days at least ``min_days`` long."""
    flag = flag.fillna(False).astype(bool)
    group = (flag != flag.shift()).cumsum()
    return [(s.index[0], s.index[-1], len(s)) for _, s in flag.groupby(group)
            if s.iloc[0] and len(s) >= min_days]


def weather_events(d: pd.DataFrame) -> list[dict]:
    ev = []

    def add(kind, panel, start, end, value, text):
        ev.append({"type": kind, "panel": panel, "start": f"{start:%Y-%m-%d}",
                   "end": f"{end:%Y-%m-%d}", "value": round(float(value), 2), "text": text})

    for day, v in d.rain_in[d.rain_in >= RULES["heavy_rain_in"]].items():
        add("heavy_rain", "precipitation", day, day, v, f"{v:.1f} in of rain on {day:%b %-d}")
    for s, e, n in runs(d.rain_in < RULES["dry_day_in"], RULES["dry_spell_days"]):
        add("dry_spell", "precipitation", s, e, n,
            f"{n} days under {RULES['dry_day_in']} in/day, {s:%b %-d} to {e:%b %-d}")
    for s, e, n in runs(d.tmax_f >= RULES["hot_tmax_f"], RULES["heat_spell_days"]):
        peak = d.tmax_f[s:e].max()
        add("heat_spell", "temperature", s, e, peak,
            f"{n} days at or above {RULES['hot_tmax_f']:.0f}°F, {s:%b %-d} to {e:%b %-d} (high {peak:.0f}°F)")
    md = d.index.month * 100 + d.index.day
    cool = (d.tmax_f < RULES["cool_tmax_f"]) & (md >= 515) & (md <= 915)
    for s, e, n in runs(cool, RULES["cool_spell_days"]):
        add("cool_spell", "temperature", s, e, d.tmax_f[s:e].min(),
            f"{n} days with highs under {RULES['cool_tmax_f']:.0f}°F, {s:%b %-d} to {e:%b %-d}")
    freeze = d.index[d.tmin_f <= RULES["freeze_tmin_f"]]
    for name, days, pick in (("last_spring_freeze", freeze[freeze.month <= 6], -1),
                             ("first_fall_freeze", freeze[freeze.month >= 8], 0)):
        if len(days):
            day = days[pick]
            label = "Last spring freeze" if pick == -1 else "First fall freeze"
            add(name, "temperature", day, day, d.tmin_f[day],
                f"{label} in the window: {day:%b %-d} ({d.tmin_f[day]:.0f}°F)")
    return ev


def ndvi_gaps(used: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp) -> list[tuple]:
    """Stretches longer than the gap rule with no clear scene, including the window edges."""
    pts = [start, *used.date, end]
    return [(a, b, (b - a).days) for a, b in zip(pts, pts[1:]) if (b - a).days > RULES["gap_days"]]


def ndvi_events(used: pd.DataFrame) -> list[dict]:
    if len(used) < 2:
        return []
    ev = []

    def add(kind, a, b, value, text):
        ev.append({"type": kind, "panel": "ndvi", "start": f"{a:%Y-%m-%d}", "end": f"{b:%Y-%m-%d}",
                   "value": round(float(value), 3), "text": text})

    peak = used.loc[used.ndvi.idxmax()]
    add("ndvi_peak_observed", peak.date, peak.date, peak.ndvi,
        f"Highest observed NDVI {peak.ndvi:.2f} on {peak.date:%b %-d}")
    steps = [(a, b, b.ndvi - a.ndvi) for a, b in
             zip(used.iloc[:-1].itertuples(), used.iloc[1:].itertuples())]
    for kind, word, best in (("ndvi_largest_rise", "rose", max(steps, key=lambda s: s[2])),
                             ("ndvi_largest_fall", "fell", min(steps, key=lambda s: s[2]))):
        a, b, change = best
        if (change if word == "rose" else -change) >= RULES["ndvi_change"]:
            add(kind, a.date, b.date, change,
                f"NDVI {word} {a.ndvi:.2f} → {b.ndvi:.2f} between {a.date:%b %-d} and {b.date:%b %-d} "
                f"({(b.date - a.date).days} days)")
    v = list(used.itertuples())
    for a, b, c in zip(v, v[1:], v[2:]):
        if (6 <= b.date.month <= 8 and a.ndvi - b.ndvi >= RULES["ndvi_dip"]
                and c.ndvi - b.ndvi >= RULES["ndvi_dip"]):
            add("ndvi_dip", a.date, c.date, a.ndvi - b.ndvi,
                f"NDVI dipped to {b.ndvi:.2f} on {b.date:%b %-d}, then recovered by {c.date:%b %-d}")
    return ev


def captions(d: pd.DataFrame, events: list[dict], used: pd.DataFrame, gaps: list, crop: str,
             normal_gdd: float | None, normal_rain: float | None, other_years: int) -> list[str]:
    """Five to eight generated callouts, each starting with the panel(s) that support it.
    Order: NDVI changes, rain, heat, GDD, data gaps. The event file keeps every event."""
    def of(kind):
        return [e for e in events if e["type"] == kind]

    def versus(value, normal, unit, fmt):
        if normal is None:
            return ""
        diff = value - normal
        return f" ({format(abs(diff), fmt)} {unit} {'above' if diff >= 0 else 'below'} " \
               f"the {other_years}-other-year mean)"

    window = f"{d.index[0]:%b %-d}–{d.index[-1]:%b %-d}"
    out = []
    for kind in ("ndvi_largest_rise", "ndvi_largest_fall"):
        for e in of(kind):
            s, t = pd.Timestamp(e["start"]), pd.Timestamp(e["end"])
            span = d.loc[s + pd.Timedelta(days=1):t]
            hot = int((span.tmax_f >= RULES['hot_tmax_f']).sum())
            out.append(f"[NDVI, Rain, Temp, GDD] {e['text']}. Same period: {span.rain_in.sum():.1f} in rain, "
                       f"{hot} hot day{'' if hot == 1 else 's'}, {span.gdd.sum():,.0f} GDD.")
    if len(used):
        peak = of("ndvi_peak_observed")
        text = peak[0]["text"] if peak else "Only one usable image; no NDVI trend reported"
        dips = of("ndvi_dip")
        extra = f" {dips[0]['text']}." if dips else ""
        out.append(f"[NDVI] {text}; the true peak may fall between images.{extra}")
    else:
        out.append(f"[NDVI] No usable Sentinel image {window}.")
    total = d.rain_in.sum()
    wet = d.rain_7d_in.idxmax()
    rain = (f"[Rain] {window} total {total:.1f} in{versus(total, normal_rain, 'in', '.1f')}. "
            f"Wettest 7 days: {d.rain_7d_in.max():.1f} in ending {wet:%b %-d}.")
    dry = of("dry_spell")
    if dry:
        rain += f" Longest dry spell: {max(dry, key=lambda e: e['value'])['text']}."
    out.append(rain)
    heat, hot_days = of("heat_spell"), int((d.tmax_f >= RULES["hot_tmax_f"]).sum())
    text = (f"[Temp] {hot_days} day{'' if hot_days == 1 else 's'} ≥{RULES['hot_tmax_f']:.0f}°F {window}; "
            f"{len(heat)} heat spell(s)")
    if heat:
        text += f". Longest: {max(heat, key=lambda e: pd.Timestamp(e['end']) - pd.Timestamp(e['start']))['text']}"
    cool = of("cool_spell")
    if cool:
        longest = max(cool, key=lambda e: pd.Timestamp(e['end']) - pd.Timestamp(e['start']))
        text += f". {len(cool)} cool spell(s) May 15–Sep 15; longest: {longest['text']}"
    out.append(text + ".")
    gdd = d.gdd_cum.iloc[-1]
    out.append(f"[GDD] {gdd:,.0f} GDD from {d.index[0]:%b %-d} to {d.index[-1]:%b %-d}"
               f"{versus(gdd, normal_gdd, 'GDD', ',.0f')}.")
    if gaps:
        spans = "; ".join(f"{a:%b %-d}–{b:%b %-d} ({n} days)" for a, b, n in gaps)
        out.append(f"[NDVI data gap] Over {RULES['gap_days']} days without a usable image: {spans}.")
    out.append(f"[Crop context] {CROP_CONTEXT[crop]} (strategy guide); "
               "this dashboard does not identify growth stages.")
    return out
