"""EPRI US-REGEN v2025 transportation assumptions (documentation page charts).

The page's data lives in a JavaScript module as object literals behind each chart.
Every chart on the page is kept, with every measure (vehicle type) in it, in long
form: one row per chart, technology, year and measure. Ported from
canoe-transportation's assorted_sources.normalize_regen at 01735f1, which extracts only
the Intercity Bus measure of charts 3 and 4. Null values (series the publisher left
empty) are kept as nulls.
"""

from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from pathlib import Path

import pandas as pd

from canoe_lake.transport.common import TransportSilverError, rules

CHART_CALL = re.compile(
    r'id:"(?P<id>chart\d+)",caption:"(?P<caption>[^"]*)",chartType:"[^"]+",'
    r'dataSource:(?P<data>[A-Za-z_$][A-Za-z0-9_$]*),fieldSource:(?P<fields>[A-Za-z_$][A-Za-z0-9_$]*),'
    r'keySource:(?P<keys>[A-Za-z_$][A-Za-z0-9_$]*),dimensionField:"(?P<dimension>[^"]+)",'
    r'categoryField:"(?P<category>[^"]+)",valueField:"[A-Za-z_$][A-Za-z0-9_$]*"}')


class _Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.title, self.in_title, self.links = "", False, []

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self.in_title = True
        elif tag == "link":
            self.links.append(dict(attrs))

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False

    def handle_data(self, data):
        if self.in_title:
            self.title += data


def _assignment(payload: str, variable: str) -> str:
    """The object or array literal assigned to a minified variable (assorted_sources._extract_js_assignment)."""
    match = re.compile(rf"(?:^|[,;]){re.escape(variable)}=").search(payload)
    if match is None:
        raise TransportSilverError(f"EPRI payload has no assignment to {variable!r}")
    start = match.end()
    opening = payload[start:start + 1]
    closing = {"[": "]", "{": "}"}.get(opening)
    if closing is None:
        raise TransportSilverError(f"EPRI assignment {variable!r} is not a structured literal")
    depth, quote, escaped = 0, None, False
    for index in range(start, len(payload)):
        character = payload[index]
        if quote is not None:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == quote:
                quote = None
            continue
        if character in {'"', "'"}:
            quote = character
        elif character == opening:
            depth += 1
        elif character == closing:
            depth -= 1
            if depth == 0:
                return payload[start:index + 1]
    raise TransportSilverError(f"EPRI assignment {variable!r} is unterminated")


def _literal(payload: str, variable: str):
    quoted = re.sub(r"([{,])([A-Za-z_$][A-Za-z0-9_$]*)\s*:", r'\1"\2":', _assignment(payload, variable))
    try:
        return json.loads(quoted)
    except json.JSONDecodeError as exc:
        raise TransportSilverError(f"EPRI assignment {variable!r} is not a supported literal") from exc


def _measures(payload: str, variable: str) -> dict:
    try:
        source = _literal(payload, variable)
    except TransportSilverError:
        match = re.search(r"measures:([A-Za-z_$][A-Za-z0-9_$]*)", _assignment(payload, variable))
        if match is None:
            raise
        source = _literal(payload, match.group(1))
    source = source.get("measures", source)
    if not isinstance(source, dict):
        raise TransportSilverError(f"EPRI field source {variable!r} is not a measure mapping")
    return source


def read_epri(folder: Path) -> pd.DataFrame:
    spec = rules("epri_regen")
    page = _Page()
    page.feed((folder / spec["page_file"]).read_text(encoding="utf-8"))
    if page.title.strip() != spec["page_title"]:
        raise TransportSilverError(f"EPRI page title changed: {page.title.strip()!r}")
    if not any(link.get("href") == spec["payload_href"] and "modulepreload" in link.get("rel", "").split()
               for link in page.links):
        raise TransportSilverError(f"EPRI page no longer links {spec['payload_href']}")
    payload = (folder / spec["payload_file"]).read_text(encoding="utf-8")
    calls = list(CHART_CALL.finditer(payload))
    if [c["id"] for c in calls] != spec["expected_charts"]:
        raise TransportSilverError(f"EPRI charts changed: {[c['id'] for c in calls]}")
    records = []
    for call in calls:
        data = _literal(payload, call["data"])
        keys = _literal(payload, call["keys"])
        measures = _measures(payload, call["fields"])
        labels = {str(k["Key"]): str(k["Name"]) for k in keys if k.get("Field") == call["dimension"]}
        seen = set()
        for item in data:
            technology, year = str(item[call["dimension"]]), int(item[call["category"]])
            if (technology, year) in seen:
                raise TransportSilverError(f"EPRI {call['id']} repeats {technology} {year}")
            seen.add((technology, year))
            if technology not in labels:
                raise TransportSilverError(f"EPRI {call['id']} technology {technology!r} has no label")
            for measure, meta in measures.items():
                value = item.get(measure)
                if value is not None and not isinstance(value, (int, float)):
                    raise TransportSilverError(f"EPRI {call['id']} {measure} {technology} {year} is not numeric")
                records.append({
                    "chart_id": call["id"], "chart_title": call["caption"], "measure_key": measure,
                    "measure": meta.get("title"), "unit": meta.get("dataUnit"),
                    "technology_key": technology, "technology": labels[technology], "year": year,
                    "value": None if value is None else float(value),
                    "source_element": f"{call['data']}.{measure}",
                })
    return pd.DataFrame(records).astype({"value": "float64"})
