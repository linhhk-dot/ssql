"""Các hộp thoại nhỏ."""

from __future__ import annotations

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QLabel, QLineEdit,
    QMessageBox, QPlainTextEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from ..config import RANGES, Settings
from ..core.errors import hint_for
from ..db.backend import check_instant_client
from ..db.executor import Bind
from . import icons, theme
from .widgets import Field, fit_height, grid_of, label


def buttons(dialog: QDialog, accept: str, cancel: str = "Hủy") -> QDialogButtonBox:
    box = QDialogButtonBox(dialog)      # nút phải nằm trong hộp thoại rồi thì setDefault mới có tác dụng lâu dài
    ok = box.addButton(accept, QDialogButtonBox.ButtonRole.AcceptRole)
    ok.setDefault(True)     # GNOME xếp Hủy lên trước, không nói gì thì Qt lấy nút đầu tiên
    box.addButton(cancel, QDialogButtonBox.ButtonRole.RejectRole)
    box.accepted.connect(dialog.accept)
    box.rejected.connect(dialog.reject)
    return box


def page(dialog: QDialog, title: str) -> QVBoxLayout:
    """Khung chung của hộp thoại: lề rộng, tiêu đề lớn."""
    dialog.setWindowTitle(title)
    box = QVBoxLayout(dialog)
    box.setContentsMargins(24, 18, 24, 20)
    box.setSpacing(12)
    box.addWidget(label(title, kind="heading"))
    return box


def ask(dialog: QDialog) -> bool:
    """Mở hộp thoại và chờ trả lời. Hộp thoại bị xóa sau khi người gọi đã đọc xong kết quả."""
    accepted = bool(dialog.exec())
    dialog.deleteLater()
    return accepted


def message_box(parent: QWidget, picture: QIcon, title: str, text: str, detail: str = "", size: int = 36) -> QMessageBox:
    box = QMessageBox(QMessageBox.Icon.NoIcon, title, text, parent=parent)
    box.setIconPixmap(picture.pixmap(QSize(size, size), parent.devicePixelRatioF()))
    box.setInformativeText(detail)
    for words in box.findChildren(QLabel):
        words.setTextFormat(Qt.TextFormat.PlainText)        # lỗi của Oracle có thể chứa <...>
    grid = box.layout()         # đổi phần chi tiết là Qt dựng lại, nên chỉnh sau cùng
    grid.setContentsMargins(22, 20, 22, 18)
    grid.setColumnMinimumWidth(grid.columnCount() - 1, 300)     # chữ dài thì Qt tự nới, rồi tự xuống dòng
    return box


def show_error(parent: QWidget, title: str, error: Exception | str) -> None:
    message = str(error)
    hint = hint_for(message)
    box = message_box(parent, icons.icon("error", "error"), title, hint or message, message if hint else "")
    box.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    box.addButton("Đóng", QMessageBox.ButtonRole.AcceptRole)
    box.exec()
    box.deleteLater()


def choose(parent: QWidget, title: str, text: str, choices: list[str], detail: str = "", careful: bool = False) -> int:
    """Hỏi một câu; trả về số thứ tự nút được bấm, -1 nếu hủy.

    ``careful``: việc không làm lại được, nên phím Enter là Hủy.
    """
    box = message_box(parent, icons.icon("question", "info"), title, text, detail)
    made = [box.addButton(label, QMessageBox.ButtonRole.AcceptRole) for label in choices]
    cancel = box.addButton("Hủy", QMessageBox.ButtonRole.RejectRole)
    box.setEscapeButton(cancel)
    box.setDefaultButton(cancel if careful else made[0])
    box.exec()
    box.deleteLater()
    return made.index(box.clickedButton()) if box.clickedButton() in made else -1


class ValuesDialog(QDialog):
    """Hỏi giá trị cho các biến thay thế &ten."""

    def __init__(self, names: list[str], remembered: dict[str, str], parent: QWidget) -> None:
        super().__init__(parent)
        self.setMinimumWidth(420)
        box = page(self, "Biến thay thế")
        self._fields = {}
        for name in names:
            field = QLineEdit(remembered.get(name, ""))
            field.selectAll()
            self._fields[name] = field
            box.addWidget(Field(name.lower(), field))
        box.addWidget(buttons(self, "Chạy"))
        next(iter(self._fields.values())).setFocus()

    def values(self) -> dict[str, str]:
        return {name: field.text() for name, field in self._fields.items()}


class BindsDialog(QDialog):
    """Hỏi giá trị cho các biến bind :ten của một câu SQL."""

    def __init__(self, names: list[str], remembered: dict[str, Bind], parent: QWidget) -> None:
        super().__init__(parent)
        self.setMinimumWidth(500)
        box = page(self, "Biến bind")
        self._fields = {}
        for name in names:
            old = remembered.get(name, Bind(name))
            kind = QComboBox()
            kind.addItems(["VARCHAR2", "NUMBER", "DATE"])
            kind.setCurrentText(old.type)
            value = QLineEdit(old.value, placeholderText="để trống = NULL")
            box.addLayout(grid_of([(Field(name.lower(), value), 2), (Field("Kiểu", kind), 1)]))
            self._fields[name] = (kind, value)
        box.addWidget(buttons(self, "Chạy"))
        next(iter(self._fields.values()))[1].setFocus()

    def binds(self) -> list[Bind]:
        return [Bind(name, kind.currentText(), value.text()) for name, (kind, value) in self._fields.items()]


class TextDialog(QDialog):
    """Xem một giá trị dài (CLOB, lỗi...)."""

    def __init__(self, title: str, text: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(title)
        self.resize(720, 460)
        view = QPlainTextEdit(text, readOnly=True)
        view.setFont(theme.monospace(11))
        close = QPushButton("Đóng", default=True)
        close.clicked.connect(self.accept)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        layout.addWidget(view)
        layout.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)


class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, parent: QWidget) -> None:
        super().__init__(parent)
        self.resize(640, 0)
        self.settings = settings
        self.appearance = QComboBox()
        for key, text in theme.APPEARANCES.items():
            self.appearance.addItem(text, key)
        self.appearance.setCurrentIndex(self.appearance.findData(settings.appearance))
        self.font_size = QSpinBox()
        self.font_size.setRange(*RANGES["font_size"])
        self.font_size.setValue(settings.font_size)
        self.page = QSpinBox(singleStep=50)
        self.page.setRange(*RANGES["page_size"])
        self.page.setValue(settings.page_size)
        self.complete = QCheckBox("Tự hiện gợi ý khi gõ (Ctrl+Space để gọi bất cứ lúc nào)")
        self.complete.setChecked(settings.auto_complete)
        self.separate = QCheckBox("Mỗi SQL Window mở sau này dùng một phiên riêng, commit riêng")
        self.separate.setChecked(settings.separate_sessions)
        self.tns = QLineEdit(settings.tns_file)
        self.client = QLineEdit(settings.instant_client, placeholderText="tự tìm trong thư mục của ứng dụng")
        note = label(
            "Instant Client chỉ cần khi database cũ hơn 12.1, mật khẩu kiểu 10G, hoặc máy chủ bắt buộc mã hóa. "
            "Đổi mục này phải mở lại ứng dụng.", "muted", "small",
        )
        note.setWordWrap(True)
        box = page(self, "Cài đặt")
        box.addWidget(label("Giao diện", kind="title"))
        box.addLayout(grid_of([(Field("Màu nền", self.appearance), 1), (Field("Cỡ chữ soạn thảo", self.font_size), 1)]))
        box.addWidget(label("Kết nối", kind="title"))
        box.addLayout(grid_of(
            [(Field("tnsnames.ora", self.tns), 1), (self._pick_button(self._pick_tns), 0)],
            [(Field("Oracle Instant Client", self.client), 1), (self._pick_button(self._pick_client), 0)],
        ))
        box.addWidget(note)
        box.addWidget(label("SQL Window", kind="title"))
        box.addLayout(grid_of([(Field("Số dòng mỗi lần tải", self.page), 1), (QWidget(), 1)]))
        box.addWidget(self.complete)
        box.addWidget(self.separate)
        box.addSpacing(4)
        box.addWidget(buttons(self, "Lưu"))
        fit_height(self)

    @staticmethod
    def _pick_button(pick) -> QPushButton:
        button = QPushButton("Chọn…", autoDefault=False)
        button.clicked.connect(pick)
        return button

    def _pick_tns(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Chọn tnsnames.ora", self.tns.text(), "tnsnames (*.ora);;Mọi file (*)")
        if path:
            self.tns.setText(path)

    def _pick_client(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Chọn thư mục Instant Client", self.client.text())
        if path:
            self.client.setText(path)

    def accept(self) -> None:
        client = self.client.text().strip()
        if client and (problem := check_instant_client(client)):
            show_error(self, "Instant Client", problem)
            return
        settings = self.settings
        settings.appearance = self.appearance.currentData()
        settings.tns_file = self.tns.text().strip()
        settings.instant_client = client
        settings.page_size = self.page.value()
        settings.font_size = self.font_size.value()
        settings.auto_complete = self.complete.isChecked()
        settings.separate_sessions = self.separate.isChecked()
        super().accept()
