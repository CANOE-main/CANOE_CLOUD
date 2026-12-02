"""Plain tables: BEA deflator, FuelEconomy.gov, EPA OMEGA baseline, GCAM UCD and iZEV records.

Ported from canoe-transportation's src/fetching/ at 01735f1; each docstring names
the function it follows.
"""

from __future__ import annotations

import csv
import re
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

from canoe_lake.transport import regions
from canoe_lake.transport.common import TransportSilverError, require_columns, rules


# --- Transport Canada iZEV ------------------------------------------------------------

def read_izev(folder: Path) -> pd.DataFrame:
    """Every incentive record from every fiscal-year file (transport_canada_izev.parse_csv).

    Fully blank publisher rows are dropped. Identical rows are kept: the source has no
    transaction ID, so repeats are separate incentives.
    """
    spec = rules("izev")
    files = sorted(folder.glob(spec["file_glob"]))
    if not files:
        raise TransportSilverError(f"No iZEV CSV files in {folder}")
    frames = []
    for path in files:
        # pandas renames repeated headers ("Vehicle Year.1"), so check the physical header first.
        with path.open(encoding="utf-8-sig", newline="") as handle:
            header = [name.strip() for name in next(csv.reader(handle), [])]
        if not header or len(header) != len(set(header)):
            raise TransportSilverError(f"{path.name} has empty or duplicate column names")
        raw = pd.read_csv(path, encoding="utf-8-sig", dtype=str, skip_blank_lines=False)
        raw.columns = raw.columns.str.strip()
        require_columns(raw, spec["required_columns"], path.name)
        stripped = raw.fillna("").apply(lambda column: column.str.strip())
        blank = stripped.eq("").all(axis=1)
        records = stripped.loc[~blank].copy()
        if records[spec["required_columns"]].eq("").any().any():
            raise TransportSilverError(f"{path.name} has incomplete non-blank records")
        records.insert(0, "source_file", path.name)
        records.insert(1, "source_row", (records.index + 2).astype("int64"))
        frames.append(records)
    frame = pd.concat(frames, ignore_index=True)

    if not frame["Purchase or Lease"].isin(["Purchase", "Lease"]).all():
        raise TransportSilverError("iZEV contains unknown purchase/lease categories")
    request = pd.to_datetime(frame["Incentive Request Date"], format="%Y-%m-%d", errors="coerce")
    if request.isna().any():
        raise TransportSilverError("iZEV contains invalid incentive request dates")
    frame["request_date"] = request.dt.date
    for column in ("Calendar Year", "Vehicle Year"):
        values = pd.to_numeric(frame[column], errors="coerce")
        if values.isna().any() or values.mod(1).ne(0).any():
            raise TransportSilverError(f"iZEV contains invalid {column} values")
        frame[column] = values.astype("int64")
    if frame["Vehicle Year"].lt(1900).any():
        raise TransportSilverError("iZEV contains invalid Vehicle Year values")
    if frame["Calendar Year"].ne(request.dt.year).any():
        raise TransportSilverError("iZEV Calendar Year disagrees with its request date")
    for column, code_column in (("Recipient Province/Territory", "recipient_region_code"),
                                ("Dealership Province/Territory", "dealership_region_code")):
        frame[code_column] = regions.codes_for_names(frame[column])
        unknown = sorted(frame.loc[frame[code_column].isna() & frame[column].ne(""), column].unique())
        if unknown:
            raise TransportSilverError(f"iZEV has unmapped provinces in {column}: {unknown}")
    # The codes replace the long province names.
    frame = frame.drop(columns=["Recipient Province/Territory", "Dealership Province/Territory"])
    frame["powertrain"] = frame[spec["powertrain_column"]].str.lower()
    if not frame["powertrain"].isin(["bev", "phev", "fcev"]).all():
        raise TransportSilverError("iZEV contains unknown propulsion types")
    return frame


# --- EPA OMEGA baseline ---------------------------------------------------------------

def read_epa_omega(path: Path) -> pd.DataFrame:
    """The registered plug-in extract with typed identity and sales (epa_omega_baseline.normalize_baseline)."""
    spec = rules("epa_omega")
    frame = pd.read_csv(path)
    require_columns(frame, spec["columns"], path.name)
    if frame.source_row_id.isna().any() or frame.source_row_id.duplicated().any():
        raise TransportSilverError("OMEGA source_row_id is missing or duplicated")
    for column in ("source_row_id", "sales"):
        values = pd.to_numeric(frame[column], errors="raise")
        if not np.isfinite(values).all() or (values < 0).any() or (values % 1 != 0).any():
            raise TransportSilverError(f"OMEGA {column} must hold non-negative integers")
        frame[column] = values.astype("int64")
    return frame.sort_values("source_row_id").reset_index(drop=True)


# --- GCAM, BEA, FuelEconomy.gov -------------------------------------------------------

def read_gcam(path: Path) -> pd.DataFrame:
    """The whole UCD transport table in long form, one row per series and year.

    Transport (assorted_sources.normalize_gcam) keeps only Canadian motorcycles.
    """
    spec = rules("gcam")
    frame = pd.read_csv(path, comment="#")
    require_columns(frame, spec["id_columns"], path.name)
    years = [c for c in frame.columns if re.fullmatch(r"\d{4}", c)]
    if [int(y) for y in years] != list(spec["expected_years"]):
        raise TransportSilverError(f"GCAM year columns changed: {years}")
    # The published file repeats one series (Japan LDV_4W speed) four times with identical
    # values. Identical repeats are kept as published; conflicting ones are an error.
    repeated = frame.duplicated(spec["id_columns"], keep=False)
    if frame.loc[repeated].drop_duplicates().duplicated(spec["id_columns"]).any():
        raise TransportSilverError("GCAM has conflicting values for the same series")
    frame["source_row"] = np.arange(len(frame)) + 7  # 5 comment lines and the header precede the data
    long = frame.melt(id_vars=list(spec["id_columns"]) + ["source_row"], value_vars=years,
                      var_name="year", value_name="value")
    long["year"] = long.year.astype("int64")
    long["value"] = pd.to_numeric(long.value, errors="raise").astype("float64")
    return long.sort_values(list(spec["id_columns"]) + ["year", "source_row"]).reset_index(drop=True)


def read_bea_deflator(path: Path) -> pd.DataFrame:
    """Annual US GDP implicit price deflator (2017 = 100) from the registered ALFRED vintage."""
    frame = pd.read_csv(path)
    if frame.shape[1] != 2 or frame.columns[0] != "observation_date":
        raise TransportSilverError(f"Unexpected BEA deflator columns: {list(frame.columns)}")
    series = frame.columns[1]
    out = pd.DataFrame({
        "year": pd.to_datetime(frame["observation_date"]).dt.year.astype("int64"),
        "deflator": pd.to_numeric(frame[series], errors="raise").astype("float64"),
    })
    out["series"] = series
    if out.year.duplicated().any():
        raise TransportSilverError("BEA deflator has duplicate years")
    return out


def read_fueleconomy(path: Path) -> pd.DataFrame:
    """Every column of FuelEconomy.gov vehicles.csv (fueleconomy_vehicles reads a few of them)."""
    spec = rules("fueleconomy")
    with zipfile.ZipFile(path) as archive:
        with archive.open(spec["archive_member"]) as member:
            frame = pd.read_csv(member, low_memory=False)
    require_columns(frame, spec["required_columns"], "vehicles.csv")
    if frame.id.isna().any() or frame.id.duplicated().any():
        raise TransportSilverError("FuelEconomy.gov vehicle ids are missing or duplicated")
    years = pd.to_numeric(frame["year"], errors="raise")
    if (years % 1 != 0).any():
        raise TransportSilverError("FuelEconomy.gov model years must be integers")
    frame["year"] = years.astype("int64")
    return frame.sort_values("id", kind="stable").reset_index(drop=True)
