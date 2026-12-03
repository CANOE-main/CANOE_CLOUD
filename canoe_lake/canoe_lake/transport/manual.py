"""Reviewed manual parameter files that canoe-transportation keeps in inputs/0_manual_params.

Each file is its own bronze source. Text is kept byte-for-byte (transport selects
rows by matching the full citation text), and only the numeric columns are typed.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from canoe_lake.transport.common import TransportSilverError, rules, to_numeric_columns


def read_manual(bronze_path: Path, source: str) -> pd.DataFrame:
    spec = rules("manual")[source]
    frame = pd.read_csv(bronze_path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    expected = list(spec["columns"])
    if list(frame.columns) != expected:
        raise TransportSilverError(
            f"{bronze_path.name} columns {list(frame.columns)} differ from the expected {expected}")
    key = list(spec["unique_key"])
    if frame.duplicated(key).any():
        raise TransportSilverError(f"{bronze_path.name} has duplicate rows for key {key}")
    frame = to_numeric_columns(frame, spec.get("float_columns", []))
    frame = to_numeric_columns(frame, spec.get("integer_columns", []), integer=True)
    return frame
