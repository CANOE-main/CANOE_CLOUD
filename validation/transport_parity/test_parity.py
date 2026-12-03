"""Parity between transport silver and canoe-transportation's own normalized output.

Opt-in: set CANOE_TRANSPORT_INTERIM to a transport ``inputs/1_interim`` folder that was
built from this lake's bronze, and CANOE_TRANSPORT_REPO to a canoe-transportation
checkout (for its manual parameter files). README.md in this folder says how to build
that folder. Each test runs the silver transformer on the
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


# --- Plain tables ---------------------------------------------------------------------

def test_gcam_matches_transport_selection():
    expected = interim("fetched_assorted_sources/jgcri_gcam_canada_motorcycle_inputs.csv").rename(columns={
        "source_region": "UCD_region", "source_sector": "UCD_sector", "source_mode": "mode",
        "source_size_class": "size.class", "source_technology": "UCD_technology", "source_fuel": "UCD_fuel",
        "source_variable": "variable", "source_year": "year", "source_value": "value", "source_unit": "unit"})
    actual = silver("gcam_ucd_transport")
    actual = actual[actual.UCD_region.eq("Canada") & actual.UCD_sector.eq("Passenger")
                    & actual["mode"].eq("LDV_2W") & actual["size.class"].eq("Motorcycle (>250cc)")
                    & actual.variable.isin(expected.variable.unique()) & actual.value.notna()].copy()
    # Silver's source_row is the physical line in the file; transport's skips the 5 comment lines.
    actual["source_row"] = actual["source_row"] - 5
    keys = ["UCD_technology", "UCD_fuel", "variable", "year"]
    assert_same(actual, expected, keys, ["value", "unit", "source_row"])


def test_epa_omega_matches_transport():
    expected = interim("ldv_range_evidence/omega_baseline_plug_in.csv")
    actual = silver("epa_omega_baseline")
    columns = ["manufacturer_id", "vehicle_name", "model_year", "context_size_class", "reg_class_id",
               "powertrain_type", "onroad_charge_depleting_range_mi", "battery_kwh", "sales"]
    assert_same(actual, expected, ["source_row_id"], columns)


def test_izev_matches_transport():
    expected = interim("fetched_transport_canada_izev/izev_incentive_records.csv")
    actual = silver("izev_incentives")
    assert len(actual) == len(expected)
    expected_province = expected["province"].astype(str)
    actual_province = actual["recipient_region_code"].replace(TO_TRANSPORT_REGION)
    assert actual_province.tolist() == expected_province.tolist()
    assert actual["Vehicle Year"].tolist() == expected["model_year"].tolist()
    assert actual["powertrain"].tolist() == expected["powertrain"].tolist()
    assert actual["Vehicle Make"].tolist() == expected["make"].astype(str).tolist()
    assert actual["Vehicle Model"].tolist() == expected["model"].astype(str).tolist()
    assert [str(d) for d in actual["request_date"]] == expected["request_date"].tolist()
    assert actual["source_row"].tolist() == expected["source_row"].tolist()


# --- Workbook ranges ------------------------------------------------------------------

def test_nhtsa_cafe_matches_transport():
    assert_same(silver("nhtsa_cafe_survival"),
                interim("fetched_assorted_sources/nhtsa_cafe_ldv_survival_rates.csv"),
                ["source_vehicle_class_label", "vehicle_age"], ["survival_rate", "source_cell"])


def test_eia_nems_matches_transport():
    assert_same(silver("eia_nems_scrappage"),
                interim("fetched_assorted_sources/eia_nems_truck_scrappage_rates.csv"),
                ["source_vehicle_class_label", "vehicle_age"], ["annual_scrappage_rate", "source_cell"])


# --- NRCan ----------------------------------------------------------------------------

def test_nrcan_ceud_matches_transport():
    actual = silver("nrcan_ceud")
    actual = actual[actual.region_code.ne("ATL")].copy()  # transport does not use NRCan's Atlantic total
    # Transport names regions by NRCan's file code (BCT, NL, PE) and calls Canada "national".
    actual["region"] = actual.nrcan_region.str.upper().replace({"CA": "national"})
    folder = Path(INTERIM) / "fetched_nrcan_ceud_inputs"
    expected = pd.concat([pd.read_csv(p) for p in sorted(folder.glob("nrcan_ceud_transport_*.csv"))],
                         ignore_index=True)
    assert_same(actual, expected, ["region", "table_id", "raw_series", "year"],
                ["value", "unit", "series_group", "series_name", "table_label"])


FCR_FILES = {
    "battery_electric_2012_2026": "nrcan_battery_electric_vehicles_2012_2026.csv",
    "plug_in_hybrid_2012_2026": "nrcan_plug_in_hybrid_electric_vehicles_2012_2026.csv",
    "fuel_consumption_1995_2014": "nrcan_fuel_consumption_ratings_1995_2014.csv",
    "fuel_consumption_2015_2024": "nrcan_fuel_consumption_ratings_2015_2024.csv",
    "fuel_consumption_2025": "nrcan_fuel_consumption_ratings_2025.csv",
    "fuel_consumption_2026": "nrcan_fuel_consumption_ratings_2026.csv",
}


@pytest.mark.parametrize("key,filename", FCR_FILES.items())
def test_nrcan_fcr_matches_transport(key, filename):
    expected = interim(f"fetched_nrcan_fuel_consumption_ratings/{filename}")
    actual = silver("nrcan_fcr")[key]
    columns = [c for c in actual.columns if c != "source_row"]
    assert_same(actual, expected, ["source_row"], columns)


# --- StatCan --------------------------------------------------------------------------

STATCAN_FILES = {
    "statcan_20100021": "statcan_20100021_ldv_registrations_archived.csv",
    "statcan_20100025": "statcan_20100025_ldv_registrations_quarterly.csv",
    "statcan_23100308": "statcan_23100308_medium_truck_fuels.csv",
    "statcan_34100254": "statcan_34100254_bus_expected_life.csv",
    "statcan_23100142": "statcan_23100142_freight_selected_long.csv",
}


@pytest.mark.parametrize("name,filename", STATCAN_FILES.items())
def test_statcan_rows_match_transport(name, filename):
    """Every row transport selected is in silver with the same values (silver keeps all rows)."""
    expected = interim(f"fetched_statcan_transport/{filename}")
    expected["reference_period"] = expected["reference_period"].astype(str)
    expected = expected.drop_duplicates(["vector", "reference_period"])  # freight repeats rows per region
    actual = silver(name)
    if isinstance(actual, dict):
        actual = actual[name]
    keys = ["vector", "reference_period"]
    merged = expected.merge(actual, on=keys, how="left", suffixes=("_t", ""), indicator=True)
    assert merged["_merge"].eq("both").all(), "transport rows missing from silver"
    shared = [c for c in expected.columns if c in actual.columns and c not in keys
              and c not in ("cached_zip", "source_member", "table_id")]
    for column in shared:
        a, b = merged[column], merged[f"{column}_t"]
        if pd.api.types.is_numeric_dtype(a) and pd.api.types.is_numeric_dtype(b):
            np.testing.assert_allclose(a.to_numpy(float), b.to_numpy(float), equal_nan=True, err_msg=column)
        else:
            assert a.fillna("").astype(str).str.replace(r"\.0$", "", regex=True).tolist() == \
                b.fillna("").astype(str).str.replace(r"\.0$", "", regex=True).tolist(), column


# --- ATB and Autonomie ----------------------------------------------------------------

ATB_METRICS = ["Fuel Economy (mi/dge)", "Fuel Economy (mi/gge)", "Modeled Vehicle Price (2022$)", "Range (mi)",
               "Useable Energy (kWh)"]


def test_atb_vehicles_match_transport():
    expected = interim("fetched_nlr_atb_autonomie/atb_vehicles.csv")
    actual = silver("atb_transport")["output_vehicles"]
    actual = actual[actual.metric.isin(ATB_METRICS) & ~(
        actual.vehicle_powertrain.eq("Plug-in Hybrid") & actual.metric.str.startswith("Fuel Economy"))]
    keys = ["vehicle_weight_category", "vehicle_class", "vehicle_powertrain", "vehicle_detail", "metric",
            "trajectory", "year"]
    assert_same(actual, expected, keys, ["value", "reference", "fuel_category", "fuel2_category"])


def test_atb_vmt_matches_transport():
    expected = interim("fetched_nlr_atb_autonomie/atb_age_vmt.csv")
    tables = silver("atb_transport")
    actual = pd.concat([tables["input_vmt_ldv"], tables["input_vmt_mdhd"]], ignore_index=True)
    assert_same(actual, expected, ["vehicle_weight_category", "vehicle_class", "year_index"], ["vmt_mi", "reference"])


@pytest.mark.parametrize("sheet", ["class_multipliers", "powertrain_multipliers", "baseline_repair_cost",
                                   "maintenance_cost"])
def test_atb_ldv_maintenance_matches_transport(sheet):
    expected = interim(f"fetched_nlr_atb_autonomie/atb_maintenance_ldv_{sheet}.csv")
    actual = silver("atb_transport")[f"input_maintenance_ldv_{sheet}"]
    columns = [c for c in actual.columns]
    assert list(expected.columns[: len(columns)]) == columns
    assert_same(actual.reset_index().rename(columns={"index": "row"}),
                expected.reset_index().rename(columns={"index": "row"}), ["row"], columns)


def test_anl_bean_matches_transport():
    assert_same(silver("anl_bean_coefficients"),
                interim("fetched_nlr_atb_autonomie/anl_bean_mhdv_maintenance_coefficients.csv"),
                ["coefficient_key", "vehicle_powertrain", "vehicle_class"],
                ["value", "source_row", "source_column", "source_sheet", "source_range"])


# --- AFDC -----------------------------------------------------------------------------

def test_afdc_public_stations_match_transport():
    expected = interim("fetched_afdc/afdc_public_electric_stations.csv")
    actual = silver("afdc_stations")["public_2025_12_31"].copy()
    actual["province_code"] = actual["region_code"].replace(TO_TRANSPORT_REGION)
    actual["as_of"] = actual["as_of"].astype(str)
    columns = ["province_code", "as_of", "access_code", "level_1_ports", "level_2_ports", "dc_fast_ports",
               "charging_ports", "ev_level1_evse_num", "ev_level2_evse_num", "ev_dc_fast_num",
               "maximum_vehicle_class", "restricted_access", "facility_type", "station_name", "open_date",
               "date_last_confirmed", "updated_at", "ev_connector_types", "ev_charging_units"]
    assert_same(actual, expected, ["station_id"], columns)


# --- GREET vehicle cycle --------------------------------------------------------------

def test_greet_vehicle_cycle_matches_transport():
    tables = silver("greet_vehicle_cycle")
    # Transport keeps one result per family/class/powertrain/materials/gas/range (lowest case id).
    keys = ["family", "vehicle_class", "powertrain", "materials", "gas_label", "range_miles"]
    reduced = tables["gases"].sort_values("case_id").drop_duplicates(keys)
    assert_same(reduced, interim("greet_vehicle_cycle/greet_vehicle_cycle_gases.csv"), keys,
                ["source_value", "case_id", "cell", "source_units"])
    assert_same(tables["excluded_combined_co2"], interim("greet_vehicle_cycle/greet_vehicle_cycle_exclusions.csv"),
                ["case_id", "family", "vehicle_class", "powertrain", "materials"], ["source_value", "cell"])
    assert_same(tables["cases"], interim("greet_vehicle_cycle/greet_solved_model_evidence.csv"), ["case_id"],
                ["ldv_class", "mhdv_class", "phev_range_miles", "bev_range_miles", "calculation_passes"])


# --- Dunsky ---------------------------------------------------------------------------

def test_dunsky_tables_match_transport():
    import json

    path = Path(INTERIM) / "dunsky/published_tables.json"
    if not path.is_file():
        pytest.skip("dunsky/published_tables.json is not in CANOE_TRANSPORT_INTERIM")
    published = json.loads(path.read_text(encoding="utf-8"))["tables"]
    report = silver("dunsky_report")
    tables, cells = report["tables"].set_index("table_id"), report["cells"]
    for number, table in published.items():
        assert tables.loc[table["id"], "caption"] == table["caption"], number
        mine = cells[cells.table_id.eq(table["id"])].pivot(index="row", columns="column", values="text")
        assert mine.values.tolist() == table["matrix"], f"table {number} cells differ"


# --- Ontario MTO ----------------------------------------------------------------------

STATUS = ["FIT_ACTIVE", "FIT_INACTIVE", "UNFIT", "WRECKED", "OUT_OF_PROV", "SOLD", "SUSPENDED", "TEMPORARY", "TOTAL"]


def _ontario_year(name: str) -> int:
    folder = Path(INTERIM) / "fetched_ontario_vehicle_population"
    years = sorted(int(p.stem.rsplit("_", 1)[1]) for p in folder.glob("ontario_vehicle_population_report_a_normalized_*.csv"))
    if not years:
        pytest.skip("no Ontario Report A output in CANOE_TRANSPORT_INTERIM")
    return years[-1]


def test_ontario_report_a_matches_transport():
    year = _ontario_year("a")
    expected = interim(f"fetched_ontario_vehicle_population/ontario_vehicle_population_report_a_normalized_{year}.csv")
    actual = silver("ontario_mto")["report_a"]
    actual = actual[actual.report_year.eq(year) & actual.VEHICLE_CLASS.isin(["PASSENGER", "COMMERCIAL"])]
    keys = ["VEHICLE_CLASS", "MAKE", "MODEL", "MODEL_YEAR"] + STATUS
    assert_same(actual, expected, keys, [])


def test_ontario_reports_4_and_5_match_transport():
    year = _ontario_year("a")
    tables = silver("ontario_mto")
    r4 = tables["report_4"]
    r4 = r4[r4.report_year.eq(year) & r4.WEIGHT_CLASS.eq("COMMERCIAL") & r4.KG_TO.le(int(1e9))].rename(
        columns={"FIT_ACTIVE": "FIT-ACTIVE"})
    expected4 = interim(f"fetched_ontario_vehicle_population/ontario_vehicle_population_report4_cleaned_{year}.csv")
    assert_same(r4, expected4, ["KG_FROM", "KG_TO"], ["FIT-ACTIVE"])
    r5 = tables["report_5"]
    r5 = r5[r5.report_year.eq(year) & r5.DESCRIPTOR.eq("YEAR")
            & r5.VEHICLE_CLASS.isin(["PASSENGER", "COMMERCIAL", "MOTORCYCLE", "BUS"])].rename(
        columns={"FIT_ACTIVE": "FIT-ACTIVE"})
    r5 = r5[pd.to_numeric(r5.VALUE, errors="coerce").notna()]
    expected5 = interim(f"fetched_ontario_vehicle_population/ontario_vehicle_population_report5_cleaned_{year}.csv")
    assert_same(r5, expected5, ["VEHICLE_CLASS", "VALUE"], ["FIT-ACTIVE"])


# --- EPRI US-REGEN --------------------------------------------------------------------

def test_epri_regen_matches_transport():
    expected = interim("fetched_assorted_sources/epri_us_regen_v2025_intercity_bus.csv")
    actual = silver("epri_regen")
    actual = actual[actual.measure.eq("Intercity Bus") & actual.chart_id.isin(["chart3", "chart4"])
                    & actual.value.notna()].rename(columns={
                        "technology_key": "source_technology_key", "year": "source_year", "value": "source_value",
                        "unit": "native_unit"})
    assert_same(actual, expected, ["chart_id", "source_technology_key", "source_year"],
                ["source_value", "native_unit", "chart_title"])


# --- PDF tables (EPA MOVES6, FAA) -----------------------------------------------------

def test_epa_moves_matches_transport():
    expected = interim("fetched_assorted_sources/epa_moves6_survival_rates.csv")
    actual = silver("epa_moves_survival")
    actual = actual[actual.source_vehicle_class_label.isin(expected.source_vehicle_class_label.unique())]
    # raw_value is not compared: reading transport's CSV turns "1.000" into 1.0.
    assert_same(actual, expected, ["source_vehicle_class_label", "vehicle_age"], ["annual_survival_rate"])


FAA_METRICS = {  # transport metric -> (silver column)
    "passenger_capacity": "passenger_capacity", "passenger_load_factor": "passenger_load_factor",
    "average_block_speed": "average_block_speed", "average_daily_utilization": "average_daily_utilization",
    "cargo_capacity": "cargo_capacity", "cargo_load_factor": "cargo_load_factor",
    "maintenance_cost_per_block_hour": "maintenance",
}


def test_faa_matches_transport():
    expected = pd.concat([interim("fetched_assorted_sources/faa_aircraft_capacity_load_speed.csv"),
                          interim("fetched_assorted_sources/faa_aircraft_maintenance_costs.csv")], ignore_index=True)
    expected["column"] = expected.metric.map(FAA_METRICS)
    actual = silver("faa_economic_values")
    actual = actual.merge(expected[["source_table", "column"]], on=["source_table", "column"])
    assert_same(actual, expected, ["source_table", "column"], ["value", "raw_value", "aircraft_category"])
