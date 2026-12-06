"""Read a product content / specification sheet (.xlsx, .xlsm, .csv).

The spec sheet is the brand's own record of what the pack says: net weight,
servings, sweetener, marketing copy, UPC and so on. It is optional supporting
evidence. It never replaces the artwork - the artwork is what is printed - but
it lets the impact stage spot fields that follow from the email (a "Nutritive
Sweetener: Honey" field when honey is being replaced) and lets the conflict
stage flag where the sheet and the printed pack disagree.

The sheet is flattened into plain "Section > Field: value  (note: ...)" lines,
because a model reads that far more reliably than a grid of cell addresses.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

SPEC_EXTENSIONS = ("xlsx", "xlsm", "csv")

# Keeps a pathological sheet from swamping the prompt.
_MAX_CHARS = 20000


class UnreadableSpecSheet(ValueError):
    """The file could not be read as a spreadsheet."""


def _clean(value: object) -> str:
    if value is None:
        return ""
    text = str(value).replace("\r\n", "\n").strip()
    # Excel exports sometimes carry U+FFFD where an em dash was lost.
    return text.replace("�", "-")


def _rows_to_text(rows: list[list[str]], sheet_name: str = "") -> list[str]:
    """Turn a grid into labelled lines.

    Heuristics that fit the usual content-sheet layout:
      * a row with only its first cell filled is a section heading
      * otherwise cells pair up as label / value, with a trailing third cell
        treated as a note when the row is label-value-note shaped
      * a row of headers followed by numeric columns (a nutrition grid) is
        written out as "header: value" per cell
    """
    lines: list[str] = []
    section = sheet_name
    header: list[str] | None = None

    for raw in rows:
        cells = [_clean(c) for c in raw]
        while cells and not cells[-1]:
            cells.pop()
        if not any(cells):
            header = None
            continue

        filled = [c for c in cells if c]
        if len(filled) == 1 and cells[0]:
            section = cells[0]
            header = None
            continue

        prefix = f"{section} > " if section else ""

        # "Field | English (US) | Notes" style header rows, and nutrition
        # column headers such as "Nutrient Composition | 250g | | 480g".
        if cells[0].lower() in {"field", "nutrient composition"}:
            header = cells
            continue

        if header is not None and header[0].lower() == "field":
            # Field | value | Notes: read like an ordinary label/value row.
            line = f"{prefix}{cells[0]}: {cells[1] if len(cells) > 1 else '(blank)'}"
            if len(cells) > 2 and cells[2]:
                line += f"  (note: {cells[2]})"
            lines.append(line)
            continue

        if header is not None:
            parts = []
            for i, cell in enumerate(cells[1:], start=1):
                if not cell:
                    continue
                label = header[i] if i < len(header) and header[i] else ""
                if not label:
                    # An unlabelled column after a labelled one is its %DV.
                    j = i - 1
                    while j > 0 and not (j < len(header) and header[j]):
                        j -= 1
                    label = f"{header[j]} %DV" if j > 0 and j < len(header) else f"col{i}"
                parts.append(f"{label}={cell}")
            lines.append(f"{prefix}{cells[0]}: " + "; ".join(parts))
            continue

        # Label/value pairs, possibly two blocks side by side (A-C and D-F).
        i = 0
        while i < len(cells):
            label = cells[i]
            value = cells[i + 1] if i + 1 < len(cells) else ""
            note = cells[i + 2] if i + 2 < len(cells) else ""
            if label and value:
                line = f"{prefix}{label}: {value}"
                if note:
                    line += f"  (note: {note})"
                lines.append(line)
            elif label and not value and note:
                lines.append(f"{prefix}{label}: (blank)  (note: {note})")
            i += 3
    return lines


def _read_xlsx(data: bytes, display_name: str) -> str:
    try:
        from openpyxl import load_workbook
    except ImportError as exc:  # pragma: no cover - dependency is in requirements
        raise UnreadableSpecSheet(
            "Reading Excel files needs openpyxl. Run `pip install -r requirements.txt` "
            "and restart Streamlit."
        ) from exc
    try:
        workbook = load_workbook(io.BytesIO(data), data_only=True, read_only=True)
    except Exception as exc:  # noqa: BLE001 - any parse failure means "not a workbook"
        raise UnreadableSpecSheet(
            f"{display_name} could not be opened as an Excel workbook. Save it as "
            f".xlsx (not the older .xls) or export it as .csv and try again."
        ) from exc

    out: list[str] = []
    multiple = len(workbook.sheetnames) > 1
    for ws in workbook.worksheets:
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        lines = _rows_to_text(rows, ws.title if multiple else "")
        out.extend(lines)
    workbook.close()
    return "\n".join(out)


def _read_csv(data: bytes, display_name: str) -> str:
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:  # pragma: no cover - latin-1 never fails
        raise UnreadableSpecSheet(f"{display_name} is not readable text.")
    rows = list(csv.reader(io.StringIO(text)))
    return "\n".join(_rows_to_text(rows))


def load_spec_sheet_bytes(data: bytes, filename: str) -> str:
    """Flatten an uploaded spec sheet into labelled text lines."""
    display_name = Path(filename).name or "the spec sheet"
    suffix = Path(filename).suffix.lower().lstrip(".")
    if suffix not in SPEC_EXTENSIONS:
        raise UnreadableSpecSheet(
            f"{display_name} is not a supported spec sheet. Use .xlsx, .xlsm or .csv."
        )
    if not data:
        raise UnreadableSpecSheet(f"{display_name} is empty.")

    text = _read_csv(data, display_name) if suffix == "csv" else _read_xlsx(data, display_name)
    text = text.strip()
    if not text:
        raise UnreadableSpecSheet(f"{display_name} has no readable content.")
    if len(text) > _MAX_CHARS:
        text = text[:_MAX_CHARS] + "\n... (sheet truncated)"
    return text


def load_spec_sheet(path: str | Path) -> str:
    path = Path(path)
    return load_spec_sheet_bytes(path.read_bytes(), path.name)


SPEC_GUIDANCE = """\
<spec_sheet_guidance>
The brand's product content / specification sheet is attached below. It is the
brand's record of the pack's content, NOT what is printed. Use it like this:

* The ARTWORK INVENTORY remains the only source for `current_value` and
  `location`. Never create a row for something that is only in the sheet.
* Use the sheet as supporting evidence when deciding knock-on effects (for
  example a sweetener, oil, net-weight, servings or marketing-copy field that
  the email's changes make out of date).
* Where the sheet and the printed artwork disagree on a fact relevant to a
  change, raise it as a question and quote both values.
* Fields in the sheet that the email makes out of date are worth noting in a
  candidate question so the brand manager can update the sheet too.
</spec_sheet_guidance>
"""


def spec_block(spec_text: str | None) -> str:
    """The prompt fragment for a spec sheet, or "" when there is none.

    Returning "" (not an empty tag) keeps the request byte-identical to a run
    without a sheet, so cached and recorded replies still match.
    """
    if not spec_text or not spec_text.strip():
        return ""
    return f"\n\n{SPEC_GUIDANCE}\n<spec_sheet>\n{spec_text.strip()}\n</spec_sheet>"


if __name__ == "__main__":  # pragma: no cover
    import sys

    print(load_spec_sheet(sys.argv[1]))
