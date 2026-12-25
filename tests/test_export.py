import csv
import datetime as dt
from decimal import Decimal

import openpyxl
import pytest

from ssql.core.export import format_value, preview, sql_literal, to_tsv, write_csv, write_file, write_xlsx

ROW = (Decimal("1.50"), "=1+1", None, dt.datetime(2026, 12, 25), dt.datetime(2026, 12, 25, 8, 5), "Đơn hàng\nmới")


def test_format():
    assert [format_value(v) for v in ROW] == ["1.50", "=1+1", "", "25/12/2026", "25/12/2026 08:05:00", "Đơn hàng\nmới"]
    assert format_value(Decimal("1E+3")) == "1000"
    assert format_value(b"\x01\xff") == "01FF"


def test_literals():
    assert sql_literal("it's") == "'it''s'"
    assert sql_literal(None) == "NULL"
    assert sql_literal(ROW[3]).startswith("TO_DATE('2026-12-25 00:00:00'")


def test_tsv():
    assert to_tsv([("a\tb", None)], ["X", "Y"]) == "X\tY\na b\t"


def test_csv(tmp_path):
    path = tmp_path / "a.csv"
    assert write_csv(str(path), ["A"] * 6, [ROW]) == 1
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")
    with open(path, encoding="utf-8-sig", newline="") as handle:
        assert list(csv.reader(handle))[1][5] == "Đơn hàng\nmới"


def test_xlsx(tmp_path):
    path = tmp_path / "a.xlsx"
    long_number = Decimal("12345678901234567890")
    write_xlsx(str(path), list("ABCDEFG"), [(*ROW, long_number)], sql="select 1")
    book = openpyxl.load_workbook(path)
    cells = [cell for cell in book["Kết quả"][2]]
    assert cells[0].value == 1.5
    assert (cells[1].value, cells[1].data_type) == ("=1+1", "s")
    assert cells[3].value == dt.datetime(2026, 12, 25)
    assert cells[6].value == "12345678901234567890"
    assert book["SQL"]["A1"].value == "select 1"


# --- Giá trị ít gặp

class YearMonth:
    """Như oracledb.IntervalYM."""

    def __init__(self, years, months):
        self.years, self.months = years, months


@pytest.mark.parametrize("value, shown", [
    (dt.timedelta(days=3, hours=4, minutes=5, seconds=6), "+03 04:05:06"),
    (-dt.timedelta(days=1, seconds=1), "-01 00:00:01"),
    (dt.timedelta(milliseconds=1500), "+00 00:00:01.500000"),
    (YearMonth(2, 3), "+02-03"), (YearMonth(-1, -6), "-01-06"),
    ({"mã": [1, dt.datetime(2026, 12, 25)]}, '{"mã": [1, "25/12/2026"]}'), ([], "[]"),
    (dt.date(2026, 12, 25), "25/12/2026"), (dt.datetime(2026, 12, 25, 1, 2, 3, 450000), "25/12/2026 01:02:03.45"),
    (dt.datetime(1, 1, 1), "01/01/0001"), (float("inf"), "inf"), (0.1, "0.1"), (True, "True"), ("", ""),
    (Decimal("0E-10"), "0.0000000000"), (Decimal("1E+20"), "100000000000000000000"), (bytearray(b"\x0a"), "0A"),
])
def test_rare_types(value, shown):
    assert format_value(value) == shown


def test_preview():
    assert preview("a\nb", 10) == "a b" and preview(None, 10) == ""
    assert preview("x" * 11, 10) == "x" * 10 + "…" and preview("x" * 10, 10) == "x" * 10
    assert preview(b"\xff" * 1000, 4) == "FFFF…" and preview(Decimal("12345"), 3) == "123…"


def test_literals_of_other_types():
    assert sql_literal(Decimal("1.50")) == "1.50" and sql_literal(True) == "'True'"
    assert sql_literal(dt.datetime(2026, 12, 25, 1, 2, 3, 4)) == "TO_TIMESTAMP('2026-12-25 01:02:03.000004', 'YYYY-MM-DD HH24:MI:SS.FF6')"
    assert sql_literal(b"\x01") == "'01'"
    assert sql_literal(dt.datetime(1, 1, 1)) == "TO_DATE('0001-01-01 00:00:00', 'YYYY-MM-DD HH24:MI:SS')"


def test_values_excel_cannot_hold(tmp_path):
    path = tmp_path / "a.xlsx"
    row = (dt.datetime(1899, 12, 31, 5), dt.datetime(1900, 1, 1), float("nan"), float("-inf"), "a\x00b\x1f", "x" * 40_000,
           dt.datetime(2026, 12, 25, 1, tzinfo=dt.timezone.utc), dt.timedelta(days=1), Decimal("123456789012345"), Decimal("0.1234567890123456"))
    assert write_file(str(path), [str(n) for n in range(len(row))], [row]) == 1
    cells = [cell.value for cell in openpyxl.load_workbook(path)["Kết quả"][2]]
    assert cells[0] == "31/12/1899 05:00:00" and cells[1] == dt.datetime(1900, 1, 1) and cells[2:5] == ["nan", "-inf", "ab"]
    assert len(cells[5]) == 32_767 and cells[6] == dt.datetime(2026, 12, 25, 1) and cells[7] == "+01 00:00:00"
    assert cells[8] == 123456789012345 and cells[9] == "0.1234567890123456"


def test_too_many_rows_for_excel(tmp_path, monkeypatch):
    from ssql.core import export

    monkeypatch.setattr(export, "EXCEL_MAX_ROWS", 2)
    path = tmp_path / "xuat" / "a.xlsx"
    path.parent.mkdir()
    path.write_text("cũ", "utf-8")
    with pytest.raises(ValueError, match="hãy xuất CSV"):
        write_file(str(path), ["A"], [(1,), (2,), (3,)])
    assert path.read_text("utf-8") == "cũ" and len(list(path.parent.iterdir())) == 1
    assert write_file(str(tmp_path / "A.CSV"), ["A"], [(1,), (2,), (3,)]) == 3


def test_folder_that_does_not_exist(tmp_path):
    with pytest.raises(OSError):
        write_file(str(tmp_path / "x" / "a.csv"), ["A"], [])
