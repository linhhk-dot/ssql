"""Các hộp thoại nhỏ và phần cài đặt."""

import pytest

from conftest import discard
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QFileDialog, QLabel, QMessageBox, QWidget
from ssql import config
from ssql.config import Settings
from ssql.core import errors
from ssql.db.executor import Bind
from ssql.ui import dialogs, theme
from ssql.ui import main as main_module
from ssql.ui.dialogs import BindsDialog, SettingsDialog, ValuesDialog, choose, show_error


@pytest.fixture
def parent(app):
    made = QWidget()
    yield made
    discard(made)


@pytest.fixture
def boxes(monkeypatch):
    """Hộp thông báo: ghi lại nội dung rồi bấm nút có tên cho sẵn (None: bấm Esc)."""
    class Boxes(list):
        press = None

    seen = Boxes()

    def run(box):
        seen.append((box.windowTitle(), box.text(), box.informativeText(), box.defaultButton().text() if box.defaultButton() else ""))
        for button in box.buttons():
            if button.text() == seen.press:
                button.click()
        return 0

    monkeypatch.setattr(QMessageBox, "exec", run)
    return seen


def test_choose(parent, boxes):
    for press, answer in (("Commit", 0), ("Rollback", 1), ("Hủy", -1), (None, -1)):
        boxes.press = press
        assert choose(parent, "Thoát", "Còn thay đổi", ["Commit", "Rollback"], "chi tiết") == answer
    assert boxes[0] == ("Thoát", "Còn thay đổi", "chi tiết", "Commit")
    choose(parent, "Ngắt phiên", "Chắc chưa?", ["Ngắt"], careful=True)
    assert boxes[-1][3] == "Hủy"       # phím Enter không được làm việc nguy hiểm


def test_errors_show_the_hint_first(parent, boxes):
    show_error(parent, "Lỗi", "ORA-01017: invalid username/password")
    show_error(parent, "Lỗi", ValueError("cái gì đó"))
    assert boxes[0][1:3] == ("Sai user hoặc mật khẩu.", "ORA-01017: invalid username/password")
    assert boxes[1][1:3] == ("cái gì đó", "")


def test_boxes_show_every_word(parent, monkeypatch):
    cut = []

    def run(box):
        box.show()
        QApplication.processEvents()
        words = [part for part in box.findChildren(QLabel) if part.isVisible() and part.text()]
        assert len(words) == 1 + bool(box.informativeText())
        for part in words:
            wide = part.fontMetrics().size(0, part.text()).width() > part.width()
            if part.heightForWidth(part.width()) > part.height() if part.wordWrap() else wide:
                cut.append(part.text())
        assert "<b>" in box.text() or "<b>" in box.informativeText()
        assert all(part.textFormat() == Qt.TextFormat.PlainText for part in words)
        box.hide()
        return 0

    monkeypatch.setattr(QMessageBox, "exec", run)
    codes = list(errors._HINTS)
    assert len(codes) > 25
    for code in codes:
        show_error(parent, "Lỗi", f"{code}: nội dung lỗi của Oracle có <b>thẻ</b> và đủ dài để phải xuống dòng ít nhất là một lần")
    show_error(parent, "Lỗi", "một lỗi <b>lạ</b>, không có gợi ý, mà nội dung thì dài hơn hẳn chiều rộng của hộp thông báo này")
    choose(parent, "Đóng", "“bao_cao_ton_kho_thang_12_theo_kho_va_to_chuc_san_xuat.sql” có thay đổi chưa lưu.", ["Lưu", "Bỏ"], "<b>")
    assert cut == []


def test_enter_agrees_whatever_the_button_order(parent, button_order):
    for dialog in (ValuesDialog(["X"], {}, parent), BindsDialog(["X"], {}, parent), SettingsDialog(Settings(), parent)):
        dialog.show()
        QApplication.processEvents()
        QTest.keyClick(dialog, Qt.Key.Key_Return)
        assert dialog.result() == 1 and not dialog.isVisible(), type(dialog).__name__


def test_values_and_binds(parent):
    values = ValuesDialog(["X", "NGAY"], {"NGAY": "25/12/2026"}, parent)
    assert values.values() == {"X": "", "NGAY": "25/12/2026"}
    binds = BindsDialog(["A", "B"], {"B": Bind("B", "NUMBER", "5")}, parent)
    assert binds.binds() == [Bind("A", "VARCHAR2", ""), Bind("B", "NUMBER", "5")]


def test_settings_are_saved_and_applied(window, monkeypatch, app):
    def fill(dialog):
        dialog.appearance.setCurrentIndex(dialog.appearance.findData("dark"))
        dialog.font_size.setValue(16)
        dialog.page.setValue(500)
        dialog.complete.setChecked(False)
        dialog.separate.setChecked(True)
        dialog.tns.setText(" /tmp/tnsnames.ora ")
        dialog.accept()
        return dialog.result()

    editor = window.new_sql("x").editor
    monkeypatch.setattr(SettingsDialog, "exec", fill)
    window.open_settings()
    saved = config.load()
    assert (saved.appearance, saved.font_size, saved.page_size, saved.auto_complete, saved.separate_sessions, saved.tns_file) == (
        "dark", 16, 500, False, True, "/tmp/tnsnames.ora")
    assert editor._font_size == 16 and theme.current().name == "dark"
    theme.apply(app, "light")


def test_cancelled_settings_change_nothing(window, monkeypatch):
    monkeypatch.setattr(SettingsDialog, "exec", lambda dialog: dialog.font_size.setValue(20) or 0)
    window.open_settings()
    assert window.workspace.settings.font_size == 11 and not (config.config_dir() / "config.json").exists()


def test_settings_limits(parent):
    dialog = SettingsDialog(Settings(), parent)
    dialog.page.setValue(1)
    dialog.font_size.setValue(500)
    dialog.accept()
    assert (dialog.settings.page_size, dialog.settings.font_size) == (20, 30)


def test_wrong_instant_client_is_refused(parent, tmp_path, boxes, monkeypatch):
    dialog = SettingsDialog(Settings(), parent)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: str(tmp_path))
    dialog._pick_client()
    dialog.page.setValue(700)
    dialog.accept()
    assert boxes[0][0] == "Instant Client" and not dialog.result()
    assert dialog.settings == Settings()        # chưa nhận thì chưa ghi gì
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: ("/x/tnsnames.ora", ""))
    dialog._pick_tns()
    assert dialog.tns.text() == "/x/tnsnames.ora"


def test_new_instant_client_needs_a_restart(window, monkeypatch):
    asked, restarted = [], []
    monkeypatch.setattr(dialogs, "check_instant_client", lambda folder: "")
    monkeypatch.setattr(SettingsDialog, "exec", lambda dialog: dialog.client.setText("/opt/ic") or dialog.accept() or 1)
    monkeypatch.setattr(main_module, "choose", lambda *a, **k: asked.append(a[2]) or 0)
    monkeypatch.setattr(window, "restart", lambda: restarted.append(True))
    window.open_settings()
    assert "mở lại ứng dụng" in asked[0] and restarted


def test_settings_that_cannot_be_written(window, monkeypatch):
    shown = []
    monkeypatch.setattr(main_module, "show_error", lambda *a: shown.append(str(a[2])))
    monkeypatch.setattr(config, "try_save", lambda settings: "Không lưu được cấu hình: đĩa đầy")
    monkeypatch.setattr(SettingsDialog, "exec", lambda dialog: dialog.accept() or 1)
    window.open_settings()
    assert shown or "đĩa đầy" in window.statusBar().currentMessage()


def test_about(window, boxes):
    window.about()
    assert "sSQL" in boxes[0][0] and "Không phải sản phẩm của Oracle" in boxes[0][2]
