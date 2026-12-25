"""Trang chào, hiện khi chưa mở cửa sổ nào."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from .. import APP_NAME
from .widgets import ActionCard, Scene, label


class WelcomePage(QWidget):
    connect_wanted = pyqtSignal()
    sql_wanted = pyqtSignal()
    open_wanted = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)      # nhận tiêu điểm lúc mở, để không thẻ nào sáng viền sẵn
        scene = Scene(focus=.62, radius=6)
        scene.setMinimumHeight(200)
        title = label(APP_NAME, kind="heading")
        note = label("SQL và PL/SQL cho Oracle", kind="title")
        words = QVBoxLayout(scene)
        words.setContentsMargins(28, 22, 28, 22)
        words.setSpacing(2)
        for widget in (title, note):
            widget.setStyleSheet("color: #ffffff")
            words.addWidget(widget)
        words.addStretch()
        cards = QHBoxLayout()
        cards.setSpacing(8)
        for icon, tone, text, shortcut, signal in (
            ("connect", "PROCEDURE", "Kết nối", "Ctrl+L", self.connect_wanted),
            ("sql", "VIEW", "SQL Window mới", "Ctrl+N", self.sql_wanted),
            ("open", "PACKAGE", "Mở file", "Ctrl+O", self.open_wanted),
        ):
            card = ActionCard(icon, tone, text, shortcut)
            card.clicked.connect(signal)
            cards.addWidget(card, 1)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 8, 8)
        box.setSpacing(8)
        box.addWidget(scene, 1)
        box.addLayout(cards)
