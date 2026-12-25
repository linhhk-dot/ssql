"""Lưới kết quả: tải dần, xem dọc, sao chép, xuất file."""

import datetime as dt
import threading
from decimal import Decimal

import pytest

from conftest import discard
from PyQt6.QtCore import QItemSelection, QItemSelectionModel, Qt
from PyQt6.QtWidgets import QApplication, QFileDialog, QMenu
from ssql.core import export
from ssql.db.executor import RowSet
from ssql.ui import grid as grid_module
from ssql.ui.dialogs import TextDialog
from ssql.ui.grid import ResultGrid

COLUMNS = [("SO", "NUMBER"), ("TEN", "VARCHAR2"), ("NGAY", "DATE"), ("ANH", "BLOB")]


@pytest.fixture
def make(window):
    """Lưới với dữ liệu có sẵn, không cần chạy truy vấn."""
    made = []

    def grid(rows, columns=COLUMNS, sql="select 1"):
        shown = ResultGrid(RowSet(columns, list(rows), None, False), window.workspace.main, page=200, sql=sql)
        shown.resize(900, 400)
        shown.show()
        made.append(shown)
        return shown

    yield grid
    for shown in made:
        discard(shown)


@pytest.fixture
def query(window, wait):
    def run(sql):
        tab = window.new_sql(sql)
        tab.execute()
        wait(lambda: not tab.running)
        return tab.results.widget(0)

    return run


def select(grid, top, left, bottom, right, add=False):
    model = grid.model
    flag = QItemSelectionModel.SelectionFlag.Select if add else QItemSelectionModel.SelectionFlag.ClearAndSelect
    grid.table.selectionModel().select(QItemSelection(model.index(top, left), model.index(bottom, right)), flag)


def clipboard():
    return QApplication.clipboard().text()


ROWS = [
    (Decimal("1.50"), "Đơn hàng", dt.datetime(2026, 12, 25, 8, 5), b"\x01\xff"),
    (None, "a\tb\nc", None, None),
    (Decimal(3), "it's", dt.datetime(2026, 1, 2), b""),
]


def test_cells(make):
    grid = make(ROWS)
    text = lambda row, column, role=Qt.ItemDataRole.DisplayRole: grid.model.data(grid.model.index(row, column), role)
    assert [text(0, column) for column in range(4)] == ["1.50", "Đơn hàng", "25/12/2026 08:05:00", "01FF"]
    assert text(1, 0) == "" and text(1, 0, Qt.ItemDataRole.BackgroundRole) is not None      # NULL có nền riêng
    assert text(0, 0, Qt.ItemDataRole.BackgroundRole) is None and text(1, 1) == "a\tb c"
    assert text(0, 0, Qt.ItemDataRole.TextAlignmentRole) and text(0, 1, Qt.ItemDataRole.TextAlignmentRole) is None
    assert grid.model.headerData(1, Qt.Orientation.Horizontal) == "TEN"
    assert grid.model.headerData(1, Qt.Orientation.Horizontal, Qt.ItemDataRole.ToolTipRole) == "VARCHAR2"
    assert grid.model.headerData(1, Qt.Orientation.Vertical) == "2"


def test_large_values_are_cut_for_the_screen_only(make, monkeypatch):
    seen = []
    monkeypatch.setattr(export, "format_value", lambda value, real=export.format_value: seen.append(len(value)) or real(value))
    grid = make([("x" * 5_000_000, b"\x01" * 5_000_000)], [("A", "CLOB"), ("B", "BLOB")])
    QApplication.processEvents()
    assert len(grid.model.data(grid.model.index(0, 1))) == 301
    assert seen and max(seen) <= 301


def test_copy(make):
    grid = make(ROWS)
    select(grid, 0, 0, 1, 1)
    grid.copy()
    assert clipboard() == "1.50\tĐơn hàng\n\ta b c"
    grid.copy(header=True)
    assert clipboard().splitlines()[0] == "SO\tTEN"
    select(grid, 2, 1, 2, 1, add=True)      # chọn rời: lấy đủ các dòng và cột có dính vùng chọn
    grid.copy()
    assert clipboard().splitlines()[2] == "3\tit's"
    grid.table.clearSelection()
    QApplication.clipboard().setText("cũ")
    grid.copy()
    grid.copy_in_list()
    assert clipboard() == "cũ"


def test_copy_as_a_list_for_in(make):
    grid = make([("a",), ("it's",), ("a",), (None,)], [("X", "VARCHAR2")])
    grid.table.selectAll()
    grid.copy_in_list()
    assert clipboard() == "('a', 'it''s', NULL)"
    grid = make(ROWS)
    select(grid, 0, 2, 2, 2)
    grid.copy_in_list()
    assert clipboard() == "(TO_DATE('2026-12-25 08:05:00', 'YYYY-MM-DD HH24:MI:SS'), NULL, TO_DATE('2026-01-02 00:00:00', 'YYYY-MM-DD HH24:MI:SS'))"


def test_copy_everything_from_a_large_result(make):
    import time

    grid = make([(Decimal(number), "x", None, None) for number in range(50_000)])
    grid.table.selectAll()
    started = time.perf_counter()
    grid.copy()
    assert time.perf_counter() - started < 3 and clipboard().count("\n") == 49_999


def test_record_view(make):
    grid = make(ROWS)
    grid.table.setCurrentIndex(grid.model.index(1, 2))
    grid.vertical.setChecked(True)
    assert grid.model.rowCount() == 4 and grid.model.columnCount() == 1 and grid.table.currentIndex().row() == 2
    assert grid.model.headerData(0, Qt.Orientation.Horizontal) == "Dòng 2" and grid.model.headerData(3, Qt.Orientation.Vertical) == "ANH"
    grid.next.click()
    assert grid.model.record == 2 and grid.table.currentIndex().row() == 2
    grid.next.click()
    assert grid.model.record == 2       # đang ở bản ghi cuối
    select(grid, 0, 0, 1, 0)
    grid.copy()
    assert clipboard() == "3\tit's"
    for _ in range(4):
        grid.previous.click()
    assert grid.model.record == 0
    grid.vertical.setChecked(False)
    assert grid.model.rowCount() == 3 and grid.previous.isHidden() and grid.table.currentIndex().row() == 0


def test_record_view_of_an_empty_result(make):
    grid = make([])
    grid.vertical.setChecked(True)
    assert not grid.vertical.isChecked() and grid.model.rowCount() == 0
    grid.copy()


def test_record_view_loads_the_next_page(query, wait):
    grid = query("select * from t")
    grid.table.setCurrentIndex(grid.model.index(199, 0))
    grid.vertical.setChecked(True)
    grid.next.click()
    wait(lambda: len(grid.model.rowset.rows) == 400)
    assert grid.model.record == 199
    grid.next.click()
    assert grid.model.record == 200
    grid.vertical.setChecked(False)
    assert grid.model.rowCount() == 400


def test_stop_while_loading_everything(query, wait, monkeypatch):
    monkeypatch.setattr(grid_module, "_FETCH_ALL_CHUNK", 100)
    grid = query("select * from t")
    done = []
    grid.load_all(lambda: done.append(True))
    grid.stop()
    wait(lambda: not grid._fetching)
    assert len(grid.model.rowset.rows) == 300 and not done and grid.more.isEnabled()
    grid.load_all(lambda: done.append(True))
    wait(lambda: done)
    assert len(grid.model.rowset.rows) == 1000 and not grid.more.isEnabled() and "1.000 dòng" in grid.status.text()


def test_scrolling_down_asks_for_more(query, wait):
    grid = query("select * from t")
    grid.table.scrollToBottom()
    wait(lambda: len(grid.model.rowset.rows) > 200)


def test_no_more_rows_after_the_connection_is_gone(query, window, wait):
    grid = query("select * from t")
    window.workspace.disconnect()
    grid.load_more()
    grid._refresh()
    grid.release()
    assert not grid._fetching and not grid.more.isEnabled() and grid.save.isEnabled()


def test_long_value_window(make, monkeypatch):
    monkeypatch.setattr(grid_module, "_MAX_VIEW", 10)
    grid = make([("x" * 25, None)], [("A", "CLOB"), ("B", "CLOB")])
    grid.table.doubleClicked.emit(grid.model.index(0, 0))
    grid.table.doubleClicked.emit(grid.model.index(0, 1))
    grid._open_value(grid.model.index(5, 5))
    first, second = grid.findChildren(TextDialog)
    from PyQt6.QtWidgets import QPlainTextEdit

    assert first.findChild(QPlainTextEdit).toPlainText() == "x" * 10 + "\n\n… mới hiện 10 trên 25. Xuất ra file CSV để có đủ."
    assert first.windowTitle() == "A" and second.findChild(QPlainTextEdit).toPlainText() == ""


def test_context_menu(make, monkeypatch):
    grid = make(ROWS)
    shown = []
    monkeypatch.setattr(QMenu, "exec", lambda self, *a: shown.extend(action.text() for action in self.actions() if action.text()))
    grid.table.customContextMenuRequested.emit(grid.table.rect().center())
    assert shown == ["Sao chép\tCtrl+C", "Sao chép kèm tên cột", "Sao chép thành danh sách IN (…)", "Xem giá trị", "Xuất ra file…"]


# --- Xuất file

@pytest.fixture
def messages(monkeypatch):
    shown = []
    monkeypatch.setattr(grid_module, "show_error", lambda parent, title, error: shown.append(f"{title}: {error}"))
    return shown


def ask_for(monkeypatch, path, kind="Excel (*.xlsx)"):
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(path) if path else "", kind))


def test_export_runs_in_the_background(make, tmp_path, wait, monkeypatch, messages):
    hold = threading.Event()
    monkeypatch.setattr(export, "write_file", lambda *a, real=export.write_file: hold.wait(5) and real(*a))
    grid, said = make(ROWS), []
    grid.message.connect(said.append)
    ask_for(monkeypatch, tmp_path / "ket_qua", "CSV (*.csv)")
    grid.save.click()
    assert "đang xuất…" in grid.status.text() and not grid.save.isEnabled()
    hold.set()
    wait(lambda: said)
    assert said == [f"Đã xuất 3 dòng ra {tmp_path / 'ket_qua.csv'}"] and grid.save.isEnabled() and not messages
    assert (tmp_path / "ket_qua.csv").read_text("utf-8-sig").splitlines()[1] == "1.50,Đơn hàng,25/12/2026 08:05:00,01FF"


@pytest.mark.parametrize("choice, rows", [(0, 1000), (1, 200), (-1, None)])
def test_export_of_a_result_not_fully_loaded(query, tmp_path, wait, monkeypatch, messages, choice, rows):
    grid, said = query("select * from t"), []
    grid.message.connect(said.append)
    monkeypatch.setattr(grid_module, "choose", lambda *a, **k: choice)
    ask_for(monkeypatch, tmp_path / "a.csv")
    grid.export()
    if rows is None:
        assert not grid._fetching and not grid._exporting
        return
    wait(lambda: said)
    assert said[0].startswith(f"Đã xuất {rows} dòng")


def test_export_cancelled(make, monkeypatch, messages):
    ask_for(monkeypatch, None)
    grid = make(ROWS)
    grid.export()
    assert not grid._exporting


def test_export_that_fails_keeps_the_old_file(make, tmp_path, wait, monkeypatch, messages):
    path = tmp_path / "xuat" / "a.csv"
    path.parent.mkdir()
    path.write_text("cũ", "utf-8")

    def full(*a):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(export, "write_csv", full)
    grid = make(ROWS)
    grid.export_to(str(path))
    wait(lambda: messages)
    assert "No space left" in messages[0] and grid.save.isEnabled()
    assert path.read_text("utf-8") == "cũ" and [item.name for item in path.parent.iterdir()] == ["a.csv"]


def test_closing_the_tab_during_an_export(query, window, tmp_path, wait, monkeypatch, messages):
    """File vẫn được ghi xong, chỉ không còn chỗ để báo."""
    hold = threading.Event()
    monkeypatch.setattr(export, "write_file", lambda *a, real=export.write_file: hold.wait(5) and real(*a))
    grid = query("select * from t")
    grid.export_to(str(tmp_path / "a.csv"))
    window.close_tab(0)
    discard(grid)
    hold.set()
    wait(lambda: (tmp_path / "a.csv").exists())
    QApplication.processEvents()
    assert not messages
