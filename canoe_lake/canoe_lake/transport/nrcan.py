"""NRCan transport sources: CEUD transportation tables and Fuel Consumption Ratings.

Ported from canoe-transportation's src/fetching/nrcan_ceud.py at 01735f1.
"""

from __future__ import annotations

import math
import re
import unicodedata
from pathlib import Path

import pandas as pd

from canoe_lake.transport import regions
from canoe_lake.transport.common import TransportSilverError, require_columns, rules


def _clean_label(value: object, spec: dict) -> str | None:
    if value is None or (isinstance(value, float) and math.isnan(value)) or pd.isna(value):
        return None
    if str(value).strip().lower() in set(spec["null_labels"]):
        return None
    text = str(value).translate(str.maketrans("", "", str(spec["remove_label_characters"])))
    text = unicodedata.normalize("NFKD", text)
    allowed = str(spec["allowed_label_characters"])
    cleaned = "".join(char for char in text if char.isalnum() or char in allowed)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned or None


def _extract_unit(raw_series: object) -> str | None:
    matches = re.findall(r"\(([^()]*)\)", str(raw_series))
    if not matches:
        return None
    return matches[-1].strip() or None


def _prefix_table_labels(series: pd.Series, table_label, markers) -> pd.Series:
    """Prefix Activity / Energy Intensity / Energy Use rows with the table label, as transport does.

    Table 36 has two labels (Medium Trucks, Heavy Trucks); its Activity and Energy
    Intensity rows alternate between them.
    """
    labels, activity, intensity = [], 0, 0
    label_list = table_label if isinstance(table_label, list) else None
    for raw in series:
        value = str(raw)
        if not any(marker in value for marker in markers):
            labels.append(value)
            continue
        if label_list:
            if "Activity" in value:
                prefix = label_list[activity % len(label_list)]
                activity += 1
            elif "Energy Intensity" in value:
                prefix = label_list[intensity % len(label_list)]
                intensity += 1
            else:
                prefix = label_list[0]
        else:
            prefix = table_label
        labels.append(f"{prefix}|{value}")
    return pd.Series(labels, index=series.index)


def normalize_ceud_table(raw: pd.DataFrame, *, table_id: int, table_label, spec: dict) -> pd.DataFrame:
    """One CEUD sheet in long form (nrcan_ceud.normalize_ceud_dataframe)."""
    if raw.shape[1] < 3:
        raise TransportSilverError("CEUD table has fewer than three columns")
    df = raw.copy()
    label_column = "Unnamed: 1" if "Unnamed: 1" in df.columns else df.columns[int(spec["label_column_fallback_index"])]
    df = df.drop(columns=[c for c in spec["drop_columns_if_present"] if c in df.columns])
    year_columns = {}
    for column in df.columns:
        try:
            year_columns[column] = int(str(column).strip())
        except ValueError:
            continue
    if not year_columns:
        raise TransportSilverError("CEUD table has no integer year columns")
    df = df[[label_column, *year_columns.keys()]].rename(columns=year_columns)
    df[label_column] = df[label_column].map(lambda value: _clean_label(value, spec))

    value_headers = set(spec["group_header_value_rows"].get(table_id, []))
    header, raw_series = None, []
    first_year = min(year_columns.values())
    for _, row in df.iterrows():
        label = row[label_column]
        if label is None or pd.isna(label):
            header = None
            raw_series.append(None)
        elif label in value_headers or pd.isna(row[first_year]):
            header = label
            raw_series.append(label)
        elif header is not None:
            raw_series.append(f"{header}|{label}")
        else:
            raw_series.append(label)
    df["raw_series"] = raw_series
    df = df.dropna(subset=["raw_series"])
    df = df[~df["raw_series"].str.contains(str(spec["drop_raw_series_pattern"]), case=False, na=False)]
    df = df.dropna(subset=list(year_columns.values()), how="all")
    df["raw_series"] = _prefix_table_labels(df["raw_series"], table_label, spec["table_label_prefix_markers"])

    long = df.melt(id_vars=["raw_series"], value_vars=sorted(year_columns.values()),
                   var_name="year", value_name="value")
    long["value"] = pd.to_numeric(long["value"].replace("n.a.", pd.NA), errors="coerce")
    long = long.dropna(subset=["value"])
    parts = long["raw_series"].str.split("|", n=1, expand=True)
    long["series_group"] = parts[0]
    long["series_name"] = parts[1].fillna(parts[0]) if 1 in parts else parts[0]
    long["year"] = long["year"].astype("int64")
    long["value"] = long["value"].astype("float64")
    long["unit"] = long["raw_series"].map(_extract_unit)
    return long


def read_ceud(folder: Path) -> pd.DataFrame:
    """Every CEUD transportation table in the bronze folder, provinces, ATL and Canada together.

    ``nrcan_region`` keeps NRCan's own file code: ``bct`` rows are written as BC but cover
    British Columbia and the territories."""
    ceud_file = re.compile(r"^tran_(?P<region>[a-z]+)_e_(?P<table>\d+)\.xls$")
    spec = rules("nrcan_ceud")
    frames = []
    files = sorted(p for p in folder.iterdir() if ceud_file.match(p.name))
    if not files:
        raise TransportSilverError(f"No CEUD tables in {folder}")
    for path in files:
        match = ceud_file.match(path.name)
        nrcan_code, table_id = match["region"], int(match["table"])
        labels = spec["national_tables" if nrcan_code == "ca" else "provincial_tables"]
        if table_id not in labels:
            raise TransportSilverError(f"{path.name}: table {table_id} has no configured label")
        raw = pd.read_excel(path, skiprows=int(spec["raw_excel_skiprows"]))
        if raw.empty or not any(str(c).strip().isdigit() for c in raw.columns):
            raise TransportSilverError(f"{path.name} has no data rows or year columns")
        long = normalize_ceud_table(raw, table_id=table_id, table_label=labels[table_id], spec=spec)
        label = labels[table_id]
        long.insert(0, "nrcan_region", nrcan_code)
        long.insert(1, "region_code", regions.FROM_NRCAN_FILE[nrcan_code])
        long.insert(2, "table_id", table_id)
        long.insert(3, "table_label", "|".join(label) if isinstance(label, list) else label)
        long["unit"] = long["unit"].fillna("varies")
        long["source_file"] = path.name
        frames.append(long)
    frame = pd.concat(frames, ignore_index=True)
    frame.insert(2, "is_aggregate", regions.is_aggregate(frame["region_code"]))
    return frame[["nrcan_region", "region_code", "is_aggregate", "table_id", "table_label", "raw_series", "series_group",
                  "series_name", "year", "value", "unit", "source_file"]]


def read_fuel_consumption_ratings(folder: Path) -> dict[str, pd.DataFrame]:
    """Each NRCan Fuel Consumption Ratings file as its own table (nrcan_ceud.normalize_rating_dataframe)."""
    spec = rules("nrcan_fcr")
    tables = {}
    for key, file_spec in spec["files"].items():
        path = folder / file_spec["file"]
        frame = None
        for encoding in spec["encoding_candidates"]:
            try:
                frame = pd.read_csv(path, encoding=encoding)
                break
            except UnicodeDecodeError:
                continue
        if frame is None:
            raise TransportSilverError(f"Could not decode {path.name}")
        if frame.empty:
            raise TransportSilverError(f"{path.name} has no data rows")
        frame.columns = [str(c).strip() for c in frame.columns]
        if pd.Index(frame.columns).duplicated().any():
            raise TransportSilverError(f"{path.name} has duplicate columns after trimming")
        require_columns(frame, file_spec["required_columns"], path.name)
        years = pd.to_numeric(frame["Model year"], errors="coerce")
        if years.isna().any() or (years % 1 != 0).any():
            raise TransportSilverError(f"{path.name} has invalid Model year values")
        frame["Model year"] = years.astype("int64")
        for column in file_spec["required_non_null_columns"]:
            if (frame[column].isna() | frame[column].astype(str).str.strip().eq("")).any():
                raise TransportSilverError(f"{path.name} has blank {column} values")
        frame.insert(0, "source_row", range(2, len(frame) + 2))
        tables[key] = frame
    return tables
