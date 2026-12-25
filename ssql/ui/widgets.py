"""Các thành phần giao diện dùng chung theo phong cách Redwood."""

from __future__ import annotations

from functools import lru_cache

from PyQt6.QtCore import QEvent, QObject, QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QIcon, QMouseEvent, QPainter, QPainterPath
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import (
    QComboBox, QFrame, QHBoxLayout, QLabel, QLayout, QSizePolicy, QVBoxLayout, QWidget,
)

from . import icons, theme


@lru_cache(maxsize=None)
def _artwork(name: str) -> QSvgRenderer:
    return QSvgRenderer(str(icons.ASSETS / f"{name}.svg"))


def label(text: str = "", tone: str = "", kind: str = "") -> QLabel:
    """Nhãn có màu theo vai trò và cỡ chữ: small, title, heading."""
    widget = QLabel(text)
    if kind:
        widget.setProperty("kind", kind)
    if tone:
        widget.setProperty("tone", tone)
    return widget


class Card(QFrame):
    """Khung trắng bo góc. Lề 3 px để nội dung vuông không đè lên góc bo."""

    def __init__(self, *widgets: QWidget, margin: int = 3, spacing: int = 0) -> None:
        super().__init__()
        self.setProperty("card", True)
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(margin, margin, margin, margin)
        self.box.setSpacing(spacing)
        for widget in widgets:
            self.box.addWidget(widget)


class Field(QFrame):
    """Ô nhập có nhãn nằm trong khung, ngay trên giá trị."""

    def __init__(self, text: str, *inputs: QWidget) -> None:
        super().__init__()
        self.setProperty("field", True)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self._inputs = inputs
        self.label = QLabel(text)
        self.label.setBuddy(inputs[0])
        self.label.setIndent(2)     # thẳng hàng với chữ trong ô nhập
        self._box = QVBoxLayout(self)
        self._box.setSpacing(1)
        self._box.addWidget(self.label)
        row = QHBoxLayout()
        row.setSpacing(6)
        for widget in inputs:
            widget.setProperty("bare", True)
            widget.setAccessibleName(text)
            widget.installEventFilter(self)
            if not isinstance(widget, QLabel):
                widget.setFixedHeight(self.fontMetrics().height() + 4)      # mọi loại ô cao bằng nhau
            row.addWidget(widget, 0 if widget.sizePolicy().horizontalPolicy() == QSizePolicy.Policy.Fixed else 1)
        self._box.addLayout(row)
        self._set_active(False)

    def _set_active(self, on: bool) -> None:
        self.setProperty("active", on)
        # Viền dày thêm 1 px thì lề bớt 1 px, để chữ không nhảy khi vào ô.
        self._box.setContentsMargins(*((9, 4, 7, 5) if on else (10, 5, 8, 6)))
        self.style().unpolish(self)
        self.style().polish(self)

    def eventFilter(self, _watched: QObject | None, event: QEvent | None) -> bool:
        if event.type() == QEvent.Type.FocusIn:
            self._set_active(True)
        elif event.type() == QEvent.Type.FocusOut:
            self._set_active(False)
        return False

    def mousePressEvent(self, event: QMouseEvent | None) -> None:
        """Bấm vào nhãn hay lề cũng như bấm vào ô."""
        target = self._inputs[0]
        target.setFocus()
        if isinstance(target, QComboBox) and not target.isEditable():
            target.showPopup()


class Badge(QLabel):
    """Huy hiệu tròn hai đầu: môi trường, trạng thái."""

    def show_kind(self, kind: str, text: str = "") -> None:
        back, front = theme.BADGES[kind]
        self.setText(text or kind)
        self.setStyleSheet(f"background: {back}; color: {front}; border-radius: 9px; padding: 1px 9px 2px 9px; font-weight: 700;")
        self.setProperty("kind", "small")
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(19)


class Glyph(QWidget):
    """Một biểu tượng đứng riêng."""

    def __init__(self, name: str = "info", tone: str = "text", size: int = 20) -> None:
        super().__init__()
        self._icon = icons.icon(name, tone)
        self.setFixedSize(size, size)

    @classmethod
    def of(cls, icon: QIcon, size: int) -> "Glyph":
        glyph = cls(size=size)
        glyph._icon = icon
        return glyph

    def show_icon(self, name: str, tone: str) -> None:
        self._icon = icons.icon(name, tone)
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._icon.paint(painter, self.rect())


class Banner(QFrame):
    """Thông báo trong trang: biểu tượng, tiêu đề, chi tiết và các nút gợi ý."""

    _ICONS = {"error": "error", "warning": "warning", "success": "success", "info": "info"}

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("banner")
        self._tone = "info"
        self._glyph = Glyph()
        self.title = label()
        self.detail = label(tone="muted", kind="small")
        for widget in (self.title, self.detail):
            widget.setWordWrap(True)
            widget.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.actions = QHBoxLayout()
        self.actions.setContentsMargins(0, 4, 0, 0)
        self.actions.addStretch()
        words = QVBoxLayout()
        words.setSpacing(3)
        words.addWidget(self.title)
        words.addWidget(self.detail)
        words.addLayout(self.actions)
        box = QHBoxLayout(self)
        box.setContentsMargins(12, 10, 12, 10)
        box.setSpacing(10)
        box.addWidget(self._glyph, 0, Qt.AlignmentFlag.AlignTop)
        box.addLayout(words, 1)
        theme.notifier.changed.connect(self._paint)
        self.hide()

    def add_action(self, button: QWidget) -> None:
        self.actions.insertWidget(self.actions.count() - 1, button)
        button.hide()

    def say(self, title: str, detail: str = "", tone: str = "info") -> None:
        self._tone = tone
        self.title.setText(title)
        self.detail.setText(detail)
        self.detail.setVisible(bool(detail))
        self._glyph.show_icon(self._ICONS[tone], tone)
        self._paint()
        self.show()

    def text(self) -> str:
        return "" if self.isHidden() else f"{self.title.text()}\n{self.detail.text()}".strip()

    def _paint(self) -> None:
        soft = theme.color(f"{self._tone}_soft")
        self.setStyleSheet(
            f"#banner {{ background: {soft}; border: 0; border-left: 4px solid {theme.color(self._tone)}; border-radius: 4px; }}"
            "#banner QLabel { background: transparent; }"
        )


class Strip(QWidget):
    """Dải hoa văn mảnh dưới thanh đầu."""

    HEIGHT = 6

    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(self.HEIGHT)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        art = _artwork("strip")
        width = art.viewBoxF().width() * self.HEIGHT / art.viewBoxF().height()
        x = 0.0
        while x < self.width():
            art.render(painter, QRectF(x, 0, width, self.HEIGHT))
            x += width


class Scene(QWidget):
    """Tranh bến nước phủ kín khung; ``focus`` là phần tranh luôn được giữ lại (0 trái, 1 phải)."""

    def __init__(self, focus: float = .5, radius: int = 0) -> None:
        super().__init__()
        self._focus = focus
        self._radius = radius

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = QRectF(self.rect())
        if self._radius:
            path = QPainterPath()
            path.addRoundedRect(area, self._radius, self._radius)
            painter.setClipPath(path)
        art = _artwork("ben")
        box = art.viewBoxF()
        scale = max(area.width() / box.width(), area.height() / box.height())
        width, height = box.width() * scale, box.height() * scale
        x = min(0.0, max(area.width() - width, area.width() / 2 - width * self._focus))
        art.render(painter, QRectF(x, area.height() - height, width, height))


class ActionCard(QFrame):
    """Thẻ bấm được trên trang chào."""

    clicked = pyqtSignal()

    def __init__(self, icon: str, tone: str, title: str, note: str) -> None:
        super().__init__()
        self.setProperty("card", True)
        self.setProperty("button", True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(title)
        words = QVBoxLayout()
        words.setSpacing(2)
        words.addWidget(label(title, kind="title"))
        words.addWidget(label(note, "muted"))
        box = QHBoxLayout(self)
        box.setContentsMargins(16, 14, 16, 14)
        box.setSpacing(14)
        box.addWidget(Glyph(icon, tone, 30))
        box.addLayout(words, 1)

    def mouseReleaseEvent(self, event: QMouseEvent | None) -> None:
        if self.rect().contains(event.position().toPoint()):
            self.clicked.emit()

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.clicked.emit()
        else:
            super().keyPressEvent(event)


def paint_avatar(painter: QPainter, area: QRectF, name: str, font: QFont) -> None:
    """Ô vuông màu với hai chữ đầu của tên; cùng tên thì luôn cùng màu."""
    words = [word for word in name.replace("_", " ").replace("-", " ").split() if word[0].isalnum()]
    letters = (words[0][0] + words[-1][0] if len(words) > 1 else name.strip()[:2]).upper()
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(theme.AVATARS[sum(map(ord, name)) % len(theme.AVATARS)]))
    painter.drawRoundedRect(area, 4, 4)
    font = QFont(font)
    font.setBold(True)
    painter.setFont(font)
    painter.setPen(QColor("#ffffff"))
    painter.drawText(area, Qt.AlignmentFlag.AlignCenter, letters)


def paint_badge(painter: QPainter, right: float, middle: float, kind: str, font: QFont) -> float:
    """Vẽ huy hiệu sát mép phải; trả về mép trái của nó."""
    back, front = theme.BADGES[kind]
    font = QFont(font)
    font.setBold(True)
    painter.setFont(font)
    size = QSize(painter.fontMetrics().horizontalAdvance(kind) + 16, 18)
    area = QRectF(right - size.width(), middle - size.height() / 2, size.width(), size.height())
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(back))
    painter.drawRoundedRect(area, 9, 9)
    painter.setPen(QColor(front))
    painter.drawText(area, Qt.AlignmentFlag.AlignCenter, kind)
    return area.left()


def fit_height(dialog: QWidget) -> None:
    """Nới hộp thoại cho chữ dài, thay vì ép các ô nhập nhỏ lại."""
    dialog.layout().activate()
    needed = dialog.layout().totalHeightForWidth(dialog.width())
    if needed > dialog.height():
        dialog.resize(dialog.width(), needed)


def grid_of(*rows: list[tuple[QWidget, int]], spacing: int = 10) -> QLayout:
    """Các hàng ô nhập; số đi kèm là phần chia chiều ngang."""
    column = QVBoxLayout()
    column.setSpacing(spacing)
    for row in rows:
        line = QHBoxLayout()
        line.setSpacing(spacing)
        for widget, stretch in row:
            line.addWidget(widget, stretch)
        column.addLayout(line)
    return column
