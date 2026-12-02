"""Dunsky "Electric Vehicle Charging Infrastructure for Canada" (NRCan, February 2024) report tables.

The report is an HTML page whose tables are the source. Every table with an HTML id
is kept: row and column spans are expanded (as canoe-transportation's
dunsky_charger_inputs.expand_cells does) and each cell becomes one row of
``dunsky_report_cells``. ``dunsky_report_tables`` lists each table's caption and shape.
Values stay as published text (for example "6,200"); ``value`` is the number shown
(percentages are not divided by 100) and ``value_marker`` says whether it was a % or $ amount.
Transport's reviewed extraction of specific inputs from these tables is modelling and
stays with consumers.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path

import pandas as pd

from canoe_lake.transport.common import TransportSilverError, rules


class _ReportTables(HTMLParser):
    """Collect every table's caption and cells, with spans (dunsky_charger_inputs.ReportTables)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables, self.table, self.row, self.cell = {}, None, None, None
        self.caption = self.in_header = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "table":
            self.table = {"id": attrs.get("id"), "caption": "", "rows": []}
        elif self.table is not None:
            if tag == "caption":
                self.caption = True
            elif tag == "thead":
                self.in_header = True
            elif tag == "tr":
                self.row = {"header": self.in_header, "cells": []}
            elif tag in {"td", "th"} and self.row is not None:
                self.cell = {"text": "", "tag": tag, "rowspan": int(attrs.get("rowspan", 1)),
                             "colspan": int(attrs.get("colspan", 1))}
            elif tag == "br" and self.cell is not None:
                self.cell["text"] += " "

    def handle_data(self, data):
        if self.table is not None and self.caption:
            self.table["caption"] += data
        if self.cell is not None:
            self.cell["text"] += data

    def handle_endtag(self, tag):
        if self.table is None:
            return
        if tag in {"td", "th"} and self.cell is not None:
            self.cell["text"] = " ".join(self.cell["text"].split())
            self.row["cells"].append(self.cell)
            self.cell = None
        elif tag == "tr" and self.row is not None:
            self.table["rows"].append(self.row)
            self.row = None
        elif tag == "thead":
            self.in_header = False
        elif tag == "caption":
            self.caption = False
        elif tag == "table":
            key = self.table["id"]
            if key:
                if key in self.tables:
                    raise TransportSilverError(f"Duplicate Dunsky table id {key}")
                self.table["caption"] = " ".join(self.table["caption"].split())
                self.tables[key] = self.table
            self.table = None


def _expand(rows: list[dict]) -> list[list[str]]:
    grid: dict[tuple[int, int], str] = {}
    for i, row in enumerate(rows):
        j = 0
        for cell in row["cells"]:
            while (i, j) in grid:
                j += 1
            for dy in range(cell["rowspan"]):
                for dx in range(cell["colspan"]):
                    if (i + dy, j + dx) in grid:
                        raise TransportSilverError("Overlapping Dunsky table spans")
                    grid[i + dy, j + dx] = cell["text"]
            j += cell["colspan"]
    if not grid:
        return []
    width = max(j for _, j in grid) + 1
    if max(i for i, _ in grid) + 1 != len(rows) or any(
            (i, j) not in grid for i in range(len(rows)) for j in range(width)):
        raise TransportSilverError("Ragged Dunsky table after span expansion")
    return [[grid[i, j] for j in range(width)] for i in range(len(rows))]


NUMBER = re.compile(r"^-?\$?\d{1,3}(,\d{3})*(\.\d+)?%?$|^-?\$?\d+(\.\d+)?%?$")


def _number(text: str) -> tuple[float | None, str | None]:
    """The number shown in a cell and its marker: "8.0%" gives (8.0, "percent"), "$6,300" gives (6300.0, "dollars")."""
    if not NUMBER.match(text):
        return None, None
    value = float(text.replace("$", "").replace(",", "").replace("%", ""))
    return value, "percent" if text.endswith("%") else "dollars" if "$" in text else None


def read_dunsky(path: Path) -> dict[str, pd.DataFrame]:
    spec = rules("dunsky")
    text = path.read_bytes().decode("utf-8")
    parser = _ReportTables()
    parser.feed(text)
    missing = sorted(set(spec["required_tables"]) - set(parser.tables))
    if missing:
        raise TransportSilverError(f"Dunsky report is missing tables {missing}")
    index, cells = [], []
    for order, (table_id, table) in enumerate(parser.tables.items(), start=1):
        matrix = _expand(table["rows"])
        header_rows = sum(1 for row in table["rows"] if row["header"])
        index.append({"table_id": table_id, "table_order": order, "caption": table["caption"],
                      "rows": len(matrix), "columns": len(matrix[0]) if matrix else 0, "header_rows": header_rows})
        for r, row in enumerate(matrix):
            for c, value in enumerate(row):
                number, marker = _number(value)
                cells.append({"table_id": table_id, "row": r, "column": c, "is_header": r < header_rows,
                              "text": value, "value": number, "value_marker": marker})
    return {"tables": pd.DataFrame(index), "cells": pd.DataFrame(cells)}
