"""Chuột, bàn phím và menu chuột phải ở những chỗ tự vẽ."""

import datetime as dt

import pytest

from conftest import discard
from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt6.QtGui import QIcon, QKeyEvent, QMouseEvent, QWheelEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QComboBox, QFileDialog, QLineEdit, QMenu, QToolTip
from ssql.ui import icons, theme
from ssql.ui import table as table_module
from ssql.ui.charts import HourMap, Series, TimeChart
from ssql.ui.dialogs import TextDialog
from ssql.ui.table import Column, DataTable
from ssql.ui.welcome import WelcomePage
from ssql.ui.widgets import ActionCard, Field


@pytest.fixture
def show(app):
    shown = []

    def place(widget, width=600, height=300):
        widget.resize(width, height)
        widget.show()
        shown.append(widget)
        app.processEvents()
        return widget

    yield place
    for widget in shown:
        discard(widget)


@pytest.fixture
def tips(monkeypatch):
    seen = []
    monkeypatch.setattr(QToolTip, "showText", lambda point, text, *a: seen.append(text))
    monkeypatch.setattr(QToolTip, "hideText", lambda: seen.append(None))
    return seen


@pytest.fixture
def press_in_menu(monkeypatch):
    """Menu mở ra thì bấm mục có tên cho sẵn; trả về danh sách các mục đã thấy."""
    class Menu(list):
        press = None

    seen = Menu()

    def run(menu, *a):
        seen[:] = [action.text() for action in menu.actions() if action.text()]
        for action in menu.actions():
            if action.text() == seen.press:
                action.trigger()

    monkeypatch.setattr(QMenu, "exec", run)
    return seen


def move(widget, x, y):
    point = QPointF(x, y)
    QApplication.sendEvent(widget, QMouseEvent(QEvent.Type.MouseMove, point, widget.mapToGlobal(point), Qt.MouseButton.NoButton,
                                               Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))


# --- Biểu đồ

def test_pointing_at_a_chart(show, tips):
    chart = show(TimeChart("Thử", [Series("a", "Đọc", "chart_blue")]))
    move(chart, 300, 100)
    assert tips == [] and chart._hover is None      # chưa có số đo nào
    for number in range(20):
        chart.add(1_800_000_000 + 30 * number, {"a": number})
    assert not chart.grab().isNull()        # một đường thì tô nền nhạt phía dưới
    move(chart, 599, 100)
    assert chart._hover == 19 and "<b>19</b>" in tips[-1]
    move(chart, 1, 100)
    assert chart._hover == 0
    QApplication.sendEvent(chart, QEvent(QEvent.Type.Leave))
    assert chart._hover is None
    QTest.keyClick(chart, Qt.Key.Key_A)
    assert chart._hover is None
    chart.clear()
    assert not chart.points and not chart.grab().isNull()


def test_menu_of_a_chart(show, press_in_menu):
    chart = show(TimeChart("Thử", [Series("a", "Đọc", "chart_blue")]))
    chart.add(1_800_000_000, {"a": 5})
    press_in_menu.press = "Sao chép số liệu"
    chart.customContextMenuRequested.emit(QPoint(5, 5))
    assert press_in_menu == ["Xem số liệu", "Sao chép số liệu"] and QApplication.clipboard().text().startswith("Lúc\tĐọc\n")
    press_in_menu.press = "Xem số liệu"
    chart.customContextMenuRequested.emit(QPoint(5, 5))
    assert chart.window().findChild(TextDialog).windowTitle() == "Thử"


def test_pointing_at_the_hour_map(show, tips):
    heat = show(HourMap("Redo", "lần"), 700, 200)
    day = dt.date(2026, 12, 25)
    heat.show_counts([day], {(day, 8): 4})
    left, top, width = heat._cell()
    move(heat, left + 8.5 * width, top + 4)
    assert "<b>4</b> lần<br>8:00 đến 9:00, 25/12/2026" in tips[-1]
    move(heat, left + 23.5 * width, top + 4)
    assert "<b>0</b>" in tips[-1]
    move(heat, 1, 1)
    assert tips[-1] is None


# --- Bảng số liệu

COLUMNS = [Column("name", "Tên"), Column("bytes", "Cỡ", "size")]


@pytest.fixture
def table(show):
    made = DataTable(COLUMNS, key=("name",), name="thu")
    made.show_rows([{"name": "a", "bytes": 1024**2}, {"name": "b", "bytes": None}])
    return show(made)


def point_of(table, row, column):
    return table.visualRect(table.proxy.index(row, column)).center()


def test_menu_of_a_table(table, press_in_menu):
    done = []
    table.more_actions = lambda menu, row: menu.addAction("Ngắt phiên…", lambda: done.append(row["name"]))
    table.setCurrentIndex(table.proxy.index(0, 0))
    press_in_menu.press = "Sao chép ô này"
    table.customContextMenuRequested.emit(point_of(table, 0, 1))
    assert press_in_menu == ["Ngắt phiên…", "Sao chép ô này", "Sao chép dòng đang chọn\tCtrl+C", "Xem đầy đủ dòng này", "Xuất ra file…"]
    assert QApplication.clipboard().text() == str(1024**2)
    press_in_menu.press = "Ngắt phiên…"
    table.customContextMenuRequested.emit(point_of(table, 0, 0))
    assert done == ["a"]
    press_in_menu.press = "Xem đầy đủ dòng này"
    table.customContextMenuRequested.emit(point_of(table, 0, 0))
    from PyQt6.QtWidgets import QPlainTextEdit

    assert table.window().findChild(TextDialog).findChild(QPlainTextEdit).toPlainText() == "Tên  a\nCỡ   1 MB"
    table.customContextMenuRequested.emit(QPoint(5, 280))       # chỗ trống bên dưới
    assert press_in_menu == ["Xuất ra file…"]


@pytest.mark.parametrize("name, kind, made", [("a", "CSV (*.csv)", "a.csv"), ("a", "Excel (*.xlsx)", "a.xlsx"), ("b.csv", "Excel (*.xlsx)", "b.csv"), ("", "", None)])
def test_export_of_a_table(table, tmp_path, monkeypatch, name, kind, made):
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(tmp_path / name) if name else "", kind))
    table.export()
    assert made is None or (tmp_path / made).stat().st_size > 0


def test_export_of_a_table_that_fails(table, tmp_path, monkeypatch):
    shown = []
    monkeypatch.setattr(table_module, "show_error", lambda *a: shown.append(str(a[2])))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(tmp_path / "x" / "a.csv"), ""))
    table.export()
    assert "No such file" in shown[0]


# --- Ô soạn thảo

def test_typing_brings_suggestions_and_ctrl_space_forces_them(window, wait):
    editor = window.new_sql().editor
    QTest.keyClicks(editor, "sele")
    assert editor.popup.isVisible() and editor.popup.count() == 1
    QTest.keyClick(editor, Qt.Key.Key_Backspace)
    assert editor.text() == "sel" and editor.popup.isVisible() and editor.popup.count() == 2
    QTest.keyClicks(editor, " ")
    assert not editor.popup.isVisible()
    QTest.keyClicks(editor, "x")
    QTest.keyClick(editor, Qt.Key.Key_Space, Qt.KeyboardModifier.ControlModifier)
    wait(lambda: not window.workspace.util.busy)
    assert editor.text() == "sel x" and editor.popup.isVisible()     # XX_ORDER_PKG
    editor.popup.show_items(1, [("a", "", "")])
    override = QKeyEvent(QEvent.Type.ShortcutOverride, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
    override.ignore()
    QApplication.sendEvent(editor, override)
    assert override.isAccepted()        # Esc đóng danh sách chứ không chạy phím tắt của cửa sổ
    QTest.mouseClick(editor.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(60, 5))
    editor.popup.show_items(1, [("a", "", "")])
    editor.mousePressEvent(QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(5, 5), QPointF(5, 5), Qt.MouseButton.LeftButton,
                                       Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    assert not editor.popup.isVisible()


def test_scrolling_hides_the_suggestions(window):
    editor = window.new_sql("x\n" * 200).editor
    editor.popup.show_items(1, [("a", "", "")])
    QApplication.sendEvent(editor.viewport(), QWheelEvent(
        QPointF(5, 5), QPointF(5, 5), QPoint(), QPoint(0, -120), Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase, False))
    assert not editor.popup.isVisible() and editor.firstVisibleLine() > 0


def test_input_method_sees_the_selection(window):
    editor = window.new_sql("đơn hàng\nx").editor
    query = Qt.InputMethodQuery
    editor.setSelection(0, 4, 0, 8)
    assert (editor.inputMethodQuery(query.ImCursorPosition), editor.inputMethodQuery(query.ImAnchorPosition)) == (8, 4)
    editor.setSelection(0, 0, 1, 1)
    assert editor.inputMethodQuery(query.ImAnchorPosition) == editor.inputMethodQuery(query.ImCursorPosition)
    assert editor.inputMethodQuery(query.ImSurroundingText) == "x"


# --- Ô nhập, thẻ, biểu tượng, màu

def test_clicking_a_label_goes_to_its_field(show, monkeypatch):
    first, second = QLineEdit(), QComboBox()
    second.addItems(["a", "b"])
    opened = []
    monkeypatch.setattr(QComboBox, "showPopup", lambda box: opened.append(box))
    show(field := Field("Tên", first))
    show(choice := Field("Kiểu", second))
    field.activateWindow()
    QTest.mouseClick(field.label, Qt.MouseButton.LeftButton)
    assert first.hasFocus() or field.window().focusWidget() is first
    QTest.mouseClick(choice.label, Qt.MouseButton.LeftButton)
    assert opened == [second]


def test_welcome_cards(show):
    page = show(WelcomePage(), 900, 500)
    pressed = []
    page.connect_wanted.connect(lambda: pressed.append("nối"))
    page.sql_wanted.connect(lambda: pressed.append("sql"))
    page.open_wanted.connect(lambda: pressed.append("mở"))
    connect, sql, open_ = page.findChildren(ActionCard)
    QTest.mouseClick(connect, Qt.MouseButton.LeftButton)
    for key in (Qt.Key.Key_Return, Qt.Key.Key_Space, Qt.Key.Key_A):
        QTest.keyClick(sql, key)
    QTest.mousePress(open_, Qt.MouseButton.LeftButton)
    QTest.mouseRelease(open_, Qt.MouseButton.LeftButton, pos=QPoint(-50, -50))      # kéo ra ngoài rồi mới thả
    assert pressed == ["nối", "sql", "sql"]


def test_every_icon_draws_something(app):
    for name in icons._SHAPES:
        picture = icons.icon(name).pixmap(32, 32).toImage()
        assert any(picture.pixelColor(x, y).alpha() for x in range(32) for y in range(32)), name
    copy = QIcon(icons.icon("info"))
    copy.addPixmap(icons.icon("error").pixmap(16, 16))      # sửa bản sao thì Qt nhân bản phần vẽ
    assert not copy.isNull()
    assert not icons.icon("lock").pixmap(24, 24, QIcon.Mode.Disabled).isNull()


def test_following_the_desktop(app, monkeypatch):
    class Hints:
        scheme = Qt.ColorScheme.Dark

        def colorScheme(self):
            return self.scheme

        def setColorScheme(self, _wanted):      # chỉ dùng trên Windows
            pass

    hints = Hints()
    monkeypatch.setattr(app, "styleHints", lambda: hints, raising=False)
    try:
        theme.apply(app, "system")
        assert theme.current() is theme.DARK
        hints.scheme = Qt.ColorScheme.Light
        theme.apply(app, "system")
        assert theme.current() is theme.LIGHT
        theme.apply(app, "không có")
        assert theme.current() is theme.LIGHT
    finally:
        monkeypatch.undo()
        theme.apply(app, "light")
