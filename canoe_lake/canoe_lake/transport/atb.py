"""NLR Transportation ATB 2024 and ANL Autonomie/BEAN 2022.

Ported from canoe-transportation's src/fetching/nlr_atb_autonomie.py at 01735f1.
ATB: every CSV in the archive becomes a table, except output/vehicles_fuels.csv
(258 MB, the join of vehicles.csv and fuels.csv, which are both kept). Transport's
PHEV utility-weighted efficiency is a derived modelling product and is not silver.
"""

from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path, PurePosixPath

import pandas as pd
from openpyxl import load_workbook
from openpyxl.utils.cell import column_index_from_string, range_boundaries

from canoe_lake.transport.common import TransportSilverError, require_columns, rules, worksheet


def _vehicles(frame: pd.DataFrame, spec: dict) -> pd.DataFrame:
    """output/vehicles.csv with typed year/value and transport's effective trajectory.

    ``scenario`` is ATB's own label. ``trajectory`` relabels the publisher's Constant
    rows for three vocational classes as Conservative, which is how ATB documents
    them (nlr_atb_autonomie.normalize_vehicles).
    """
    require_columns(frame, spec["vehicles_required_columns"], "ATB vehicles.csv")
    found = set(frame["scenario"].dropna().astype(str))
    if found != set(spec["expected_trajectories"]):
        raise TransportSilverError(f"ATB vehicle trajectories changed: {sorted(found)}")
    frame["year"] = pd.to_numeric(frame["year"], errors="raise").astype("int64")
    frame["value"] = pd.to_numeric(frame["value"], errors="coerce").astype("float64")
    frame["trajectory"] = frame["scenario"].astype("string")
    for alias in spec["trajectory_aliases"]:
        mask = frame["scenario"].eq(alias["source_trajectory"]) & frame["vehicle_class"].isin(alias["vehicle_classes"])
        frame.loc[mask, "trajectory"] = alias["trajectory"]
    return frame


def _vmt_mdhd(frame: pd.DataFrame) -> pd.DataFrame:
    """Unpivot the numeric age columns (nlr_atb_autonomie.normalize_vmt_mdhd)."""
    ages = [c for c in frame.columns if re.fullmatch(r"[0-9]+", str(c))]
    values = sorted(int(a) for a in ages)
    if not values or values != list(range(values[0], values[-1] + 1)):
        raise TransportSilverError(f"ATB vmt_mdhd.csv age columns are not contiguous: {values}")
    ids = [c for c in frame.columns if c not in ages]
    long = frame.melt(id_vars=ids, value_vars=ages, var_name="year_index", value_name="vmt_mi")
    long["year_index"] = long["year_index"].astype("int64")
    long["vmt_mi"] = pd.to_numeric(long["vmt_mi"], errors="raise").astype("float64")
    return long


def read_atb(path: Path) -> dict[str, pd.DataFrame]:
    spec = rules("atb")
    tables: dict[str, pd.DataFrame] = {}
    with zipfile.ZipFile(path) as archive:
        names = [n for n in archive.namelist() if not n.endswith("/")]
        for name in names:
            member = PurePosixPath(name)
            if name in spec["skip_members"]:
                continue
            key = f"{member.parent.name}_{member.stem}"
            if member.suffix == ".csv":
                with archive.open(name) as handle:
                    frame = pd.read_csv(handle, low_memory=False)
                if name == spec["vehicles_member"]:
                    frame = _vehicles(frame, spec)
                elif name == spec["vmt_mdhd_member"]:
                    frame = _vmt_mdhd(frame)
                elif name == spec["vmt_ldv_member"]:
                    frame = frame.rename(columns={"vmt(mi)": "vmt_mi"})
                tables[key] = frame
            elif member.suffix == ".xlsx":
                workbook = pd.ExcelFile(io.BytesIO(archive.read(name)), engine="openpyxl")
                for sheet in workbook.sheet_names:
                    tables[f"{key}_{sheet}"] = pd.read_excel(workbook, sheet_name=sheet)
            else:
                raise TransportSilverError(f"Unexpected ATB archive member {name}")
    expected = set(spec["expected_tables"])
    if set(tables) != expected:
        raise TransportSilverError(
            f"ATB archive tables changed: missing {sorted(expected - set(tables))}, new {sorted(set(tables) - expected)}")
    return tables


def read_bean_coefficients(path: Path) -> pd.DataFrame:
    """MD/HD maintenance coefficients from the BEAN workbook's TCO sheet (extract_bean_coefficients)."""
    spec = rules("anl_bean")
    with zipfile.ZipFile(path) as archive:
        content = archive.read(spec["workbook_member"])
    workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True, keep_vba=True)
    try:
        sheet = worksheet(workbook, spec["sheet"], "BEAN workbook")
        min_col, min_row, max_col, max_row = range_boundaries(spec["range"])
        header = int(spec["header_row"])
        for column, label in spec["vehicle_class_columns"].items():
            if not min_col <= column_index_from_string(column) <= max_col:
                raise TransportSilverError(f"BEAN column {column} is outside {spec['range']}")
            if sheet[f"{column}{header}"].value != label:
                raise TransportSilverError(f"BEAN header changed at {column}{header}")
        records = []
        for key, block in spec["blocks"].items():
            first, last = block["rows"]
            if sheet[f"{spec['label_column']}{first}"].value != block["source_label"]:
                raise TransportSilverError(f"BEAN label changed at {spec['label_column']}{first}")
            powertrains = [sheet[f"{spec['powertrain_column']}{r}"].value for r in range(first, last + 1)]
            if powertrains != list(spec["expected_powertrains"]):
                raise TransportSilverError(f"BEAN powertrains changed for {key}: {powertrains}")
            for row, powertrain in zip(range(first, last + 1), powertrains, strict=True):
                for column, vehicle_class in spec["vehicle_class_columns"].items():
                    value = sheet[f"{column}{row}"].value
                    try:
                        number = float(value)
                    except (TypeError, ValueError) as exc:
                        raise TransportSilverError(f"BEAN value at {column}{row} is not numeric: {value!r}") from exc
                    records.append({"coefficient_key": key, "source_coefficient_label": block["source_label"],
                                    "vehicle_powertrain": str(powertrain), "vehicle_class": vehicle_class,
                                    "value": number, "source_row": row, "source_column": column})
    finally:
        workbook.close()
    frame = pd.DataFrame(records)
    frame["source_workbook"] = PurePosixPath(spec["workbook_member"]).name
    frame["source_sheet"] = spec["sheet"]
    frame["source_range"] = spec["range"]
    return frame
