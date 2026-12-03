"""canoe-transportation's own parsing tests, rewritten to call the silver parsers.

Transport's tests were used as a checklist for the bronze-to-silver parsers; the cases that
apply are kept here, outside the lake package, so they validate the port without becoming
part of the silver code. Each test names the transport test it comes from. "Adapted"
means silver deliberately differs (for example it keeps rows transport filters out), and
the comment says how.

Run from canoe_lake/: python -m pytest ../validation/transport_parity
"""

import io
import json
import zipfile

import numpy as np
import pandas as pd
import pytest

from canoe_lake.transport import (afdc, atb, epri, manual, model_outputs, nrcan, ontario, pdf_tables, research,
                                  statcan, tables, workbooks)
from canoe_lake.transport.common import TransportSilverError, rules



# --- Manual parameters ----------------------------------------------------------------

def test_manual_file_rejects_duplicate_keys(tmp_path):
    # Adapted from canoe-transportation tests/test_manual_parameters.py::
    # test_every_manual_csv_and_cited_row_is_registered, which asserts no manual file repeats its key.
    path = tmp_path / "cost_variable_multipliers.csv"
    row = "passenger_rail,all,variable_to_capex_ratio,0.1,From OEO,OEO\n"
    path.write_text("category,sub_category,parameter,value,notes,source -> data_source\n" + row + row)
    with pytest.raises(TransportSilverError, match="duplicate"):
        manual.read_manual(path, "transport_manual_cost_variable")


# --- Plain tables ---------------------------------------------------------------------

IZEV_COLUMNS = ["Incentive Request Date", "Month and Year", "Government of Canada Fiscal Year (FY)", "Calendar Year",
                "Dealership Province/Territory", "Dealership Postal Code", "Purchase or Lease", "Vehicle Year",
                "Vehicle Make", "Vehicle Model", "Vehicle Make and Model",
                "Battery, Plug-in Hybrid, or Fuel Cell EV (BEV, PHEV or FCEV)",
                "BEV/PHEV/FCEV - Battery ≥ 15kWh or electric range ≥ 50km",
                "Battery/Electric Range Criteria Pre/Since 2022-04-25", "Eligible Incentive Amount (in dollars)",
                "Individual or Organization (Recipient)", "Recipient Province/Territory", "Country"]


def _izev_row(**overrides):
    row = dict.fromkeys(IZEV_COLUMNS, "native")
    row.update({
        "Incentive Request Date": "2022-03-14", "Month and Year": "March 2022",
        "Government of Canada Fiscal Year (FY)": "2021-22", "Calendar Year": "2022",
        "Dealership Province/Territory": "Quebec", "Dealership Postal Code": "A1B 2C3",
        "Purchase or Lease": "Lease", "Vehicle Year": "2021", "Vehicle Make": "Tesla", "Vehicle Model": "Model 3",
        "Vehicle Make and Model": "Tesla Model 3", "Battery, Plug-in Hybrid, or Fuel Cell EV (BEV, PHEV or FCEV)": "BEV",
        "Recipient Province/Territory": "Ontario", "Eligible Incentive Amount (in dollars)": "5,000",
        "Country": "Canada",
    })
    row.update(overrides)
    return row


def _write_izev(folder, rows, columns=IZEV_COLUMNS):
    import csv

    with (folder / "izev-webstats_fy-2021-22.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(columns)
        writer.writerows([[row.get(column, "") for column in columns] for row in rows])


def test_izev_keeps_repeated_transactions_and_separates_model_and_request_year(tmp_path):
    # Ported from canoe-transportation tests/test_transport_canada_izev.py::
    # test_transactions_are_not_deduplicated_and_model_year_is_not_request_year
    _write_izev(tmp_path, [_izev_row(), dict.fromkeys(IZEV_COLUMNS, ""), _izev_row()])
    frame = tables.read_izev(tmp_path)
    assert frame.source_row.tolist() == [2, 4]
    assert set(frame["Vehicle Year"]) == {2021}
    assert {d.year for d in frame.request_date} == {2022}
    assert set(frame.recipient_region_code) == {"ON"} and set(frame.dealership_region_code) == {"QC"}
    assert set(frame["Purchase or Lease"]) == {"Lease"}


@pytest.mark.parametrize("overrides,match", [
    ({"Purchase or Lease": "Other"}, "purchase/lease"),
    ({"Vehicle Year": "2021.5"}, "Vehicle Year"),
    ({"Vehicle Year": ""}, "incomplete"),
    ({"Incentive Request Date": "2022-02-30"}, "request dates"),
    ({"Calendar Year": "2021"}, "disagrees"),
    ({"Recipient Province/Territory": "Other"}, "unmapped provinces"),
    ({"Battery, Plug-in Hybrid, or Fuel Cell EV (BEV, PHEV or FCEV)": "HEV"}, "propulsion"),
])
def test_izev_bad_records_fail(tmp_path, overrides, match):
    # Ported from canoe-transportation tests/test_transport_canada_izev.py::
    # test_physical_records_and_registered_coverage_fail_closed (its coverage case is not ported:
    # silver does not pin iZEV's model years, provinces or dates).
    _write_izev(tmp_path, [_izev_row(**overrides)])
    with pytest.raises(TransportSilverError, match=match):
        tables.read_izev(tmp_path)


def test_izev_rejects_duplicate_headers_and_missing_columns(tmp_path):
    # Ported from canoe-transportation tests/test_transport_canada_izev.py::
    # test_duplicate_native_headers_are_rejected_before_pandas_can_rename_them and
    # test_missing_columns_and_unquoted_boolean_province_code_are_rejected (the YAML boolean case does
    # not apply: silver maps provinces by full name).
    _write_izev(tmp_path, [_izev_row()], columns=[*IZEV_COLUMNS, "Vehicle Year"])
    with pytest.raises(TransportSilverError, match="duplicate column"):
        tables.read_izev(tmp_path)
    (tmp_path / "izev-webstats_fy-2021-22.csv").write_text("Incentive Request Date\n2022-03-14\n")
    with pytest.raises(TransportSilverError, match="missing columns"):
        tables.read_izev(tmp_path)


# --- Workbook ranges ------------------------------------------------------------------

def _nhtsa_zip(path, *, member=None, sheet_name=None, bad_age=False, bad_value=False):
    # Fixture builder ported from canoe-transportation tests/fetching/test_assorted_sources.py::_nhtsa_zip
    from openpyxl import Workbook

    spec = rules("nhtsa_cafe")
    book = Workbook()
    sheet = book.active
    sheet.title = sheet_name or spec["worksheet"]
    for coordinate, value in spec["title_headers"].items():
        sheet[coordinate] = value
    for column, label in spec["class_columns"].items():
        sheet[f"{column}{spec['class_header_row']}"] = label
    start = int(spec["data_start_row"])
    for offset, age in enumerate(range(spec["expected_ages"]["start"], spec["expected_ages"]["end"] + 1)):
        sheet[f"A{start + offset}"] = age + 1 if bad_age and offset == 0 else age
        for index, column in enumerate(spec["class_columns"], start=1):
            value = max(0.0, 1.0 - age / 50.0 - index / 1000.0)
            sheet[f"{column}{start + offset}"] = None if bad_value and offset == 2 and column == "B" else value
    content = io.BytesIO()
    book.save(content)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(member or spec["workbook_member"], content.getvalue())


def test_nhtsa_complete_long_form(tmp_path):
    # Ported from canoe-transportation tests/fetching/test_assorted_sources.py::
    # test_nhtsa_fixture_normalizes_complete_long_form
    path = tmp_path / "nhtsa.zip"
    _nhtsa_zip(path)
    first, second = workbooks.read_nhtsa_cafe(path), workbooks.read_nhtsa_cafe(path)
    assert len(first) == 160
    assert first.groupby("source_vehicle_class_label").vehicle_age.count().tolist() == [40, 40, 40, 40]
    assert first.survival_rate.between(0, 1).all()
    assert first.equals(second)
    assert set(first.archive_member) == {"parameters_ref.xlsx"}


@pytest.mark.parametrize("member,sheet_name,bad_age,bad_value,message", [
    ("missing.xlsx", None, False, False, "expected one"),
    (None, "Changed", False, False, "missing worksheet"),
    (None, None, True, False, "age coverage changed"),
    (None, None, False, True, "is not numeric"),
])
def test_nhtsa_contract_failures(tmp_path, member, sheet_name, bad_age, bad_value, message):
    # Ported from canoe-transportation tests/fetching/test_assorted_sources.py::test_nhtsa_contract_failures
    path = tmp_path / "nhtsa.zip"
    _nhtsa_zip(path, member=member, sheet_name=sheet_name, bad_age=bad_age, bad_value=bad_value)
    with pytest.raises(TransportSilverError, match=message):
        workbooks.read_nhtsa_cafe(path)


def _nems_workbook(path, *, sheet_name=None, bad_header=False, bad_age=False, bad_value=False):
    # Fixture builder ported from canoe-transportation tests/fetching/test_assorted_sources.py::_nems_workbook
    from openpyxl import Workbook

    spec = rules("eia_nems")
    book = Workbook()
    sheet = book.active
    sheet.title = sheet_name or spec["worksheet"]
    sheet["A86"] = "changed" if bad_header else spec["age_header"]
    for column, label in spec["class_columns"].items():
        sheet[f"{column}86"] = label
    for row, age in enumerate(range(spec["expected_ages"]["start"], spec["expected_ages"]["end"] + 1), start=87):
        sheet[f"A{row}"] = age + 1 if bad_age and row == 87 else age
        for index, column in enumerate(spec["class_columns"], start=1):
            value = min(0.95, age / 500.0 + index / 1000.0)
            sheet[f"{column}{row}"] = 1.2 if bad_value and row == 90 and column == "B" else value
    book.save(path)


def test_nems_stays_annual_scrappage_data(tmp_path):
    # Ported from canoe-transportation tests/fetching/test_assorted_sources.py::
    # test_nems_fixture_stays_annual_scrappage_data
    path = tmp_path / "nems.xlsx"
    _nems_workbook(path)
    frame = workbooks.read_eia_nems(path)
    assert len(frame) == 102
    assert "survival" not in " ".join(frame.columns)
    assert set(frame.source_vehicle_class_label) == {"Cls 3", "Cls 4-6", "Cls 7-8"}
    assert (frame.vehicle_age.min(), frame.vehicle_age.max()) == (1, 34)
    assert frame.annual_scrappage_rate.between(0, 1).all()


@pytest.mark.parametrize("sheet_name,bad_header,bad_age,bad_value,message", [
    ("Changed", False, False, False, "missing worksheet"),
    (None, True, False, False, "age header changed"),
    (None, False, True, False, "age coverage changed"),
    (None, False, False, True, "is above"),
])
def test_nems_contract_failures(tmp_path, sheet_name, bad_header, bad_age, bad_value, message):
    # Ported from canoe-transportation tests/fetching/test_assorted_sources.py::test_nems_contract_failures
    path = tmp_path / "nems.xlsx"
    _nems_workbook(path, sheet_name=sheet_name, bad_header=bad_header, bad_age=bad_age, bad_value=bad_value)
    with pytest.raises(TransportSilverError, match=message):
        workbooks.read_eia_nems(path)


def _nhts_folder(tmp_path, monkeypatch, keys=("HOUSEID", "PERSONID", "TRIPID")):
    monkeypatch.setattr(workbooks, "rules", lambda name: {
        "archive": "csv.zip", "tables": {"trips": {"member": "trip.csv", "keys": list(keys)}}})
    with zipfile.ZipFile(tmp_path / "csv.zip", "w") as archive:
        archive.writestr("trip.csv", "HOUSEID,PERSONID,TRIPID,TRPMILES\n1,1,1,-9\n1,1,2,10\n")
    return tmp_path


def test_nhts_keeps_native_negative_codes_and_row_numbers(tmp_path, monkeypatch):
    # Ported from canoe-transportation tests/test_nhts.py::
    # test_source_read_preserves_native_negative_codes_and_row_provenance
    frame = workbooks.read_nhts(_nhts_folder(tmp_path, monkeypatch))["trips"]
    assert frame.TRPMILES.tolist() == [-9, 10]
    assert frame.source_row.tolist() == [2, 3]


def test_nhts_checks_keys(tmp_path, monkeypatch):
    # Adapted from canoe-transportation tests/test_nhts.py::
    # test_archive_members_and_keys_validated_before_normalization (silver does not pin row counts;
    # the bronze checksum already pins the edition)
    with pytest.raises(TransportSilverError, match="missing or duplicated"):
        workbooks.read_nhts(_nhts_folder(tmp_path, monkeypatch, keys=("HOUSEID",)))


# --- Research evidence ----------------------------------------------------------------

def test_hatch_keeps_interior_blank_and_zero(tmp_path):
    # Ported from canoe-transportation tests/test_technology_growth_diagnostic.py::
    # test_hatch_normalization_preserves_interior_blank_and_zero
    path = tmp_path / "hatch.csv"
    pd.DataFrame({"ID": ["id"], "Region": ["CAN"], "Technology Name": ["Cars"], "Metric": ["Total Number"],
                  "Unit": ["vehicles"], "Variable": ["cars"], "Data Source": ["source"], "1999": [np.nan],
                  "2000": [0], "2001": [np.nan], "2002": [2], "2003": [np.nan]}).to_csv(path, index=False)
    result = research.normalize_hatch(path, "original")
    assert result.year.tolist() == [2000, 2001, 2002]
    assert result.observation_status.tolist() == ["zero", "missing", "observed"]
    assert result.raw_row.eq(2).all()


def test_eafo_partial_year_and_zero_share_are_explicit(tmp_path):
    folder = tmp_path / "2026-11-27" / "eafo"  # silver reads the snapshot year from the bronze date
    folder.mkdir(parents=True)
    # Ported from canoe-transportation tests/test_technology_growth_diagnostic.py::
    # test_eafo_partial_year_and_rounded_zero_share_are_explicit (silver reads all twelve files at once)
    table = pd.DataFrame({"YEAR": [2025, 2026], "BEV": [1, 2], "PHEV": [0, np.nan], "H2": [0, 0], "CNG": [np.nan, 1]})
    for suffix in ("m1", "n1", "n2_n3"):
        for stem in ("fleet_{}_total_number", "af_percentage_total_fleet_{}", "new_registrations_{}",
                     "market_share_new_registrations_{}"):
            table.to_csv(folder / (stem.format(suffix) + ".csv"), index=False)
    frame = research.read_eafo(folder)
    result = frame[frame.vehicle_class.eq("M1") & frame.quantity.eq("fleet_share")]
    assert result.loc[result.year.eq(2025), "complete_year"].all()
    assert not result.loc[result.year.eq(2026), "complete_year"].any()
    assert result.loc[result.powertrain.eq("H2"), "value"].eq(0).all()
    assert result.loc[result.powertrain.eq("CNG") & result.year.eq(2025), "value"].isna().all()
    assert result.unit.eq("percent").all()


# --- NRCan ----------------------------------------------------------------------------

def test_ceud_clean_label_and_unit():
    # Ported from canoe-transportation tests/test_nrcan_ceud.py::test_clean_label_removes_superscript_noise
    # and test_extract_unit_uses_last_parenthesized_token
    assert nrcan._clean_label("Passenger-km (10^9)\N{SUPERSCRIPT ONE}", rules("nrcan_ceud")) == "Passenger-km (109)"
    assert nrcan._extract_unit("Vehicle Activity (million passenger-km)|Diesel (PJ)") == "PJ"
    assert nrcan._extract_unit("Vehicle Activity") is None


def test_ceud_drops_noise_and_prefixes_two_label_tables():
    # Ported from canoe-transportation tests/test_nrcan_ceud.py::
    # test_normalize_ceud_dataframe_drops_noise_and_preserves_provenance
    raw = pd.DataFrame({"Unnamed: 0": [None] * 4, "Unnamed: 1": ["Activity (PJ)", "Diesel", "Shares", "GHG Emissions"],
                        "2000": [pd.NA, "1.5", "20", "99"], "2001": [pd.NA, "n.a.", "30", "100"]})
    long = nrcan.normalize_ceud_table(raw, table_id=36, table_label=["Medium Trucks", "Heavy Trucks"],
                                      spec=rules("nrcan_ceud"))
    assert long[["raw_series", "series_group", "series_name", "year", "value", "unit"]].to_dict("records") == [
        {"raw_series": "Medium Trucks|Activity (PJ)|Diesel", "series_group": "Medium Trucks",
         "series_name": "Activity (PJ)|Diesel", "year": 2000, "value": 1.5, "unit": "PJ"}]


def test_ceud_table_7_total_is_value_and_group_header():
    # Ported from canoe-transportation tests/test_nrcan_ceud.py::
    # test_table_7_total_energy_use_can_be_value_and_group_header
    raw = pd.DataFrame({
        "Unnamed: 0": [None] * 7,
        "Unnamed: 1": [None, "Total Energy Use (PJ)", "Passenger Transportation", "Freight Transportation", "Off-Road1",
                       "Energy Use by Transportation Mode (PJ)", "Cars"],
        "2000": [pd.NA, "10", "6", "3", "1", pd.NA, "5"]})
    long = nrcan.normalize_ceud_table(raw, table_id=7, table_label="Off-Road", spec=rules("nrcan_ceud"))
    assert long[["raw_series", "unit", "value"]].to_dict("records") == [
        {"raw_series": "Total Energy Use (PJ)", "unit": "PJ", "value": 10.0},
        {"raw_series": "Total Energy Use (PJ)|Passenger Transportation", "unit": "PJ", "value": 6.0},
        {"raw_series": "Total Energy Use (PJ)|Freight Transportation", "unit": "PJ", "value": 3.0},
        {"raw_series": "Total Energy Use (PJ)|Off-Road1", "unit": "PJ", "value": 1.0},
        {"raw_series": "Energy Use by Transportation Mode (PJ)|Cars", "unit": "PJ", "value": 5.0}]


def test_fuel_consumption_ratings_cp1252_fallback_and_trimmed_headers(tmp_path, monkeypatch):
    # Ported from canoe-transportation tests/test_nrcan_ceud.py::
    # test_rating_csv_cp1252_fallback_and_source_normalization
    (tmp_path / "ratings.csv").write_bytes(
        "Model year,Make,Model,Vehicle class ,Combined (L/100 km)\n2025,Caf\xe9,Example,Compact,6.5\n".encode("cp1252"))
    columns = ["Model year", "Make", "Model", "Vehicle class", "Combined (L/100 km)"]
    monkeypatch.setattr(nrcan, "rules", lambda name: {"encoding_candidates": ["utf-8-sig", "cp1252"], "files": {
        "ratings": {"file": "ratings.csv", "required_columns": columns, "required_non_null_columns": columns}}})
    frame = nrcan.read_fuel_consumption_ratings(tmp_path)["ratings"]
    assert frame.loc[0, "Make"] == "Café" and frame.loc[0, "Vehicle class"] == "Compact"
    assert frame.loc[0, "source_row"] == 2


# --- StatCan --------------------------------------------------------------------------

def _statcan_zip(folder, frame, product="34100254"):
    with zipfile.ZipFile(folder / f"{product}-eng.zip", "w") as archive:
        archive.writestr(f"{product}.csv", frame.to_csv(index=False))


def test_statcan_common_normalization_keeps_provenance(tmp_path):
    # Ported from canoe-transportation tests/test_statcan_tables.py::test_common_normalization_preserves_statcan_provenance
    _statcan_zip(tmp_path, pd.DataFrame([{
        "REF_DATE": "2020", "GEO": "Ontario", "DGUID": "2021A000235",
        "Public transit assets, average expected useful life": "Diesel buses, average expected useful life",
        "UOM": "Years", "UOM_ID": 379, "SCALAR_FACTOR": "units", "SCALAR_ID": 0, "VECTOR": "v1",
        "COORDINATE": "7.1", "VALUE": 14.5, "STATUS": "", "SYMBOL": "", "TERMINATED": "", "DECIMALS": 1}]))
    row = statcan.read_table(tmp_path, "34-10-0254-01").iloc[0]
    assert (row.table_id, row.reference_period, row.units, row.scalar_factor) == ("34-10-0254-01", "2020", "Years", "units")
    assert (row.scaled_value, row.vector, row.region_code) == (14.5, "v1", "ON")


def test_statcan_changed_dimensions_fail(tmp_path):
    # Ported from canoe-transportation tests/test_statcan_tables.py::test_changed_csv_dimensions_fail_with_available_columns
    _statcan_zip(tmp_path, pd.DataFrame([{"REF_DATE": 2011, "GEO": "Ontario", "VALUE": 1}]), product="20100021")
    with pytest.raises(TransportSilverError, match="missing columns"):
        statcan.read_table(tmp_path, "20-10-0021-01")


def test_statcan_trims_native_fields_and_keeps_source_order(tmp_path):
    # Adapted from canoe-transportation tests/test_statcan_tables.py::
    # test_stream_selection_preserves_trimmed_native_fields_and_source_order (silver keeps every geography)
    base = {"REF_DATE": 2023, "GEO": " Ontario ", "DGUID": "2021A000235", "Fuel type": " Gasoline ",
            "Vehicle type": " Passenger cars ", "Statistics": " Number of vehicles ", "UOM": " vehicles ",
            "SCALAR_FACTOR": " units ", "VALUE": 1.25, "Additional native audit": " audit value ", "STATUS": None}
    rows = [base, {**base, "GEO": " Alberta ", "DGUID": "2021A000248", "STATUS": " suppressed "}, {**base, "VALUE": 2.5}]
    _statcan_zip(tmp_path, pd.DataFrame(rows), product="20100021")
    frame = statcan.read_table(tmp_path, "20-10-0021-01")
    assert frame.geography.tolist() == ["Ontario", "Alberta", "Ontario"]
    assert frame.value.tolist() == [1.25, 1.25, 2.5]
    assert frame.additional_native_audit.tolist() == ["audit value"] * 3
    assert frame.units.tolist() == ["vehicles"] * 3


# --- ATB and Autonomie ----------------------------------------------------------------

def _atb_vehicle_frame():
    # Fixture ported from canoe-transportation tests/test_nlr_atb_autonomie.py::_vehicle_frame
    metrics = ["Fuel Economy (mi/dge)", "Fuel Economy (mi/gge)", "Modeled Vehicle Price (2022$)", "Range (mi)",
               "Useable Energy (kWh)"]
    rows = [{"year": 2030, "scenario": trajectory, "vehicle_weight_category": "Light Duty",
             "vehicle_class": "Compact", "vehicle_powertrain": "Battery Electric",
             "vehicle_detail": "Battery Electric Vehicle (150-mile range)", "fuel_category": "Electricity",
             "fuel2_category": None, "metric": metric, "value": float(index), "reference": "fixture"}
            for trajectory in ["Advanced", "Conservative", "Constant", "Mid"]
            for index, metric in enumerate(metrics, start=1)]
    rows.append({"year": 2030, "scenario": "Constant", "vehicle_weight_category": "Medium/Heavy Duty",
                 "vehicle_class": "Class 8 Refuse Heavy", "vehicle_powertrain": "Diesel", "vehicle_detail": "Diesel",
                 "fuel_category": "Diesel", "fuel2_category": None, "metric": "Range (mi)", "value": 9.0,
                 "reference": "fixture"})
    return pd.DataFrame(rows)


def test_atb_keeps_required_columns_and_all_trajectories():
    # Adapted from canoe-transportation tests/test_nlr_atb_autonomie.py::
    # test_required_columns_and_all_trajectories_are_retained (silver keeps every metric, including PHEV fuel economy)
    vehicles = atb._vehicles(_atb_vehicle_frame(), rules("atb"))
    assert set(vehicles.scenario) == {"Advanced", "Conservative", "Constant", "Mid"}
    refuse = vehicles[vehicles.vehicle_class.eq("Class 8 Refuse Heavy")]
    assert refuse.trajectory.tolist() == ["Conservative"]  # ATB's documented vocational relabelling
    assert vehicles.loc[vehicles.vehicle_class.eq("Compact"), "trajectory"].eq(
        vehicles.loc[vehicles.vehicle_class.eq("Compact"), "scenario"]).all()
    with pytest.raises(TransportSilverError, match="missing columns"):
        atb._vehicles(_atb_vehicle_frame().drop(columns="metric"), rules("atb"))


def test_bean_workbook_range_is_extracted_to_long_coefficients(tmp_path):
    # Ported from canoe-transportation tests/test_nlr_atb_autonomie.py::
    # test_configured_anl_workbook_range_is_extracted_to_long_coefficients
    from openpyxl import Workbook

    spec = rules("anl_bean")
    book = Workbook()
    sheet = book.active
    sheet.title = spec["sheet"]
    for column, vehicle_class in spec["vehicle_class_columns"].items():
        sheet[f"{column}{spec['header_row']}"] = vehicle_class
    for block_index, block in enumerate(spec["blocks"].values(), start=1):
        first, last = block["rows"]
        sheet[f"{spec['label_column']}{first}"] = block["source_label"]
        for row, powertrain in zip(range(first, last + 1), spec["expected_powertrains"], strict=True):
            sheet[f"{spec['powertrain_column']}{row}"] = powertrain
            for column_index, column in enumerate(spec["vehicle_class_columns"], start=1):
                sheet[f"{column}{row}"] = block_index + column_index / 10
    content = io.BytesIO()
    book.save(content)
    path = tmp_path / "anl.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(spec["workbook_member"], content.getvalue())
    extracted = atb.read_bean_coefficients(path)
    assert len(extracted) == 126
    assert set(extracted.coefficient_key) == {"maintenance_powertrain_multiplier", "coefficient_a", "coefficient_b"}
    assert set(extracted.vehicle_powertrain) == set(spec["expected_powertrains"])
    assert (extracted.loc[0, "source_row"], extracted.loc[0, "source_column"]) == (34, "C")


# --- AFDC -----------------------------------------------------------------------------

def _afdc_payload():
    # Fixture ported from canoe-transportation tests/test_afdc.py::payload
    return {"total_results": 2, "warnings": [], "station_counts": {"fuels": {"ELEC": {"total": 7, "stations": {"total": 2}}}},
            "fuel_stations": [
                {"id": 1, "country": "CA", "state": "ON", "access_code": "public", "status_code": "E",
                 "fuel_type_code": "ELEC", "ev_level1_evse_num": None, "ev_level2_evse_num": 2, "ev_dc_fast_num": 3,
                 "maximum_vehicle_class": None, "restricted_access": True},
                {"id": 2, "country": "CA", "state": "QC", "access_code": "public", "status_code": "E",
                 "fuel_type_code": "ELEC", "ev_level1_evse_num": 1, "ev_level2_evse_num": 1, "ev_dc_fast_num": None,
                 "maximum_vehicle_class": "HD", "restricted_access": False}]}


def test_afdc_keeps_raw_nulls(tmp_path):
    # Ported from canoe-transportation tests/test_afdc.py::
    # test_complete_snapshot_preserves_raw_nulls_and_observed_provincial_types (province and type totals are
    # transport aggregations and are not silver)
    (tmp_path / "canada_public_2025-12-31.json").write_text(json.dumps(_afdc_payload()))
    stations = afdc.read_afdc(tmp_path)["public_2025_12_31"]
    assert stations.loc[0, "level_1_ports"] == 0 and stations.ev_level1_evse_num.isna().sum() == 1
    assert stations.maximum_vehicle_class.isna().sum() == 1
    assert bool(stations.loc[0, "restricted_access"])
    assert stations.charging_ports.sum() == 7


@pytest.mark.parametrize("mutation,match", [
    (lambda p: p.update(total_results=3), "truncated"),
    (lambda p: p.update(warnings=["Historical vehicle fields unavailable"]), "coverage warnings"),
    (lambda p: p["fuel_stations"][1].update(id=1), "unique"),
    (lambda p: p["fuel_stations"][0].update(country="US"), "country"),
    (lambda p: p["fuel_stations"][0].update(status_code="T"), "status"),
    (lambda p: p["fuel_stations"][0].update(fuel_type_code="CNG"), "fuel_type"),
    (lambda p: p["fuel_stations"][0].update(state="ZZ"), "unknown province"),
    (lambda p: p["fuel_stations"][0].update(maximum_vehicle_class="unknown"), "vehicle class"),
    (lambda p: p["fuel_stations"][0].update(ev_other_evse="Legacy 1"), "unallocated"),
    (lambda p: p["fuel_stations"][0].pop("ev_level2_evse_num"), "lacks native"),
    (lambda p: p["fuel_stations"][0].update(ev_dc_fast_num=-1), "non-negative integer"),
    (lambda p: p["fuel_stations"][0].update(ev_dc_fast_num=1.5), "non-negative integer"),
    (lambda p: p["fuel_stations"][0].update(ev_dc_fast_num=True), "non-negative integer"),
    (lambda p: p["fuel_stations"][0].update(ev_dc_fast_num=None, ev_level2_evse_num=None), "no known EVSE"),
    (lambda p: p["station_counts"]["fuels"]["ELEC"].update(total=8), "ports do not reconcile"),
    (lambda p: p["station_counts"]["fuels"]["ELEC"]["stations"].update(total=3), "count does not reconcile"),
])
def test_afdc_scope_completeness_and_counts_fail_loudly(tmp_path, mutation, match):
    # Ported from canoe-transportation tests/test_afdc.py::test_native_scope_completeness_and_counts_fail_loudly
    # (its "private access" case is not ported: silver also reads the MD/HD snapshots, which include private stations)
    native = _afdc_payload()
    mutation(native)
    (tmp_path / "canada_public_2025-12-31.json").write_text(json.dumps(native))
    with pytest.raises(TransportSilverError, match=match):
        afdc.read_afdc(tmp_path)


# --- GREET ----------------------------------------------------------------------------

def test_greet_bank_rejects_mixed_line_endings(tmp_path, monkeypatch):
    # Ported from canoe-transportation tests/test_greet_atb_replay.py::
    # test_result_bank_rejects_value_whitespace_coverage_and_mixed_newline_changes
    import hashlib

    monkeypatch.setattr(model_outputs, "rules", lambda name: {
        "root": "bank", "tables": {"gases": "gases.csv", "excluded_combined_co2": "gases.csv", "cases": "gases.csv"}})
    retained = b"case_id,value\r\n0,42.5\r\n1,39.0\r\n"
    for checkout, ok in ((retained.replace(b"\r\n", b"\n"), True), (b"case_id,value\r\n0,42.5\n1,39.0\r\n", False),
                         (b"case_id,value\r\n0,42.5\r\n1,39.1\r\n", False)):
        path = tmp_path / "bank.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("bank/manifest.json", json.dumps({"files": {"gases.csv": hashlib.sha256(retained).hexdigest()}}))
            archive.writestr("bank/gases.csv", checkout)
        if ok:
            continue  # reading would fail later on the fixture's missing GREET columns; the hash check passed
        with pytest.raises(TransportSilverError, match="manifest"):
            model_outputs.read_greet(path)


# --- Ontario MTO ----------------------------------------------------------------------

def _ontario_zip(path, report_a, *, skip=()):
    others = {"1": "VEHICLE_CLASS\tPLATE-CLASS\tFIT-ACTIVE\tTOTAL\nPASSENGER\tX\t1\t1\n",
              "2": "VEHICLE_CLASS\tFIT-ACTIVE\tTOTAL\nPASSENGER\t1\t1\n",
              "3": "COUNTY\tVEHICLE_CLASS\tFIT-ACTIVE\tTOTAL\nOTTAWA\tPASSENGER\t1\t1\n",
              "4": "WEIGHT_CLASS\tKG_FROM\tKG_TO\tFIT-ACTIVE\tTOTAL\nCOMMERCIAL\t0\t3000\t5\t5\n",
              "5": "VEHICLE_CLASS\tDESCRIPTOR\tVALUE\tFIT-ACTIVE\tTOTAL\nBUS\tYEAR\t2020\t3\t3\n"}
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("2022/2022_Reg_Veh_ReportA_Class&Make&Model&Year.TXT", report_a)
        for number, text in others.items():
            if number not in skip:
                archive.writestr(f"2022/2022_Reg_Veh_Report{number}_x.TXT", text)


def test_ontario_report_a_canonical_headers_typed_statuses_and_kept_codes(tmp_path):
    # Adapted from canoe-transportation tests/test_vehicle_population.py::
    # test_normalize_report_a_preserves_statuses_and_reconciles_long_table (silver keeps every class, BUS included;
    # transport's status reconciliation and data-quality findings are not silver)
    raw = pd.DataFrame({
        "VEHICLE-CLASS": ["PASSENGER", "PASSENGER", "COMMERCIAL", "BUS"], "MAKE": ["ACUR", "****", "FORD", "BUS"],
        "MODEL": ["RDX", "***", "F15", "001"], "MODEL-YEAR": ["2022", "2023", "1990", "2020"],
        "FIT-ACTIVE": ["10", "1", "5", "99"], "FIT-INACTIVE": ["2", "0", "1", "0"], "UNFIT": ["0"] * 4,
        "WRECKED": ["0"] * 4, "OUT-OF-PROV": ["0"] * 4, "SOLD": ["0"] * 4, "SUSPENDED": ["0"] * 4,
        "TEMPORARY": ["0"] * 4, "TOTAL": ["12", "1", "6", "99"]})
    _ontario_zip(tmp_path / "2022_vehicle_population_data.zip", raw.to_csv(sep="\t", index=False))
    report = ontario.read_ontario(tmp_path)["report_a"]
    assert report.MODEL_YEAR.tolist() == [2022, 2023, 1990, 2020]
    assert report.VEHICLE_CLASS.tolist() == ["PASSENGER", "PASSENGER", "COMMERCIAL", "BUS"]
    assert report.MAKE.tolist()[1] == "****"  # suppressed codes are kept as published
    assert report.FIT_ACTIVE.tolist() == [10, 1, 5, 99] and report.TOTAL.tolist() == [12, 1, 6, 99]


def test_ontario_missing_report_is_reported(tmp_path):
    # Ported from canoe-transportation tests/test_vehicle_population.py::test_source_validation_reports_missing_required_member
    header = "VEHICLE_CLASS\tMAKE\tMODEL\tMODEL-YEAR\tFIT-ACTIVE\tFIT-INACTIVE\tUNFIT\tWRECKED\tOUT-OF-PROV\tSOLD\t" \
             "SUSPENDED\tTEMPORARY\tTOTAL\n"
    _ontario_zip(tmp_path / "2022_vehicle_population_data.zip", header, skip=("5",))
    with pytest.raises(TransportSilverError, match="reports found"):
        ontario.read_ontario(tmp_path)


# --- EPRI US-REGEN --------------------------------------------------------------------

def _regen_folder(tmp_path, monkeypatch, *, diesel_value=200.0, label_missing=False):
    # Fixture adapted from canoe-transportation tests/fetching/test_assorted_sources.py::_regen_payload
    spec = {**rules("epri_regen"), "expected_charts": ["chart3", "chart4"]}
    monkeypatch.setattr(epri, "rules", lambda name: spec)
    (tmp_path / spec["page_file"]).write_text(
        f'<html><head><title>{spec["page_title"]}</title>'
        f'<link rel="modulepreload" href="{spec["payload_href"]}"></head></html>', encoding="utf-8")
    assignments, calls = [], []
    for chart, names, technologies in (("chart3", "ABCD", {"icev": "ICEV", "bev": "BEV"}),
                                       ("chart4", "EFGH", {"icev-mgs": "ICEV (mgs)", "icev-dsl": "ICEV (dsl)"})):
        data_name, measures_name, keys_name, fields_name = names
        keys = [{"Field": "tech", "Key": key, "Name": label} for key, label in technologies.items()
                if not (label_missing and key == "bev")]
        data = [{"tech": tech, "vintage": year,
                 "bus_int": None if tech == "icev-mgs" else (diesel_value if tech == "icev-dsl" else 100.0),
                 "other": 999.0} for tech in technologies for year in (2020, 2025)]
        measures = {"bus_int": {"title": "Intercity Bus", "dataUnit": "$"}, "other": {"title": "Other", "dataUnit": "$"}}
        assignments += [f"{data_name}={json.dumps(data, separators=(',', ':'))}",
                        f"{measures_name}={json.dumps(measures, separators=(',', ':'))}",
                        f"{keys_name}={json.dumps(keys, separators=(',', ':'))}",
                        f"{fields_name}={{dimensions:{{}},measures:{measures_name}}}"]
        calls.append(f'render({{id:"{chart}",caption:"{chart} title",chartType:"line",dataSource:{data_name},'
                     f'fieldSource:{fields_name},keySource:{keys_name},dimensionField:"tech",'
                     f'categoryField:"vintage",valueField:"ldf_car"}})')
    (tmp_path / spec["payload_file"]).write_text(";" + ",".join(assignments) + ";" + ";".join(calls), encoding="utf-8")
    return tmp_path


def test_epri_extracts_every_measure_and_keeps_empty_series(tmp_path, monkeypatch):
    # Adapted from canoe-transportation tests/fetching/test_assorted_sources.py::
    # test_regen_structured_chart_extraction_and_currency_warning (silver keeps every measure and the empty
    # ICEV (mgs) series as nulls instead of excluding them)
    frame = epri.read_epri(_regen_folder(tmp_path, monkeypatch))
    assert len(frame) == 2 * 2 * 2 * 2  # charts x technologies x years x measures
    bus = frame[frame.measure.eq("Intercity Bus")]
    assert bus.loc[bus.technology.eq("ICEV (mgs)"), "value"].isna().all()
    assert set(bus.loc[bus.chart_id.eq("chart4"), "technology"]) == {"ICEV (mgs)", "ICEV (dsl)"}


@pytest.mark.parametrize("kwargs,message", [
    ({"diesel_value": "n/a"}, "not numeric"),
    ({"label_missing": True}, "has no label"),
])
def test_epri_chart_contract_failures(tmp_path, monkeypatch, kwargs, message):
    # Adapted from canoe-transportation tests/fetching/test_assorted_sources.py::test_regen_chart_contract_failures
    # (its title, measure and technology-set cases check transport's one selected series, which silver does not pin)
    with pytest.raises(TransportSilverError, match=message):
        epri.read_epri(_regen_folder(tmp_path, monkeypatch, **kwargs))


# --- PDF tables -----------------------------------------------------------------------

def _faa_texts():
    # Fixture ported from canoe-transportation tests/fetching/test_assorted_sources.py::_faa_texts
    sections = rules("faa")["sections"]
    t3, t4 = sections["section_3_capacity"]["tables"], sections["section_4_operating_costs"]["tables"]
    section_3 = f"""
    SECTION 3: AIRCRAFT CAPACITY AND UTILIZATION FACTORS
    {t3["3-6"]["title"]}
    Aircraft Category Passenger Capacity Passenger Load Factor Average Block Speed (MPH)
    All Aircraft 19,879,016 7,984,009 169 84% 24 64% 6 366
    Sources: fixture
    {t3["3-7"]["title"]}
    Aircraft Category Block Hours Number of Aircraft Daily Utilization (hours)
    All Aircraft 19,754,718 6,380 19,735,582 8.5
    Source: fixture
    {t3["3-9"]["title"]}
    Aircraft Category Cargo Capacity Cargo Load Factor Average Block Speed (MPH)
    All Aircraft 2,142,095 733,310 93 48% 2 399
    Sources: fixture
    {t3["3-10"]["title"]}
    Aircraft Category Block Hours Number of Aircraft Daily Utilization (hours)
    All Aircraft 2,029,840 1,208 2,018,639 4.6
    Source: fixture
    """
    section_4 = f"""
    SECTION 4: AIRCRAFT OPERATING COSTS
    {t4["4-7"]["title"]}
    Aircraft Category Cost per Block Hour Maintenance Total Variable Block Hours
    All Aircraft $2,760 $1,005 $1,396 $5,161 $362 $256 $6 $13 $638 $5,799 19,582,623
    Sources: fixture
    {t4["4-8"]["title"]}
    Aircraft Category Cost per Block Hour Maintenance Total Variable Block Hours
    All Aircraft $5,574 $2,815 $2,470 $10,859 $1,034 $484 $28 $349 $1,895 $12,754 1,927,078
    Sources: fixture
    """
    return section_3, section_4


def test_faa_tables_keep_raw_units():
    # Adapted from canoe-transportation tests/fetching/test_assorted_sources.py::
    # test_faa_tables_select_only_requested_metrics_and_preserve_raw_units (silver keeps every column)
    section_3, section_4 = _faa_texts()
    sections = rules("faa")["sections"]
    records = []
    for name, text in (("section_3_capacity", section_3), ("section_4_operating_costs", section_4)):
        for table_id, table in sections[name]["tables"].items():
            records += pdf_tables._faa_table(text, table_id, table, name, "YE June 2023")
    frame = pd.DataFrame(records).set_index(["source_table", "column"])
    assert frame.loc[("Table 3-7", "average_daily_utilization"), "value"] == 8.5
    assert frame.loc[("Table 3-10", "average_daily_utilization"), "raw_value"] == "4.6"
    assert frame.loc[("Table 3-9", "cargo_capacity"), "value"] == 93
    assert frame.loc[("Table 3-6", "passenger_load_factor"), "raw_value"].endswith("%")
    assert frame.loc[("Table 4-7", "maintenance"), "value"] == 1005
    assert frame.loc[("Table 4-8", "maintenance"), "value_kind"] == "currency"


@pytest.mark.parametrize("mutation,message", [
    ("title", "is missing"), ("metric", "lost header label"), ("row", "row has"),
])
def test_faa_title_metric_and_short_row_failures(mutation, message):
    # Ported from canoe-transportation tests/fetching/test_assorted_sources.py::
    # test_faa_table_title_metric_and_multiline_row_failures
    section_3, _ = _faa_texts()
    if mutation == "title":
        section_3 = section_3.replace("Table 3-6:", "Table changed:")
    elif mutation == "metric":
        section_3 = section_3.replace("(MPH)", "(changed)")
    else:
        section_3 = section_3.replace("All Aircraft 19,879,016 7,984,009 169 84% 24 64% 6 366",
                                      "All Aircraft 19,879,016 7,984,009 169 84%")
    table = rules("faa")["sections"]["section_3_capacity"]["tables"]["3-6"]
    with pytest.raises(TransportSilverError, match=message):
        pdf_tables._faa_table(section_3, "3-6", table, "section_3_capacity", "YE June 2023")


def _moves_text(spec):
    # Fixture ported from canoe-transportation tests/fetching/test_assorted_sources.py::_moves5_table_text
    rows = [f"{age} 0.940 0.750 0.870 {1 - age / 100:.3f}"
            for age in range(spec["expected_ages"]["start"], spec["expected_ages"]["end"] + 1)]
    return "\n".join([spec["table_title"], *spec["class_header_fragments"], *rows, str(spec["source_page"])])


def _moves_pdf(path, spec, *, table_text=None, document_id=None, page_count=None):
    # Fixture ported from canoe-transportation tests/fetching/test_assorted_sources.py::_moves5_pdf
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = PdfWriter()
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica")})
    for index in range(page_count if page_count is not None else int(spec["pdf_page"])):
        page = writer.add_blank_page(width=612, height=792)
        text = ""
        if index == 0:
            text = f"Population and Activity of Onroad Vehicles in MOVES6\n{document_id or spec['document_id']}"
        if index == int(spec["pdf_page"]) - 1:
            text = table_text if table_text is not None else _moves_text(spec)
        if not text:
            continue
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
        content = DecodedStreamObject()
        lines = [line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") for line in text.splitlines()]
        content.set_data(("\n".join(["BT /F1 7 Tf 10 TL 35 760 Td", *[f"({line}) Tj T*" for line in lines]])
                          + "\nET").encode("ascii"))
        page[NameObject("/Contents")] = writer._add_object(content)
    with path.open("wb") as stream:
        writer.write(stream)


def test_moves_pdf_reads_all_classes(tmp_path):
    # Adapted from canoe-transportation tests/fetching/test_assorted_sources.py::
    # test_moves5_pdf_normalizes_three_native_annual_classes_with_source_locators (silver keeps all four classes)
    spec = rules("epa_moves")
    path = tmp_path / "moves.pdf"
    _moves_pdf(path, spec)
    frame = pdf_tables.read_moves_survival(path)
    assert len(frame) == 4 * 41
    heavy = frame[frame.source_vehicle_class_label.eq(spec["class_columns"][-1])]
    assert heavy.vehicle_age.tolist() == list(range(41))
    assert heavy.annual_survival_rate.tolist() == pytest.approx([1 - age / 100 for age in range(41)])
    assert heavy.raw_value.iloc[1] == "0.990"


@pytest.mark.parametrize("mutation,message", [
    ("title", "table title"), ("class", "header changed"), ("missing_age", "age coverage"),
    ("duplicate_age", "age coverage"), ("missing_column", "age coverage"), ("rate_bounds", "above 1"),
    ("page", "page number changed"),
])
def test_moves_table_rejects_drift(mutation, message):
    # Ported from canoe-transportation tests/fetching/test_assorted_sources.py::test_moves5_table_contract_rejects_drift
    spec = rules("epa_moves")
    text = _moves_text(spec)
    text = {
        "title": lambda t: t.replace(spec["table_title"], "Unrelated table"),
        "class": lambda t: t.replace("Heavy-duty Vehicles", "Other Vehicles"),
        "missing_age": lambda t: t.replace("2 0.940 0.750 0.870 0.980\n", ""),
        "duplicate_age": lambda t: t.replace("2 0.940", "1 0.940"),
        "missing_column": lambda t: t.replace("2 0.940 0.750 0.870 0.980", "2 0.940 0.750 0.980"),
        "rate_bounds": lambda t: t.replace("2 0.940 0.750 0.870 0.980", "2 0.940 0.750 0.870 1.010"),
        "page": lambda t: t.removesuffix(str(spec["source_page"])) + "191",
    }[mutation](text)
    with pytest.raises(TransportSilverError, match=message):
        pdf_tables.parse_moves_table(text, spec)


@pytest.mark.parametrize("mutation,message", [
    ("page", "should be on page"), ("unreadable", "not a readable PDF"),
])
def test_moves_pdf_physical_failures(tmp_path, mutation, message):
    # Ported from canoe-transportation tests/fetching/test_assorted_sources.py::
    # test_moves5_physical_pdf_and_document_identity_failures (its hash and document-identity cases are covered
    # by the bronze pins)
    spec = rules("epa_moves")
    path = tmp_path / "moves.pdf"
    _moves_pdf(path, spec, page_count=2 if mutation == "page" else None)
    if mutation == "unreadable":
        path.write_bytes(b"%PDF-unreadable")
    with pytest.raises(TransportSilverError, match=message):
        pdf_tables.read_moves_survival(path)
