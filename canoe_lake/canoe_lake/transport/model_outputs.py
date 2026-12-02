"""Registered external-model outputs: the GREET vehicle-cycle result bank and RAMP-mobility runs.

Both bronze zips hold results that canoe-transportation generated once (GREET in Excel,
RAMP in its own model) and registered with a manifest. Silver keeps the results as
produced; transport's later reductions (GREET range de-duplication, RAMP hourly means)
are modelling steps left to consumers.
"""

from __future__ import annotations

import hashlib
import json
import zipfile
import io
from pathlib import Path, PurePosixPath

import pandas as pd

from canoe_lake.transport.common import TransportSilverError, rules


def _sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def read_greet(path: Path) -> dict[str, pd.DataFrame]:
    """vehicle_cycle_gases, excluded_combined_co2 and cases, checked against the bank manifest."""
    spec = rules("greet_vehicle_cycle")
    root = spec["root"]
    with zipfile.ZipFile(path) as archive:
        manifest = json.loads(archive.read(f"{root}/manifest.json"))
        contents = {name: archive.read(f"{root}/{name}") for name in manifest["files"]}
    for name, digest in manifest["files"].items():
        # The manifest hashes the producer's bytes (written on Windows); a checkout may
        # have translated line endings, so LF and CRLF forms are both accepted.
        raw = contents[name]
        if _sha256(raw) == digest:
            continue
        lf = raw.replace(b"\r\n", b"\n")
        # Only a whole-file translation counts; mixed or bare-CR line endings mean the file was edited.
        uniform = b"\r" not in lf and not (b"\r\n" in raw and b"\n" in raw.replace(b"\r\n", b""))
        if not uniform or digest not in (_sha256(lf), _sha256(lf.replace(b"\n", b"\r\n"))):
            raise TransportSilverError(f"GREET result bank file {name} differs from its manifest")
    tables = {}
    for key, name in spec["tables"].items():
        tables[key] = pd.read_csv(io.BytesIO(contents[name]), float_precision="round_trip")
    gases = tables["gases"]
    if gases["source_value"].lt(0).any() or gases["source_value"].isna().any():
        raise TransportSilverError("GREET results contain missing or negative values")
    # The LDV range a result applies to (0 for ICEV/HEV and for MD/HD trucks).
    gases["range_miles"] = 0
    for powertrain in ("phev", "bev"):
        mask = gases["family"].eq("ldv") & gases["powertrain"].eq(powertrain)
        gases.loc[mask, "range_miles"] = gases.loc[mask, f"{powertrain}_range_miles"]
    return tables


def read_ramp(path: Path) -> dict[str, pd.DataFrame]:
    """Minute-level RAMP profiles per survey, plus one row of run metadata per survey and strategy."""
    spec = rules("ramp_profiles")
    root = spec["root"]
    tables, runs = {}, []
    with zipfile.ZipFile(path) as archive:
        for survey in spec["surveys"]:
            base = f"{root}/results/{survey}"
            columns = {}
            for column, (member, native) in spec["common_profiles"].items():
                columns[column] = _read_profile(archive, f"{base}/common/{member}", native)
            for strategy in spec["strategies"]:
                columns[f"charging_kw_{strategy}"] = _read_profile(
                    archive, f"{base}/{strategy}/Charging Profiles.csv", "Charging Profile")
                meta = json.loads(archive.read(f"{base}/{strategy}/run_metadata.json"))
                preflight = meta["preflight"]
                runs.append({"survey": survey, "strategy": strategy, "mode": preflight["mode"],
                             "simulation_year": preflight["year"], "seed": preflight["seed"],
                             "nominal_users": preflight["nominal_users"],
                             "constructed_users": preflight["constructed_users"],
                             "model_revision": meta["model_revision"], "status": meta["status"]})
            index = next(iter(columns.values())).index
            if not all(series.index.equals(index) for series in columns.values()):
                raise TransportSilverError(f"RAMP {survey} profiles are not on the same minute timestamps")
            frame = pd.DataFrame(columns)
            frame.index.name = "timestamp_utc"
            tables[survey.lower()] = frame.reset_index()
    tables["runs"] = pd.DataFrame(runs)
    return tables


def _read_profile(archive: zipfile.ZipFile, member: str, native: str) -> pd.Series:
    with archive.open(member) as handle:
        frame = pd.read_csv(handle, index_col=0)
    if list(frame.columns) != [native]:
        raise TransportSilverError(f"{PurePosixPath(member).name} columns changed: {list(frame.columns)}")
    frame.index = pd.to_datetime(frame.index, utc=True)
    return frame[native].astype("float64")
