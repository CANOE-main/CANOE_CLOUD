"""StatCan transport tables (20-10-0021, 20-10-0025, 23-10-0142, 23-10-0308, 34-10-0254).

Each table keeps every row the source publishes. Column names follow
canoe-transportation's statcan_tables.normalize_table (snake case, GEO becomes
``geography``), text is stripped of surrounding whitespace, and ``scaled_value``
applies the scalar factor. Transport's region and dimension filters are not applied.
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path

import pandas as pd

from canoe_lake.transport import regions
from canoe_lake.transport.common import TransportSilverError, require_columns, rules


def _snake_case(value: str) -> str:
    return re.sub(r"[^0-9A-Za-z]+", "_", value.strip()).strip("_").lower()


def _geo_level(dguid: pd.Series) -> pd.Series:
    """national, province, census_subdivision, metro_or_urban_area or other, from the DGUID."""
    text = dguid.fillna("").astype(str)
    kind = text.str[4:9]
    level = pd.Series("other", index=dguid.index, dtype="string")
    level[text.str.endswith("11124")] = "national"
    level[kind.eq("A0002")] = "province"
    level[kind.eq("A0005")] = "census_subdivision"
    level[kind.str.startswith("S050")] = "metro_or_urban_area"
    return level


def _region_codes(labels: pd.Series, dguid: pd.Series | None) -> pd.Series:
    """Lake region code for each geography: by name, then by census subdivision number, then by label suffix."""
    unique = pd.Series(labels.unique())
    by_label = dict(zip(unique, unique.map(lambda v: regions.code_for_name(v) or regions.province_in_label(v))))
    codes = labels.map(by_label)
    if dguid is not None:
        text = dguid.fillna("").astype(str)
        csd = text.str[4:9].eq("A0005")
        codes = codes.where(~csd, text.str[9:11].map(regions.FROM_STATCAN_NUMBER))
    return codes.astype("string")


def read_table(folder: Path, table: str) -> pd.DataFrame:
    spec = rules("statcan")
    table_spec = spec["tables"][table]
    product_id = table.replace("-", "")[:8]
    archive_path = folder / f"{product_id}-eng.zip"
    with zipfile.ZipFile(archive_path) as archive:
        member = f"{product_id}.csv"
        if member not in archive.namelist():
            raise TransportSilverError(f"{archive_path.name} has no {member}")
        with archive.open(member) as handle:
            raw = pd.read_csv(handle, low_memory=False, dtype={"DGUID": "string"})
    require_columns(raw, table_spec["required_columns"], member)
    for column in raw.columns:
        if pd.api.types.is_string_dtype(raw[column]) or raw[column].dtype == object:
            raw[column] = raw[column].map(lambda v: v.strip() if isinstance(v, str) else v)

    freight = table_spec.get("freight", False)
    renames = {"REF_DATE": "reference_period", "GEO": "geography_origin_of_shipments" if freight else "geography",
               "UOM": "units", "VALUE": "value", "SCALAR_FACTOR": "scalar_factor"}
    frame = raw.rename(columns={c: _snake_case(str(c)) for c in raw.columns} | renames)
    frame["reference_period"] = frame["reference_period"].astype(str)
    frame["value"] = pd.to_numeric(frame["value"], errors="coerce").astype("float64")
    multipliers = {k.lower(): float(v) for k, v in spec["scalar_factor_multipliers"].items()}
    scalar = frame["scalar_factor"].fillna("units").astype(str).str.strip().str.lower()
    unknown = sorted(set(scalar) - set(multipliers))
    if unknown:
        raise TransportSilverError(f"Unknown StatCan scalar factors in {table}: {unknown}")
    frame["scalar_multiplier"] = scalar.map(multipliers).astype("float64")
    frame["scaled_value"] = frame["value"] * frame["scalar_multiplier"]
    frame.insert(0, "table_id", table)
    frame.insert(1, "product_id", int(product_id))

    if freight:
        frame["origin_region_code"] = _region_codes(frame["geography_origin_of_shipments"], None)
        frame["destination_region_code"] = _region_codes(frame["geography_destination_of_shipments"], None)
    else:
        frame["geo_level"] = _geo_level(frame["dguid"])
        frame["region_code"] = _region_codes(frame["geography"], frame["dguid"])
        # "British Columbia and the Territories" (20-10-0021) has no DGUID but is a province-level row.
        frame.loc[frame["geography"].eq("British Columbia and the Territories"), "geo_level"] = "province"
        frame["is_aggregate"] = regions.is_aggregate(frame["region_code"])
    return frame


def _drop_province_names(frame: pd.DataFrame) -> pd.DataFrame:
    """Drop ``geography`` when every value is just a province, territory or Canada name: ``region_code`` says it."""
    if frame["geography"].map(regions.code_for_name).notna().all():
        return frame.drop(columns="geography")
    return frame


def read_split_by_level(folder: Path, table: str, name: str) -> dict[str, pd.DataFrame]:
    """Canada and province rows as ``name``; everything below province level as ``name``_subprovincial."""
    frame = read_table(folder, table)
    top = frame["geo_level"].isin(["national", "province"])
    return {name: _drop_province_names(frame.loc[top].reset_index(drop=True)),
            "subprovincial": frame.loc[~top].reset_index(drop=True)}


def read_province_table(folder: Path, table: str) -> pd.DataFrame:
    """A table published only for Canada, provinces and territories, with codes instead of names."""
    return _drop_province_names(read_table(folder, table))
