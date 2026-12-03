"""Technology-growth research evidence: HATCH and EAFO Norway.

Ported from canoe-transportation's src/fetching/technology_growth_evidence.py at 01735f1.
Transport uses these only in an opt-in diagnostic.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from canoe_lake.transport.common import TransportSilverError, require_columns, require_files, rules


# --- EAFO Norway ----------------------------------------------------------------------

def read_eafo(folder: Path) -> pd.DataFrame:
    """Norway fleet, registrations and shares by vehicle class (technology_growth_evidence.normalize_eafo).

    EAFO's figures for the year the files were downloaded are partial, so ``complete_year``
    is false from that year on. The year comes from the bronze folder's collection date
    (``data-lake/bronze/{date}/eafo``).
    """
    spec = rules("eafo")
    try:
        snapshot_year = date.fromisoformat(folder.parent.name).year
    except ValueError as exc:
        raise TransportSilverError(f"EAFO folder {folder} is not inside a dated bronze folder") from exc
    frames = []
    for vehicle_class, suffix in spec["vehicle_classes"].items():
        for quantity, stem in spec["quantities"].items():
            name = stem.format(suffix=suffix) + ".csv"
            require_files(folder, [name], "EAFO")
            wide = pd.read_csv(folder / name)
            if "YEAR" not in wide or not {"BEV", "PHEV", "H2", "CNG"}.issubset(wide):
                raise TransportSilverError(f"Unexpected EAFO export schema: {name}")
            if wide.YEAR.duplicated().any():
                raise TransportSilverError(f"Duplicate EAFO year in {name}")
            long = wide.melt(id_vars="YEAR", var_name="powertrain", value_name="value").rename(
                columns={"YEAR": "year"})
            long["value"] = pd.to_numeric(long.value, errors="raise").astype("float64")
            long["year"] = pd.to_numeric(long.year, errors="raise").astype("int64")
            share = quantity.endswith("share")
            if long.value.lt(0).any() or (share and long.value.gt(100).any()):
                raise TransportSilverError(f"EAFO values out of range in {name}")
            long.insert(0, "source_file", name)
            long["raw_row"] = np.tile(np.arange(len(wide)) + 2, len(wide.columns) - 1)
            long["vehicle_class"] = vehicle_class
            long["quantity"] = quantity
            long["unit"] = "percent" if share else "vehicles"
            long["country"] = "NOR"
            long["complete_year"] = long.year.lt(snapshot_year)
            frames.append(long)
    frame = pd.concat(frames, ignore_index=True)
    return frame.sort_values(["vehicle_class", "quantity", "powertrain", "year"]).reset_index(drop=True)


# --- HATCH ----------------------------------------------------------------------------

def normalize_hatch(path: Path, release: str) -> pd.DataFrame:
    """Long observations over each series' observed span (technology_growth_evidence.normalize_hatch)."""
    wide = pd.read_csv(path, low_memory=False).copy()
    region = "Country Code" if "Country Code" in wide else "Region"
    require_columns(wide, ["ID", region, "Technology Name", "Metric", "Unit", "Variable", "Data Source"], path.name)
    if wide.ID.isna().any() or wide.ID.duplicated().any():
        raise TransportSilverError(f"HATCH IDs are missing or duplicated in {path.name}")
    years = [c for c in wide if re.fullmatch(r"\d{4}", c)]
    if not years:
        raise TransportSilverError(f"HATCH has no observation years in {path.name}")
    wide["raw_row"] = np.arange(len(wide)) + 2
    rename = {
        "ID": "native_id", region: "country", "Country Name": "country_name",
        "Technology Name": "technology", "Metric": "metric", "Unit": "unit",
        "Variable": "variable", "Data Source": "native_source", "Spatial Scale": "spatial_scale",
    }
    meta = [c for c in rename if c in wide] + ["raw_row"]
    long = wide.melt(id_vars=meta, value_vars=years, var_name="year", value_name="value").rename(columns=rename)
    long["year"] = long.year.astype(int)
    long["value"] = pd.to_numeric(long.value, errors="raise")
    if np.isinf(long.value.to_numpy(dtype=float)).any():
        raise TransportSilverError(f"HATCH contains infinite values in {path.name}")
    observed = long.dropna(subset=["value"]).groupby("native_id").year.agg(["min", "max"])
    long = long.join(observed, on="native_id")
    long = long.loc[long.year.ge(long["min"]) & long.year.le(long["max"])].drop(columns=["min", "max"])
    long["release"] = release
    long["series_id"] = release + ":" + long.native_id.astype(str)
    long["observation_status"] = np.select(
        [long.value.isna(), long.value.eq(0), long.value.lt(0)],
        ["missing", "zero", "negative"], default="observed")
    return long.sort_values(["series_id", "year"]).reset_index(drop=True)


def read_hatch(folder: Path) -> dict[str, pd.DataFrame]:
    """HATCH observations (original v1.5 and extended national releases) and published growth estimates."""
    spec = rules("hatch")
    require_files(folder, spec["files"].values(), "HATCH")
    files = spec["files"]
    estimates_original = pd.read_csv(folder / files["growth_rates_original"], encoding="utf-8-sig")
    estimates_original = estimates_original.loc[:, ~estimates_original.columns.str.startswith("Unnamed:")]
    return {
        "observations_original": normalize_hatch(folder / files["observations_original"], "original"),
        "observations_extended": normalize_hatch(folder / files["observations_extended"], "extended"),
        "growth_rates_original": estimates_original,
        "growth_characteristics_extended": pd.read_csv(folder / files["growth_characteristics_extended"]),
    }
