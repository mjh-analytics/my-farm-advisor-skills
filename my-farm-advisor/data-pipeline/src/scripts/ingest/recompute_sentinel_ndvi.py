#!/usr/bin/env python3
"""Recalculate Sentinel-2 NDVI from already-downloaded bands. No downloads.

Run this once for results made before the processing-offset correction. It reads each
field's Sentinel manifest and its saved Red, NIR and SCL files, and rewrites only the
``*_ndvi.tif`` files with ``compute_sentinel_ndvi``. Band files and manifests are not
changed, so running it again gives the same result (the offset is never applied twice).

Rebuild NDVI composites, cards and reports afterwards; this script does not.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

from lib.satellite_imagery import compute_sentinel_ndvi, sentinel_offset_dn  # noqa: E402


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--data-root", default=os.environ.get("DATA_PIPELINE_DATA_ROOT"),
                        help="runtime root containing data-pipeline/ (default: $DATA_PIPELINE_DATA_ROOT)")
    parser.add_argument("--field", help="one field id (default: every field)")
    parser.add_argument("--out-dir", help="write results here instead of replacing files (for testing)")
    parser.add_argument("--dry-run", action="store_true", help="check inputs and report; write nothing")
    args = parser.parse_args(argv)
    if not args.data_root:
        parser.error("set DATA_PIPELINE_DATA_ROOT or pass --data-root")
    root = Path(args.data_root).expanduser() / "data-pipeline"
    manifests = sorted(root.glob(
        f"growers/*/farms/*/fields/{args.field or '*'}/satellite/sentinel/manifest.json"))
    if not manifests:
        raise SystemExit(f"no Sentinel manifests found under {root}")

    # Check every scene before writing anything, so a bad input cannot leave a half-done mix.
    jobs, problems = [], []
    for manifest in manifests:
        for year in json.loads(manifest.read_text()).get("years", []):
            for scene in year.get("scenes", []):
                if scene.get("status") != "complete":
                    continue
                try:
                    offset = sentinel_offset_dn(scene.get("scene_id", ""))
                    bands = []
                    for key in ("red", "nir", "scl"):
                        band = root / scene["raw_tiffs"][key]
                        if not band.stem.endswith("_epsg4326"):  # the pipeline computes on these
                            band = band.with_name(f"{band.stem}_epsg4326.tif")
                        if not band.exists():
                            raise FileNotFoundError(band)
                        bands.append(band)
                    jobs.append((scene, offset, bands, root / scene["ndvi_tif"]))
                except (KeyError, ValueError, FileNotFoundError) as exc:
                    problems.append(f"{manifest}: {scene.get('scene_date')}: {exc}")
    if problems:
        raise SystemExit("nothing written; fix these inputs first:\n" + "\n".join(problems))

    counts = collections.Counter(offset for _, offset, _, _ in jobs)
    print(f"{len(manifests)} fields, {len(jobs)} scenes; offset to subtract -> "
          + ", ".join(f"{k}: {v} scenes" for k, v in sorted(counts.items())))
    if args.dry_run:
        return
    for scene, _, bands, target in jobs:
        if args.out_dir:
            target = Path(args.out_dir).expanduser() / target.relative_to(root)
        temp = target.with_name(target.stem + ".tmp.tif")
        compute_sentinel_ndvi(*bands, temp, scene_id=scene["scene_id"])
        temp.replace(target)
    print(f"recalculated {len(jobs)} NDVI files")


if __name__ == "__main__":
    main()
