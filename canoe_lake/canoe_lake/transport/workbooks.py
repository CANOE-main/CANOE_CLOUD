"""Workbook ranges and survey tables: NHTSA CAFE survival, EIA NEMS scrappage and NHTS 2022.

Ported from canoe-transportation's src/fetching/ at 01735f1 (assorted_sources and
nhts_ldv_travel); each docstring names the function it follows.
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pandas as pd
from openpyxl import load_workbook
from openpyxl.utils.cell import column_index_from_string, range_boundaries

from canoe_lake.transport.common import TransportSilverError, numeric, rules, worksheet


# --- Workbook ranges (NHTSA CAFE, EIA NEMS) -------------------------------------------

def read_nhtsa_cafe(path: Path) -> pd.DataFrame:
    """LDV survival rates by age and class (assorted_sources.normalize_nhtsa)."""
    spec = rules("nhtsa_cafe")
    with zipfile.ZipFile(path) as archive:
        matches = [n for n in archive.namelist()
                   if not n.endswith("/") and n.casefold() == spec["workbook_member"].casefold()]
        if len(matches) != 1:
            raise TransportSilverError(f"NHTSA ZIP expected one {spec['workbook_member']!r}, got {matches}")
        workbook = load_workbook(io.BytesIO(archive.read(matches[0])), read_only=True, data_only=True)
    try:
        sheet = worksheet(workbook, spec["worksheet"], "NHTSA workbook")
        for coordinate, expected in spec["title_headers"].items():
            if sheet[coordinate].value != expected:
                raise TransportSilverError(f"NHTSA header {coordinate} changed: {sheet[coordinate].value!r}")
        min_col, min_row, max_col, max_row = range_boundaries(spec["source_range"])
        spacer, start = int(spec["spacer_row"]), int(spec["data_start_row"])
        if any(sheet.cell(row=spacer, column=c).value is not None for c in range(min_col, max_col + 1)):
            raise TransportSilverError(f"NHTSA expected blank spacer row {spacer}")
        header_row = int(spec["class_header_row"])
        for column, label in spec["class_columns"].items():
            if sheet[f"{column}{header_row}"].value != label:
                raise TransportSilverError(f"NHTSA class label {column}{header_row} changed")
        age_column = column_index_from_string(spec["age_column"])
        ages = list(range(int(spec["expected_ages"]["start"]), int(spec["expected_ages"]["end"]) + 1))
        if [sheet.cell(row=r, column=age_column).value for r in range(start, max_row + 1)] != ages:
            raise TransportSilverError("NHTSA age coverage changed")
        records = []
        for row, age in zip(range(start, max_row + 1), ages, strict=True):
            for column, label in spec["class_columns"].items():
                cell = f"{column}{row}"
                records.append({
                    "source_vehicle_class_label": label, "vehicle_age": age,
                    "survival_rate": numeric(sheet[cell].value, context=f"NHTSA {cell}", minimum=0.0, maximum=1.0),
                    "unit": spec["unit"], "archive_member": matches[0],
                    "source_worksheet": spec["worksheet"], "source_cell": cell,
                })
    finally:
        workbook.close()
    return pd.DataFrame(records).sort_values(["source_vehicle_class_label", "vehicle_age"]).reset_index(drop=True)


def read_eia_nems(path: Path) -> pd.DataFrame:
    """Heavy-truck scrappage rates by age and class (assorted_sources.normalize_nems)."""
    spec = rules("eia_nems")
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        sheet = worksheet(workbook, spec["worksheet"], "NEMS workbook")
        min_col, min_row, max_col, max_row = range_boundaries(spec["source_range"])
        header = str(sheet.cell(row=min_row, column=min_col).value).strip()
        if header != spec["age_header"]:
            raise TransportSilverError(f"NEMS age header changed: {header!r}")
        for column, label in spec["class_columns"].items():
            if sheet[f"{column}{min_row}"].value != label:
                raise TransportSilverError(f"NEMS class label {column}{min_row} changed")
        ages = list(range(int(spec["expected_ages"]["start"]), int(spec["expected_ages"]["end"]) + 1))
        if [sheet.cell(row=r, column=min_col).value for r in range(min_row + 1, max_row + 1)] != ages:
            raise TransportSilverError("NEMS age coverage changed")
        records = []
        for row, age in zip(range(min_row + 1, max_row + 1), ages, strict=True):
            for column, label in spec["class_columns"].items():
                cell = f"{column}{row}"
                records.append({
                    "source_vehicle_class_label": label, "vehicle_age": age,
                    "annual_scrappage_rate": numeric(sheet[cell].value, context=f"NEMS {cell}", minimum=0.0, maximum=1.0),
                    "unit": spec["unit"], "source_worksheet": spec["worksheet"], "source_cell": cell,
                })
    finally:
        workbook.close()
    return pd.DataFrame(records).sort_values(["source_vehicle_class_label", "vehicle_age"]).reset_index(drop=True)


# --- NHTS 2022 ------------------------------------------------------------------------

def read_nhts(folder: Path) -> dict[str, pd.DataFrame]:
    """Every column of each public-use table (nhts_ldv_travel.read_tables keeps only selected columns)."""
    spec = rules("nhts")
    tables = {}
    with zipfile.ZipFile(folder / spec["archive"]) as archive:
        for name, table in spec["tables"].items():
            with archive.open(table["member"]) as stream:
                frame = pd.read_csv(stream, encoding="utf-8-sig", low_memory=False)
            keys = list(table["keys"])
            if frame[keys].isna().any().any() or frame.duplicated(keys).any():
                raise TransportSilverError(f"NHTS {name} keys {keys} are missing or duplicated")
            tables[name] = pd.concat(
                [pd.Series(range(2, len(frame) + 2), name="source_row", index=frame.index), frame], axis=1)
    return tables
