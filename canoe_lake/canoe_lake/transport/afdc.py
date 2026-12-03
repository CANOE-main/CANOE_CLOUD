"""AFDC Canadian electric charging station snapshots.

Ported from canoe-transportation's afdc_charger_stations.normalize_station_inventory
at 01735f1. Every station field is kept (lists and objects as JSON text); the EVSE
port counts are reconciled with the response totals as transport does. Transport's
per-province and per-type summaries are aggregations and are left to consumers.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pandas as pd

from canoe_lake.transport import regions
from canoe_lake.transport.common import TransportSilverError, rules

SNAPSHOT_FILE = re.compile(r"^canada_(?P<scope>.+)_(?P<date>\d{4}-\d{2}-\d{2})\.json$")


def _count(value: object, context: str, *, nullable: bool = False) -> int:
    if value is None and nullable:
        return 0
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise TransportSilverError(f"AFDC {context} is not a non-negative integer: {value!r}")
    return value


def read_snapshot(path: Path, spec: dict) -> pd.DataFrame:
    payload = json.loads(path.read_bytes())
    stations = payload.get("fuel_stations") if isinstance(payload, dict) else None
    if not isinstance(stations, list) or not stations:
        raise TransportSilverError(f"{path.name} lacks a fuel_stations inventory")
    if len(stations) != _count(payload.get("total_results"), "total_results"):
        raise TransportSilverError(f"{path.name} station inventory is truncated")
    if payload.get("warnings"):
        raise TransportSilverError(f"{path.name} reports coverage warnings: {payload['warnings']}")
    rows, ids = [], set()
    for station in stations:
        station_id = _count(station.get("id"), "station id")
        if not station_id or station_id in ids:
            raise TransportSilverError(f"{path.name}: station ids must be positive and unique")
        ids.add(station_id)
        for field, expected in (("country", "CA"), ("fuel_type_code", "ELEC"), ("status_code", "E")):
            if station.get(field) != expected:
                raise TransportSilverError(f"{path.name}: station {station_id} has {field}={station.get(field)!r}")
        if station.get("access_code") not in {"public", "private"}:
            raise TransportSilverError(f"{path.name}: station {station_id} has an unknown access code")
        if station.get("state") not in regions.FROM_POSTAL:
            raise TransportSilverError(f"{path.name}: station {station_id} has an unknown province")
        if station.get("maximum_vehicle_class") not in {None, "LD", "MD", "HD"}:
            raise TransportSilverError(f"{path.name}: station {station_id} has an unknown vehicle class")
        if station.get("ev_other_evse") not in {None, ""}:
            raise TransportSilverError(f"{path.name}: station {station_id} reports unallocated other EVSE")
        row = {key: (json.dumps(value, sort_keys=True, ensure_ascii=False) if isinstance(value, (list, dict))
                     else value) for key, value in station.items()}
        missing = [field for field in spec["port_fields"].values() if field not in station]
        if missing:
            raise TransportSilverError(f"{path.name}: station {station_id} lacks native fields {missing}")
        counts = {column: _count(station[field], field, nullable=True)
                  for column, field in spec["port_fields"].items()}
        if sum(counts.values()) <= 0:
            raise TransportSilverError(f"{path.name}: station {station_id} has no known EVSE ports")
        rows.append({**row, **counts, "charging_ports": sum(counts.values())})
    frame = pd.DataFrame(rows).rename(columns={"id": "station_id"}).sort_values("station_id").reset_index(drop=True)
    electricity = payload.get("station_counts", {}).get("fuels", {}).get("ELEC", {})
    if _count(electricity.get("total"), "port total") != int(frame["charging_ports"].sum()):
        raise TransportSilverError(f"{path.name}: station ports do not reconcile with the response total")
    if _count(electricity.get("stations", {}).get("total"), "station total") != len(frame):
        raise TransportSilverError(f"{path.name}: station count does not reconcile with the response total")
    match = SNAPSHOT_FILE.match(path.name)
    frame.insert(1, "snapshot", match["scope"])
    frame.insert(2, "as_of", pd.Timestamp(match["date"]).date())
    frame.insert(3, "region_code", frame["state"].map(regions.FROM_POSTAL))
    frame = frame.drop(columns="state")  # region_code replaces AFDC's postal code
    return frame


def read_afdc(folder: Path) -> dict[str, pd.DataFrame]:
    """One table per snapshot file, keyed by scope and date (e.g. public_2025_12_31)."""
    spec = rules("afdc")
    tables = {}
    for path in sorted(folder.glob("canada_*.json")):
        match = SNAPSHOT_FILE.match(path.name)
        if not match:
            raise TransportSilverError(f"Unexpected AFDC file {path.name}")
        tables[f"{match['scope']}_{match['date'].replace('-', '_')}"] = read_snapshot(path, spec)
    if not tables:
        raise TransportSilverError(f"No AFDC snapshots in {folder}")
    return tables
