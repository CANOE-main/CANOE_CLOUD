"""Tables read from PDF text: EPA MOVES6 Table C-1 and FAA Economic Values sections 3 and 4.

Ported from canoe-transportation's assorted_sources (normalize_moves5_survival and
normalize_faa) at 01735f1, which use pypdf's layout text. Silver keeps every column of
the tables transport reads: all four MOVES vehicle classes (transport uses three) and
every All Aircraft column of the six FAA tables (transport uses a few metrics).
"""

from __future__ import annotations

import re
from pathlib import Path

import pandas as pd
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from canoe_lake.transport.common import TransportSilverError, numeric, rules


def _squash(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def _reader(path: Path) -> PdfReader:
    try:
        reader = PdfReader(path)
        if reader.is_encrypted and reader.decrypt("") == 0:
            raise TransportSilverError(f"{path.name} is encrypted")
        len(reader.pages)  # forces the page tree to load
    except (PdfReadError, OSError, ValueError) as exc:
        if isinstance(exc, TransportSilverError):
            raise
        raise TransportSilverError(f"{path.name} is not a readable PDF") from exc
    return reader


def read_moves_survival(path: Path) -> pd.DataFrame:
    """Table C-1 "Vehicle survival rate by age" from the MOVES6 population and activity report."""
    spec = rules("epa_moves")
    reader = _reader(path)
    page = int(spec["pdf_page"])
    if len(reader.pages) < page:
        raise TransportSilverError(f"MOVES PDF has {len(reader.pages)} pages; Table C-1 should be on page {page}")
    return parse_moves_table(reader.pages[page - 1].extract_text(extraction_mode="layout") or "", spec)


def parse_moves_table(text: str, spec: dict) -> pd.DataFrame:
    """Rows of Table C-1 from the page's layout text (assorted_sources.parse_moves5_survival_table_text)."""
    flat = _squash(text)
    if _squash(spec["table_title"]) not in flat:
        raise TransportSilverError(f"MOVES PDF page {spec['pdf_page']} no longer holds the table title "
                                   f"{spec['table_title']!r}")
    for fragment in spec["class_header_fragments"]:
        if _squash(fragment) not in flat:
            raise TransportSilverError(f"MOVES table header changed: {fragment!r}")
    if text.strip().splitlines()[-1].strip() != str(spec["source_page"]):
        raise TransportSilverError("MOVES table's printed page number changed")
    classes = spec["class_columns"]
    number = r"[+-]?\d+(?:\.\d+)?"
    rows = re.compile(rf"^\s*(\d+)\s+({number}(?:\s+{number}){{{len(classes) - 1}}})\s*$", re.MULTILINE)
    matched = [(int(m[1]), m[2].split()) for m in rows.finditer(text)]
    ages = list(range(int(spec["expected_ages"]["start"]), int(spec["expected_ages"]["end"]) + 1))
    if [age for age, _ in matched] != ages:
        raise TransportSilverError(f"MOVES age coverage changed: {[age for age, _ in matched]}")
    records = []
    for column, label in enumerate(classes, start=1):
        for age, values in matched:
            raw = values[column - 1]
            records.append({
                "source_vehicle_class_label": label, "vehicle_age": age,
                "annual_survival_rate": numeric(raw, context=f"MOVES {label} age {age}", minimum=0.0, maximum=1.0),
                "raw_value": raw, "unit": spec["unit"], "source_table": spec["source_table"],
                "source_pdf_page": int(spec["pdf_page"]), "source_page": int(spec["source_page"]),
                "source_document_id": spec["document_id"],
            })
    return pd.DataFrame(records)


def _faa_value(raw: str) -> tuple[float, str]:
    """The number in an FAA cell and what it was: percent, currency or plain number."""
    if raw.endswith("%"):
        return numeric(raw[:-1].replace(",", ""), context=raw), "percent"
    if raw.startswith("$"):
        return numeric(raw[1:].replace(",", ""), context=raw), "currency"
    return numeric(raw.replace(",", ""), context=raw), "number"


def _faa_table(text: str, table_id: str, table: dict, section: str, data_period: str) -> list[dict]:
    flat = _squash(text)
    title = _squash(table["title"])
    start = flat.find(title)
    if start < 0:
        raise TransportSilverError(f"FAA PDF is missing {title!r}")
    ends = [i for label in (" Sources:", " Source:") if (i := flat.find(label, start)) >= 0]
    if not ends:
        raise TransportSilverError(f"FAA Table {table_id} has no source line after it")
    segment = flat[start:min(ends)]
    for label in table["required_header_labels"]:
        if _squash(label) not in segment:
            raise TransportSilverError(f"FAA Table {table_id} lost header label {label!r}")
    category = table["aircraft_category"]
    index = segment.rfind(category)
    if index < 0:
        raise TransportSilverError(f"FAA Table {table_id} has no {category!r} row")
    tokens = re.findall(r"\$[\d,]+(?:\.\d+)?|[\d,]+(?:\.\d+)?%?", segment[index + len(category):].strip())
    columns = table["ordered_columns"]
    if len(tokens) != len(columns):
        raise TransportSilverError(f"FAA Table {table_id} {category} row has {len(tokens)} values: {tokens}")
    records = []
    for column, raw in zip(columns, tokens, strict=True):
        value, kind = _faa_value(raw)
        records.append({"source_section": section, "source_table": f"Table {table_id}",
                        "source_table_title": table["title"], "operating_group": table["operating_group"],
                        "aircraft_category": category, "column": column, "value": value, "value_kind": kind,
                        "raw_value": raw, "data_period": data_period})
    return records


def read_faa(folder: Path) -> pd.DataFrame:
    """The All Aircraft row of each configured FAA table, every column, in long form."""
    spec = rules("faa")
    records = []
    for section, section_spec in spec["sections"].items():
        reader = _reader(folder / section_spec["file"])
        text = "\n".join(page.extract_text(extraction_mode="layout") or "" for page in reader.pages)
        if len(_squash(text)) < int(spec["minimum_extracted_text_characters"]):
            raise TransportSilverError(f"{section_spec['file']} has no usable text layer")
        for table_id, table in section_spec["tables"].items():
            records.extend(_faa_table(text, table_id, table, section, spec["data_period"]))
    frame = pd.DataFrame(records)
    if frame.duplicated(["source_table", "aircraft_category", "column"]).any():
        raise TransportSilverError("FAA output repeats a table column")
    return frame
