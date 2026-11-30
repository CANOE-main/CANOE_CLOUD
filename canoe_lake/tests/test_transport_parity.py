"""Parity between transport silver and canoe-transportation's own normalized output.

Opt-in: set CANOE_TRANSPORT_INTERIM to a transport ``inputs/1_interim`` folder that was
built from this lake's bronze, and CANOE_TRANSPORT_REPO to a canoe-transportation
checkout (for its manual parameter files). See canoe_lake/README.md ("Transport silver
parity") for how to build that folder. Each test runs the silver transformer on the
newest catalogued bronze row and compares the values transport reads.

Expected differences are mapped explicitly here: lake region codes (NLLAB, PEI) against
transport's NL and PE, and silver keeping rows that transport's scenario filters drop.
"""

import os
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

INTERIM = os.environ.get("CANOE_TRANSPORT_INTERIM")
REPO = os.environ.get("CANOE_TRANSPORT_REPO")
pytestmark = pytest.mark.skipif(not INTERIM, reason="CANOE_TRANSPORT_INTERIM is not set")

TO_TRANSPORT_REGION = {"NLLAB": "NL", "PEI": "PE"}


def silver(name: str):
    """Run one registered transformer on its newest catalogued bronze row."""
    import duckdb

    from canoe_lake.catalog import CATALOG_DB_PATH, PROJECT_ROOT
    from canoe_lake.silver import SILVER_TRANSFORMERS
    import canoe_lake.transformers  # noqa: F401  (registers everything)

    if not CATALOG_DB_PATH.is_file():
        pytest.skip("no lake catalog")
    info = SILVER_TRANSFORMERS[name]
    with duckdb.connect(str(CATALOG_DB_PATH), read_only=True) as connection:
        row = connection.execute(
            "SELECT file_path FROM bronze_sources WHERE source_name = ? ORDER BY collection_date DESC LIMIT 1",
            [info["bronze_source"]],
        ).fetchone()
    if row is None:
        pytest.skip(f"no bronze row for {info['bronze_source']}")
    return info["func"](PROJECT_ROOT / row[0])


def interim(relative: str) -> pd.DataFrame:
    path = Path(INTERIM) / relative
    if not path.is_file():
        pytest.skip(f"transport output {relative} is not in CANOE_TRANSPORT_INTERIM")
    return pd.read_csv(path, low_memory=False)


def assert_same(left: pd.DataFrame, right: pd.DataFrame, keys, values, *, rtol=1e-12):
    """Same key set, and equal values per key (to 1e-12, which allows for transport's CSV round trip)."""
    left = left[keys + values].sort_values(keys).reset_index(drop=True)
    right = right[keys + values].sort_values(keys).reset_index(drop=True)
    assert len(left) == len(right), f"row counts differ: silver {len(left)}, transport {len(right)}"
    for key in keys:
        assert left[key].astype(str).tolist() == right[key].astype(str).tolist(), f"keys differ in {key}"
    for value in values:
        a, b = left[value], right[value]
        if pd.api.types.is_numeric_dtype(a) and pd.api.types.is_numeric_dtype(b):
            np.testing.assert_allclose(a.to_numpy(float), b.to_numpy(float), rtol=rtol, atol=0, equal_nan=True,
                                       err_msg=value)
        else:
            assert a.fillna("").astype(str).tolist() == b.fillna("").astype(str).tolist(), value


# --- Manual parameters ----------------------------------------------------------------

MANUAL_FILES = {
    "transport_manual_chargers": "charger_parameters.csv",
    "transport_manual_cost_invest": "cost_invest_multipliers.csv",
    "transport_manual_cost_variable": "cost_variable_multipliers.csv",
    "transport_manual_efficiency": "efficiency_multipliers.csv",
    "transport_manual_lifetimes": "lifetime_process.csv",
    "transport_manual_capacity_to_activity": "capacity_to_activity.csv",
}


@pytest.mark.parametrize("name,filename", MANUAL_FILES.items())
def test_manual_parameters_match_transport_files(name, filename):
    if not REPO:
        pytest.skip("CANOE_TRANSPORT_REPO is not set")
    expected = pd.read_csv(Path(REPO) / "inputs/0_manual_params" / filename, dtype=str, keep_default_na=False,
                           encoding="utf-8-sig")
    actual = silver(name)
    assert list(actual.columns) == list(expected.columns)
    for column in expected.columns:
        if pd.api.types.is_numeric_dtype(actual[column]):
            np.testing.assert_allclose(actual[column].astype(float).to_numpy(),
                                       pd.to_numeric(expected[column].replace("", np.nan)).to_numpy(float),
                                       equal_nan=True, err_msg=column)
        else:
            assert actual[column].tolist() == expected[column].tolist(), column
