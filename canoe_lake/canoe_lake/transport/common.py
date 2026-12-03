"""Shared helpers for the transport silver transformers."""

from __future__ import annotations

import math
from functools import lru_cache
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

CONFIG_PATH = Path(__file__).resolve().parents[2] / "transport_silver.yaml"


class TransportSilverError(ValueError):
    """A bronze file no longer has the structure its parser expects."""


@lru_cache(maxsize=1)
def _load_config() -> dict[str, Any]:
    with open(CONFIG_PATH, "r", encoding="utf-8") as handle:
        return yaml.safe_load(handle) or {}


def rules(name: str) -> dict[str, Any]:
    """Parsing rules for one source from transport_silver.yaml."""
    config = _load_config()
    if name not in config:
        raise KeyError(f"transport_silver.yaml has no section {name!r}")
    return config[name]


def require_columns(frame: pd.DataFrame, required, context: str) -> None:
    missing = [column for column in required if column not in frame.columns]
    if missing:
        raise TransportSilverError(f"{context} is missing columns {missing}; has {list(frame.columns)}")


def require_files(folder: Path, names, context: str) -> None:
    missing = [name for name in names if not (folder / name).is_file()]
    if missing:
        raise TransportSilverError(f"{context} is missing files {missing} in {folder}")


def worksheet(workbook, name: str, context: str):
    """A named worksheet, or a clear error listing the sheets that do exist."""
    if name not in workbook.sheetnames:
        raise TransportSilverError(f"{context} is missing worksheet {name!r}; it has {workbook.sheetnames}")
    return workbook[name]


def numeric(value: object, *, context: str, minimum: float | None = None,
            maximum: float | None = None) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise TransportSilverError(f"{context} is not numeric: {value!r}") from exc
    if not math.isfinite(number):
        raise TransportSilverError(f"{context} is not finite: {value!r}")
    if minimum is not None and number < minimum:
        raise TransportSilverError(f"{context} is below {minimum}: {number}")
    if maximum is not None and number > maximum:
        raise TransportSilverError(f"{context} is above {maximum}: {number}")
    return number


def to_numeric_columns(frame: pd.DataFrame, columns, *, integer: bool = False) -> pd.DataFrame:
    """Convert text columns to numbers; blank text becomes missing, anything else non-numeric raises."""
    for column in columns:
        if column not in frame.columns:
            continue
        text = frame[column].astype("string").str.strip().replace("", pd.NA)
        values = pd.to_numeric(text, errors="raise")
        frame[column] = values.astype("Int64") if integer else values.astype("float64")
    return frame
