"""The optional spec / content sheet upload."""

from __future__ import annotations

import io

import pytest

from src.spec_sheet import UnreadableSpecSheet, load_spec_sheet_bytes, spec_block

openpyxl = pytest.importorskip("openpyxl")


def _xlsx(rows: list[list[object]]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_reads_content_sheet_layout():
    data = _xlsx(
        [
            ["Product Overview"],
            [None, None, None, "Nutritive Sweetener", "Honey, Coconut Sugar", "derived"],
            ["Brand", "Dancing Fish", None, "UPC / Barcode", "1 20000 00003 6"],
            [],
            ["Legal Name & Ingredient Information"],
            ["Field", "English (US)", "Notes"],
            ["Marketing Copy", "Start tapping, swishing & shaking your tail fins!"],
            [],
            ["Nutrition Values"],
            ["Nutrient Composition", "250g", None, "480g"],
            ["Calories", "166", "-", "319"],
        ]
    )
    text = load_spec_sheet_bytes(data, "sheet.xlsx")
    assert "Product Overview > Nutritive Sweetener: Honey, Coconut Sugar  (note: derived)" in text
    assert "Product Overview > Brand: Dancing Fish" in text
    assert "Product Overview > UPC / Barcode: 1 20000 00003 6" in text
    assert "Marketing Copy: Start tapping, swishing & shaking your tail fins!" in text
    assert "Calories: 250g=166; 250g %DV=-; 480g=319" in text


def test_reads_csv():
    text = load_spec_sheet_bytes(b"Net Weight,480g\nServings,8\n", "spec.csv")
    assert "Net Weight: 480g" in text and "Servings: 8" in text


@pytest.mark.parametrize(
    "data,name",
    [(b"not a workbook", "x.xlsx"), (b"", "x.xlsx"), (b"a,b", "x.xls")],
)
def test_bad_files_raise_friendly_error(data, name):
    with pytest.raises(UnreadableSpecSheet):
        load_spec_sheet_bytes(data, name)


def test_no_sheet_leaves_prompt_unchanged():
    # Keeps cached / recorded model replies valid for runs without a sheet.
    assert spec_block(None) == ""
    assert spec_block("   ") == ""
    assert "<spec_sheet>" in spec_block("Brand: Dancing Fish")
