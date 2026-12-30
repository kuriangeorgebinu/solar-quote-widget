"""Line items from a spreadsheet with a clear header row. Quantities only: prices in an uploaded
file are never used, because pricing comes from the installer's rate card."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

HEADERS = {
    "description": {"description", "item", "item description", "material", "component", "product"},
    "quantity": {"qty", "quantity", "qté", "quantité", "count"},
    "code": {"sku", "code", "item code", "part number", "part no", "part no.", "model"},
    "unit": {"unit", "units", "uom", "unité"},
}
MAX_ROWS, MAX_COLUMNS, MAX_ITEMS = 5000, 60, 500


def _header(row: tuple[Any, ...]) -> dict[str, int]:
    found: dict[str, int] = {}
    for i, cell in enumerate(row):
        text = " ".join(str(cell).casefold().split()) if cell is not None else ""
        for name, words in HEADERS.items():
            if text in words and name not in found:
                found[name] = i
    return found if {"description", "quantity"} <= set(found) else {}


def _quantity(value: Any) -> str | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = Decimal(str(value).strip())
    except InvalidOperation:
        return None
    return format(number.normalize(), "f") if number.is_finite() and number > 0 else None


def read(path: Path) -> tuple[list[dict[str, Any]], str, list[str]]:
    """Items, all text (for classification) and notes."""
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter
    book = load_workbook(path, read_only=True, data_only=True)
    items: list[dict[str, Any]] = []
    words: list[str] = []
    notes: list[str] = []
    try:
        for sheet in book.worksheets:
            if sheet.sheet_state != "visible":
                notes.append(f"Hidden sheet '{sheet.title}' was not read.")
                continue
            words.append(sheet.title)
            columns: dict[str, int] = {}
            for n, row in enumerate(sheet.iter_rows(max_row=MAX_ROWS, max_col=MAX_COLUMNS, values_only=True), start=1):
                words += [str(c) for c in row if isinstance(c, str)][:20]
                if header := _header(row):
                    columns = header
                    continue
                if not columns:
                    continue
                cell = lambda name, row=row, columns=columns: row[columns[name]] if name in columns and columns[name] < len(row) else None
                description = " ".join(str(cell("description") or "").split())
                if not description or description.casefold().startswith(("total", "subtotal", "sub-total", "sous-total")):
                    continue
                quantity = _quantity(cell("quantity"))
                if quantity is None and cell("quantity") is None and cell("code") is None:
                    continue      # a section heading, not an item
                if len(items) == MAX_ITEMS:
                    notes.append(f"Only the first {MAX_ITEMS} items were read.")
                    return items, " ".join(words), notes
                items.append({"description": description[:200], "quantity": quantity,
                              "code": str(cell("code")).strip()[:80] if cell("code") is not None else None,
                              "unit": str(cell("unit")).strip()[:20] if cell("unit") is not None else None,
                              "cell": f"{sheet.title}!{get_column_letter(columns['quantity'] + 1)}{n}"})
    finally:
        book.close()
    return items, " ".join(words), notes
