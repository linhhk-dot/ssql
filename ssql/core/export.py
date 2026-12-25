"""Định dạng giá trị và xuất kết quả."""

from __future__ import annotations

import csv
import datetime as dt
import json
import math
import os
from contextlib import suppress
from decimal import Decimal
from pathlib import Path
from typing import Iterable, Sequence

EXCEL_MAX_ROWS = 1_048_575  # chưa tính dòng tiêu đề
EXCEL_MAX_TEXT = 32_767


def _day(value: dt.date) -> str:
    """Không dùng %Y: Python dưới 3.14 trên Linux viết năm 1 là "1" chứ không phải "0001"."""
    return f"{value.day:02d}/{value.month:02d}/{value.year:04d}"


def format_value(value) -> str:
    """Chuỗi hiển thị trên lưới. NULL là chuỗi rỗng."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, dt.datetime):
        text = _day(value)
        if value.time() != dt.time():
            text += value.strftime(" %H:%M:%S")
        if value.microsecond:
            text += f".{value.microsecond:06d}".rstrip("0")
        return text
    if isinstance(value, dt.date):
        return _day(value)
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).hex().upper()
    if isinstance(value, dt.timedelta):     # INTERVAL DAY TO SECOND, viết như Oracle
        rest = abs(value)
        minutes, seconds = divmod(rest.seconds, 60)
        text = f"{'-' if value < dt.timedelta() else '+'}{rest.days:02d} {minutes // 60:02d}:{minutes % 60:02d}:{seconds:02d}"
        return text + (f".{rest.microseconds:06d}" if rest.microseconds else "")
    if hasattr(value, "years") and hasattr(value, "months"):    # INTERVAL YEAR TO MONTH
        sign = "-" if value.years < 0 or value.months < 0 else "+"
        return f"{sign}{abs(value.years):02d}-{abs(value.months):02d}"
    if isinstance(value, (dict, list)):     # cột kiểu JSON
        return json.dumps(value, ensure_ascii=False, default=format_value)
    return str(value)


def preview(value, limit: int) -> str:
    """Phần đầu của giá trị, trên một dòng. Không đổi cả BLOB, CLOB lớn chỉ để vẽ vài chữ."""
    if isinstance(value, (str, bytes, bytearray)):
        value = value[: limit + 1]
    text = format_value(value)
    return (text[:limit] + "…" if len(text) > limit else text).replace("\n", " ")


def sql_literal(value) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
        return format_value(value)
    if isinstance(value, dt.datetime):
        text = value.replace(tzinfo=None).isoformat(" ")
        if value.microsecond:
            return f"TO_TIMESTAMP('{text}', 'YYYY-MM-DD HH24:MI:SS.FF6')"
        return f"TO_DATE('{text}', 'YYYY-MM-DD HH24:MI:SS')"
    return "'" + format_value(value).replace("'", "''") + "'"


def to_tsv(rows: Iterable[Sequence], header: Sequence[str] | None = None) -> str:
    def cell(value) -> str:
        return format_value(value).replace("\t", " ").replace("\r", "").replace("\n", " ")

    lines = ["\t".join(header)] if header else []
    lines += ["\t".join(cell(value) for value in row) for row in rows]
    return "\n".join(lines)


def write_file(path: str, header: Sequence[str], rows: Sequence[Sequence], sql: str = "") -> int:
    """Ghi ra CSV hoặc Excel tùy đuôi file, trả về số dòng.

    Ghi vào file tạm rồi mới đổi tên, để lỗi giữa chừng không để lại file cụt hay làm mất file cũ.
    """
    target = Path(path)
    temporary = target.with_name(f".{target.name}.dang-xuat")
    try:
        if target.suffix.lower() == ".csv":
            count = write_csv(str(temporary), header, rows)
        else:
            count = write_xlsx(str(temporary), header, rows, sql)
        os.replace(temporary, target)
    except BaseException:
        with suppress(OSError):
            temporary.unlink()
        raise
    return count


def write_csv(path: str, header: Sequence[str], rows: Iterable[Sequence]) -> int:
    """Ghi CSV UTF-8 có BOM để Excel mở đúng tiếng Việt."""
    count = 0
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        for row in rows:
            writer.writerow([format_value(value) for value in row])
            count += 1
    return count


def write_xlsx(path: str, header: Sequence[str], rows: Sequence[Sequence], sql: str = "") -> int:
    if len(rows) > EXCEL_MAX_ROWS:
        raise ValueError("Excel chỉ chứa được 1.048.575 dòng, hãy xuất CSV")
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    from openpyxl.styles import Font

    book = Workbook(write_only=True)
    sheet = book.create_sheet("Kết quả")
    sheet.freeze_panes = "A2"

    def text_cell(value: str, bold: bool = False):
        cell = WriteOnlyCell(sheet, ILLEGAL_CHARACTERS_RE.sub("", value)[:EXCEL_MAX_TEXT])
        cell.data_type = "s"  # chuỗi bắt đầu bằng "=" không được biến thành công thức
        if bold:
            cell.font = Font(bold=True)
        return cell

    def convert(value):
        if value is None:
            return None
        if isinstance(value, dt.datetime) and value.year >= 1900:       # Excel không có ngày nào trước 1900
            cell = WriteOnlyCell(sheet, value.replace(tzinfo=None))
            has_time = value.time() != dt.time()
            cell.number_format = "dd/mm/yyyy hh:mm:ss" if has_time else "dd/mm/yyyy"
            return cell
        if isinstance(value, float) and not math.isfinite(value):       # BINARY_DOUBLE vô cực, NaN
            return text_cell(str(value))
        if isinstance(value, (int, float)):
            return value
        if isinstance(value, Decimal):
            # Excel chỉ giữ 15 chữ số; số dài hơn để dạng chữ cho khỏi sai.
            return value if len(value.as_tuple().digits) <= 15 else text_cell(format_value(value))
        return text_cell(format_value(value))

    sheet.append([text_cell(name, bold=True) for name in header])
    for row in rows:
        sheet.append([convert(value) for value in row])
    if sql:
        note = book.create_sheet("SQL")
        note.append([text_cell(sql)])
    book.save(path)
    return len(rows)
