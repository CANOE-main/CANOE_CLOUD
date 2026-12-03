"""Silver registrations for the transport sector's bronze sources.

Table names follow the source (as the other sectors' silver does). Parsing lives
in the sibling modules; rules are in canoe_lake/transport_silver.yaml.
"""

from pathlib import Path

from canoe_lake.silver import register_silver
from canoe_lake.transport import manual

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
