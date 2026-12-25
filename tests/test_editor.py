"""Ô soạn thảo: chú thích, tìm và thay, đánh dấu lỗi, gợi ý."""

import pytest

from conftest import discard
from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt6.QtGui import QKeyEvent, QWheelEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication
from ssql.db import dictionary
from ssql.ui.completion import Completer
from ssql.ui.editor import EditorPane, keyword_matches


@pytest.fixture
def pane(app):
    made = EditorPane(11)
    made.resize(700, 400)
    made.show()
    yield made
    discard(made)


@pytest.fixture
def editor(pane):
    return pane.editor


@pytest.mark.parametrize("before, after", [
    ("select 1\n\n  from t", "-- select 1\n\n--   from t"),
    ("--select 'a -- b'", "select 'a -- b'"),
    ("  -- a\n  --b", "  a\n  b"),
    ("-- a\nb", "-- -- a\n-- b"),
    ("đơn -- hàng", "-- đơn -- hàng"),
])
def test_toggle_comment(editor, before, after):
    editor.set_source(before)
    editor.selectAll()
    editor.toggle_comment()
    assert editor.text() == after


def test_comment_and_back_changes_nothing(editor):
    text = "begin\n  x := 'Đ';  -- ghi chú\n\n  --cũ\nend;"
    editor.set_source(text)
    for _ in range(2):
        editor.selectAll()
        editor.toggle_comment()
    assert editor.text() == text


def test_comment_the_line_at_the_cursor(editor):
    editor.set_source("a\nb\nc")
    editor.setCursorPosition(1, 0)
    editor.toggle_comment()
    assert editor.text() == "a\n-- b\nc"
    editor.setSelection(0, 0, 1, 0)     # con trỏ ở đầu dòng kế thì dòng đó không tính
    editor.toggle_comment()
    assert editor.text() == "-- a\n-- b\nc"


def test_case_and_duplicate(editor):
    editor.set_source("select đơn\nx")
    editor.change_case(True)        # chưa chọn gì thì không đổi
    assert editor.text() == "select đơn\nx"
    editor.setSelection(0, 0, 0, 10)
    editor.change_case(True)
    assert editor.text() == "SELECT ĐƠN\nx" and editor.selectedText() == "SELECT ĐƠN"
    editor.change_case(False)
    editor.duplicate_line()
    assert editor.text() == "select đơn\nselect đơn\nx"


def test_positions_count_characters(editor):
    editor.set_source("select 'Đặng 😀' x\nfrom t")
    editor.setCursorPosition(1, 0)
    assert editor.cursor_offset() == editor.text().index("from")
    editor.setSelection(0, 7, 1, 4)
    first, last = editor.selection_offsets()
    assert editor.text()[first:last] == "'Đặng 😀' x\nfrom"
    editor.set_source("")
    assert editor.cursor_offset() == 0 and editor.selection_offsets() is None


def test_find_and_replace(pane, editor):
    editor.set_source("a B a\nb a")
    editor.setSelection(0, 2, 0, 3)
    pane.open_bar()
    assert pane.bar.isVisible() and pane.query.text() == "B"
    assert pane.find() and editor.getSelection() == (1, 0, 1, 1)
    assert pane.find() and editor.getSelection() == (0, 2, 0, 3)        # quay vòng
    assert pane.find(False) and editor.getSelection() == (1, 0, 1, 1)
    pane.case.setChecked(True)
    pane.query.setText("b")
    pane.replacement.setText("bb")
    pane.replace_all()
    assert editor.text() == "a B a\nbb a" and pane.message.text() == "Đã thay 1 chỗ"
    pane.query.setText("zzz")
    assert not pane.find() and pane.message.text() == "Không tìm thấy"
    pane.query.setText("a")
    pane.replacement.setText("")
    editor.setSelection(0, 0, 0, 1)
    pane.replace_one()
    assert editor.text() == " B a\nbb a"
    pane.query.setText("")
    pane.replace_all()
    assert not pane.find()
    pane.activateWindow()       # phím tắt chỉ chạy trong cửa sổ đang dùng
    QApplication.processEvents()
    QTest.keyClick(pane.query, Qt.Key.Key_Escape)
    assert not pane.bar.isVisible()


def test_replace_all_is_one_undo_and_never_loops(pane, editor):
    editor.set_source("x x x")
    pane.query.setText("x")
    pane.replacement.setText("xx")
    pane.replace_all()
    assert editor.text() == "xx xx xx"
    editor.undo()
    assert editor.text() == "x x x"


def test_error_marks(editor):
    editor.set_source("select a\nfrom t")
    editor.show_error(0, 7, "PLS-1")
    editor.show_error(0, 7, "PLS-2")
    editor.show_error(99, 500, "ở ngoài")
    assert editor.note(0) == "PLS-1\nPLS-2" and editor.note(1) == "ở ngoài"
    assert _shown_note_lines(editor) == [2, 1]
    editor.clear_errors()
    assert editor.note(0) == "" == editor.note(1) and _shown_note_lines(editor) == [0, 0]
    editor.show_error(0, 0, "mới")
    assert editor.note(0) == "mới"
    editor.set_source("x\ny")
    assert editor.note(0) == "" and _shown_note_lines(editor) == [0, 0]
    editor.set_source("")
    editor.show_error(0, None)
    editor.go_to(5, 5)


def _shown_note_lines(editor):
    """Số dòng ghi chú Scintilla đang vẽ dưới hai dòng đầu."""
    return [editor.SendScintilla(editor.SCI_ANNOTATIONGETLINES, line) for line in (0, 1)]


def test_error_notes_look_the_same_after_many_errors(editor, app):
    """Mỗi ghi chú xin một kiểu mới thì sau 24 lỗi QScintilla hết chỗ và ghi chú mất màu."""
    from ssql.ui import theme

    for number in range(100):
        editor.clear_errors()
        editor.show_error(0, 0, f"lỗi {number}")
    for appearance in ("dark", "light"):
        theme.apply(app, appearance)
        style = editor.SendScintilla(editor.SCI_ANNOTATIONGETSTYLE, 0) + editor.SendScintilla(editor.SCI_ANNOTATIONGETSTYLEOFFSET)
        paper = editor.SendScintilla(editor.SCI_STYLEGETBACK, style)
        wanted = theme.QColor(theme.color("error_soft"))
        assert (paper & 255, paper >> 8 & 255, paper >> 16 & 255) == (wanted.red(), wanted.green(), wanted.blue())


def test_windows_line_ends(editor):
    editor.set_source("a\r\nb\rc")
    assert editor.text() == "a\nb\nc" and not editor.isModified()


def test_insert_replaces_the_selection(editor):
    editor.set_source("select x from t")
    editor.setSelection(0, 7, 0, 8)
    editor.insert_at_cursor("mã")
    assert editor.text() == "select mã from t"
    editor.setCursorPosition(0, 0)
    editor.insert_at_cursor("-- ")
    assert editor.getCursorPosition() == (0, 3)


def test_zoom_with_the_wheel(editor):
    steps = []
    editor.zoom_wanted.connect(steps.append)
    for delta in (120, -120):
        QApplication.sendEvent(editor.viewport(), QWheelEvent(
            QPointF(5, 5), QPointF(5, 5), QPoint(), QPoint(0, delta), Qt.MouseButton.NoButton, Qt.KeyboardModifier.ControlModifier,
            Qt.ScrollPhase.NoScrollPhase, False))
    assert steps == [1, -1]


def test_font_size_is_remembered_and_limited(window):
    from ssql import config

    window.new_sql("x")
    window._zoom(100)
    assert window.workspace.settings.font_size == 30 == config.load().font_size
    window._zoom(-100)
    assert window.workspace.settings.font_size == 7


# --- Danh sách gợi ý

def key(editor, code):
    editor.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, code, Qt.KeyboardModifier.NoModifier))


def test_popup_keys(editor):
    items = [(f"ten_{number}", "", "") for number in range(20)]
    editor.set_source("ten")
    editor.setCursorPosition(0, 3)
    editor.popup.show_items(3, items)
    for code, row in ((Qt.Key.Key_Up, 0), (Qt.Key.Key_Down, 1), (Qt.Key.Key_PageDown, 10), (Qt.Key.Key_PageDown, 19), (Qt.Key.Key_Down, 19), (Qt.Key.Key_PageUp, 10)):
        key(editor, code)
        assert editor.popup.currentRow() == row
    key(editor, Qt.Key.Key_Tab)
    assert editor.text() == "ten_10" and not editor.popup.isVisible()
    for code in (Qt.Key.Key_Escape, Qt.Key.Key_Left, Qt.Key.Key_Home):
        editor.popup.show_items(1, items)
        key(editor, code)
        assert not editor.popup.isVisible() and editor.text() == "ten_10"
    editor.popup.show_items(1, [])
    assert not editor.popup.isVisible()


def test_popup_stays_inside_the_editor(editor):
    editor.set_source("\n" * 60 + "x" * 200)
    editor.setCursorPosition(60, 200)
    editor.popup.show_items(1, [("a" * 90, "ghi chú rất dài" * 5, "TABLE")] * 30)
    area = editor.popup.geometry()
    assert area.left() >= 0 and area.right() <= editor.width() and area.bottom() <= editor.height()


def test_keywords():
    assert keyword_matches("sel") == ["SELECT", "SELF"] and keyword_matches("zzz") == []


def test_late_answer_does_not_block_the_name_forever(window, wait, database):
    """Đóng cửa sổ trước khi danh sách cột về: cửa sổ sau vẫn phải có gợi ý."""
    first = window.new_sql("select h. from oe_order_headers_all h")
    first.editor.setCursorPosition(0, 9)
    window.workspace.util.submit(lambda connection: __import__("time").sleep(0.1))
    first.editor.completion_wanted.emit(True)
    window.close_tab(0)
    discard(first)
    wait(lambda: not window.workspace.util.busy)
    second = window.new_sql("select h. from oe_order_headers_all h").editor
    second.setCursorPosition(0, 9)
    second.completion_wanted.emit(True)
    assert second.popup.count() == 6


def test_answer_of_the_previous_database_is_dropped(window, wait):
    completer: Completer = window.completer
    editor = window.new_sql("select h. from oe_order_headers_all h").editor
    editor.setCursorPosition(0, 9)
    window.workspace.util.submit(lambda connection: __import__("time").sleep(0.1))
    editor.completion_wanted.emit(True)
    completer.clear()
    wait(lambda: not window.workspace.util.busy)
    assert completer._cache == {} and not editor.popup.isVisible()


def test_failed_lookup_can_be_tried_again(window, wait, monkeypatch):
    from ssql.db.backend import DbError

    def refuse(*a):
        raise DbError("ORA-01031: x")

    editor = window.new_sql("select h. from oe_order_headers_all h").editor
    editor.setCursorPosition(0, 9)
    with monkeypatch.context() as patch:
        patch.setattr(dictionary, "resolve", refuse)
        editor.completion_wanted.emit(True)
        wait(lambda: not window.workspace.util.busy)
    editor.completion_wanted.emit(True)
    wait(lambda: not window.workspace.util.busy)
    editor.completion_wanted.emit(True)
    assert editor.popup.count() == 6


def test_members_after_a_dot(window, wait):
    def offered(text):
        editor = window.new_sql(text).editor
        editor.setCursorPosition(0, len(text))
        editor.completion_wanted.emit(True)
        wait(lambda: not window.workspace.util.busy)
        editor.completion_wanted.emit(True)
        return [editor.popup.item(i).data(Qt.ItemDataRole.UserRole) for i in range(editor.popup.count())]

    assert offered("begin xx_order_pkg.") == ["get_total"]
    assert offered("begin XX_ORDER_PKG.GE") == ["GET_TOTAL"]
    assert offered("select khong_thay.") == []


def test_auto_complete_can_be_turned_off(window, wait):
    window.workspace.settings.auto_complete = False
    editor = window.new_sql().editor
    editor.setText("sel")
    editor.setCursorPosition(0, 3)
    editor.completion_wanted.emit(False)
    assert not editor.popup.isVisible()
    editor.completion_wanted.emit(True)
    assert editor.popup.isVisible()
