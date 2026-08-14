from __future__ import annotations

import csv
import zipfile
from pathlib import Path
from unicodedata import category
from xml.sax.saxutils import escape


EXPORT_COLUMNS = [
    "name", "canonical_url", "region", "province", "city", "tags", "description",
    "public_phone", "public_email", "contact_form_url", "score", "score_breakdown_json",
    "verification_status", "sales_stage", "assigned_user", "last_contact_at",
    "next_action_at", "notes", "source_urls", "last_crawled_at", "data_use_note",
]

DATA_USE_NOTE = "信息来自公开企业页面，需要人工核验，不代表对方已同意营销联系。"


def export_csv(rows: list[dict], path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=EXPORT_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(_prepare_row(row) for row in rows)
    return target


def export_xlsx(rows: list[dict], path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        from openpyxl import Workbook  # type: ignore
    except ImportError:
        return _export_minimal_xlsx(rows, target)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "集成商线索"
    sheet.append(EXPORT_COLUMNS)
    for row in rows:
        prepared = _prepare_row(row)
        sheet.append([prepared.get(column, "") for column in EXPORT_COLUMNS])
    workbook.save(target)
    return target


def _export_minimal_xlsx(rows: list[dict], target: Path) -> Path:
    sheet_rows = [EXPORT_COLUMNS] + [[_prepare_row(row).get(column, "") for column in EXPORT_COLUMNS] for row in rows]
    xml_rows = []
    for row_index, values in enumerate(sheet_rows, start=1):
        cells = []
        for column_index, value in enumerate(values):
            column = _column_name(column_index + 1)
            cells.append(f'<c r="{column}{row_index}" t="inlineStr"><is><t>{escape(str(value))}</t></is></c>')
        xml_rows.append(f'<row r="{row_index}">' + "".join(cells) + "</row>")
    sheet_xml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>' + "".join(xml_rows) + "</sheetData></worksheet>"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>')
        archive.writestr("_rels/.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        archive.writestr("xl/workbook.xml", '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="集成商线索" sheetId="1" r:id="rId1"/></sheets></workbook>')
        archive.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
        archive.writestr("xl/worksheets/sheet1.xml", sheet_xml)
    return target


def _column_name(number: int) -> str:
    result = ""
    while number:
        number, remainder = divmod(number - 1, 26)
        result = chr(65 + remainder) + result
    return result


def _prepare_row(row: dict) -> dict:
    prepared = dict(row)
    aliases = {"company_name": "name", "collected_at": "last_crawled_at"}
    for source, target in aliases.items():
        if not prepared.get(target) and prepared.get(source):
            prepared[target] = prepared[source]
    return {
        column: _spreadsheet_safe(
            prepared.get(column, DATA_USE_NOTE if column == "data_use_note" else "")
        )
        for column in EXPORT_COLUMNS
    }


def _spreadsheet_safe(value: object) -> object:
    if not isinstance(value, str) or not value:
        return value
    first = value[0]
    cleaned = "".join(
        character
        for character in value
        if character in "\t\r\n" or category(character) != "Cc"
    )
    if first in "=+-@" or category(first) in {"Cc", "Cf"}:
        return f"'{cleaned}"
    return cleaned
