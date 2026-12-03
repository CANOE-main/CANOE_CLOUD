"""Silver registrations for the transport sector's bronze sources.

Table names follow the source (as the other sectors' silver does). Parsing lives
in the sibling modules; rules are in canoe_lake/transport_silver.yaml.
"""

from pathlib import Path

from canoe_lake.silver import register_silver
from canoe_lake.transport import (afdc, atb, dunsky, epri, manual, model_outputs, nrcan, ontario, pdf_tables,
                                  research, statcan, tables, workbooks)

# --- Reviewed manual parameters (one bronze source per file) --------------------------

for _source in (
    "transport_manual_chargers",
    "transport_manual_cost_invest",
    "transport_manual_cost_variable",
    "transport_manual_efficiency",
    "transport_manual_lifetimes",
    "transport_manual_capacity_to_activity",
):
    register_silver(_source, bronze_source=_source)(
        lambda bronze_path, _source=_source: manual.read_manual(Path(bronze_path), _source))


# --- Plain tables ---------------------------------------------------------------------

@register_silver("bea_deflator", bronze_source="bea_deflator")
def transform_bea_deflator(bronze_path: Path):
    return tables.read_bea_deflator(bronze_path)


@register_silver("fueleconomy_vehicles", bronze_source="fueleconomy")
def transform_fueleconomy(bronze_path: Path):
    return tables.read_fueleconomy(bronze_path)


@register_silver("epa_omega_baseline", bronze_source="epa_omega")
def transform_epa_omega(bronze_path: Path):
    return tables.read_epa_omega(bronze_path)


@register_silver("gcam_ucd_transport", bronze_source="gcam")
def transform_gcam(bronze_path: Path):
    return tables.read_gcam(bronze_path)


@register_silver("izev_incentives", bronze_source="izev")
def transform_izev(bronze_path: Path):
    return tables.read_izev(bronze_path)


# --- Workbook ranges and survey tables ------------------------------------------------

@register_silver("nhtsa_cafe_survival", bronze_source="nhtsa_cafe")
def transform_nhtsa_cafe(bronze_path: Path):
    return workbooks.read_nhtsa_cafe(bronze_path)


@register_silver("eia_nems_scrappage", bronze_source="eia_nems")
def transform_eia_nems(bronze_path: Path):
    return workbooks.read_eia_nems(bronze_path)


@register_silver("nhts", bronze_source="nhts")
def transform_nhts(bronze_path: Path):
    return workbooks.read_nhts(bronze_path)


# --- Technology-growth research evidence ----------------------------------------------

@register_silver("hatch", bronze_source="hatch")
def transform_hatch(bronze_path: Path):
    return research.read_hatch(bronze_path)


@register_silver("eafo_norway", bronze_source="eafo")
def transform_eafo(bronze_path: Path):
    return research.read_eafo(bronze_path)


# --- NRCan ----------------------------------------------------------------------------

@register_silver("nrcan_ceud", bronze_source="nrcan_ceud_transport")
def transform_nrcan_ceud(bronze_path: Path):
    return nrcan.read_ceud(bronze_path)


@register_silver("nrcan_fcr", bronze_source="nrcan_fcr")
def transform_nrcan_fcr(bronze_path: Path):
    return nrcan.read_fuel_consumption_ratings(bronze_path)


# --- StatCan --------------------------------------------------------------------------

@register_silver("statcan_20100021", bronze_source="statcan_transport")
def transform_statcan_20100021(bronze_path: Path):
    return statcan.read_province_table(bronze_path, "20-10-0021-01")


@register_silver("statcan_20100025", bronze_source="statcan_transport")
def transform_statcan_20100025(bronze_path: Path):
    return statcan.read_split_by_level(bronze_path, "20-10-0025-01", "statcan_20100025")


@register_silver("statcan_23100142", bronze_source="statcan_transport")
def transform_statcan_23100142(bronze_path: Path):
    return statcan.read_table(bronze_path, "23-10-0142-01")


@register_silver("statcan_23100308", bronze_source="statcan_transport")
def transform_statcan_23100308(bronze_path: Path):
    return statcan.read_province_table(bronze_path, "23-10-0308-01")


@register_silver("statcan_34100254", bronze_source="statcan_transport")
def transform_statcan_34100254(bronze_path: Path):
    return statcan.read_province_table(bronze_path, "34-10-0254-01")


# --- ATB and Autonomie ----------------------------------------------------------------

@register_silver("atb_transport", bronze_source="atb_transport")
def transform_atb(bronze_path: Path):
    return atb.read_atb(bronze_path)


@register_silver("anl_bean_coefficients", bronze_source="anl_autonomie")
def transform_anl_bean(bronze_path: Path):
    return atb.read_bean_coefficients(bronze_path)


# --- AFDC -----------------------------------------------------------------------------

@register_silver("afdc_stations", bronze_source="afdc")
def transform_afdc(bronze_path: Path):
    return afdc.read_afdc(bronze_path)


# --- Registered model outputs ---------------------------------------------------------

@register_silver("greet_vehicle_cycle", bronze_source="greet_vehicle_cycle")
def transform_greet_vehicle_cycle(bronze_path: Path):
    return model_outputs.read_greet(bronze_path)


@register_silver("ramp_profiles", bronze_source="ramp_profiles")
def transform_ramp_profiles(bronze_path: Path):
    return model_outputs.read_ramp(bronze_path)


# --- Dunsky ---------------------------------------------------------------------------

@register_silver("dunsky_report", bronze_source="dunsky")
def transform_dunsky(bronze_path: Path):
    return dunsky.read_dunsky(bronze_path)


# --- Ontario MTO ----------------------------------------------------------------------

@register_silver("ontario_mto", bronze_source="ontario_mto")
def transform_ontario_mto(bronze_path: Path):
    return ontario.read_ontario(bronze_path)


# --- EPRI US-REGEN --------------------------------------------------------------------

@register_silver("epri_regen", bronze_source="epri_regen")
def transform_epri_regen(bronze_path: Path):
    return epri.read_epri(bronze_path)


# --- PDF tables -----------------------------------------------------------------------

@register_silver("epa_moves_survival", bronze_source="epa_moves")
def transform_epa_moves(bronze_path: Path):
    return pdf_tables.read_moves_survival(bronze_path)


@register_silver("faa_economic_values", bronze_source="faa")
def transform_faa(bronze_path: Path):
    return pdf_tables.read_faa(bronze_path)
