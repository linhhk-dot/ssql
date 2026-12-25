"""Bộ biểu tượng tự vẽ: nét mảnh đều, góc vuông, hợp với Redwood (SVG 24x24).

Màu được chọn lúc vẽ, nên đổi sáng/tối không phải tạo lại biểu tượng nào.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from PyQt6.QtCore import QByteArray, QRect, QRectF, QSize, Qt
from PyQt6.QtGui import QIcon, QIconEngine, QPainter, QPixmap
from PyQt6.QtSvg import QSvgRenderer

from . import theme

ASSETS = Path(__file__).parent / "assets"
_FILL = 'fill="{color}" stroke="none"'
_CYLINDER = '<ellipse cx="12" cy="5.750" rx="7.250" ry="2.750"/><path d="M4.750 5.750v12.500c0 1.520 3.250 2.750 7.250 2.750s7.250-1.230 7.250-2.750V5.750"/>'
_SHAPES = {
    # Lệnh
    "connect": '<path d="M8.750 3v5M15.250 3v5M5.750 8h12.500v3.500a6.250 6.250 0 0 1-12.500 0zM12 17.750V21"/>',
    "sql": '<path d="M5 3.750h9.500L19 8.250v12H5zM14.250 3.750v4.750H19M8 12.250h8M8 15.750h5"/>',
    "program": '<path d="M7.500 6.750L2.750 12l4.750 5.250M16.500 6.750L21.250 12l-4.750 5.250M13.750 4.750l-3.500 14.500"/>',
    "test": '<path d="M8.500 3.750h7M10 3.750v5.500l-5.250 9.500v1.500h14.500v-1.500L14 9.250v-5.500M7.500 14.750h9"/>',
    "open": '<path d="M3.750 19.250V4.750h6l2 2.500h7.500v3M3.750 19.250l3-9h14.500l-3 9z"/>',
    "save": '<path d="M4.750 4.750h11.500l3 3v11.500H4.750zM8 4.750v4.500h7v-4.500M8 19.250v-6h8v6"/>',
    "run": f'<path d="M7 4.250L19.500 12 7 19.750z" {_FILL}/>',
    "stop": f'<path d="M6 6h12v12H6z" {_FILL}/>',
    "plan": '<path d="M9 3.750h6v4.500H9zM3.750 15.750h5.500v4.500h-5.500zM14.750 15.750h5.500v4.500h-5.500zM12 8.250V12M6.500 15.750V12h11v3.750"/>',
    "commit": '<path d="M4.500 12.750l5 5L19.750 6.500" stroke-width="2"/>',
    "rollback": '<path d="M8.500 4.500L4 9l4.500 4.500M4 9h10a5.250 5.250 0 0 1 0 10.500H8" stroke-width="1.8"/>',
    "refresh": '<path d="M19.250 12a7.250 7.250 0 1 1-2.200-5.200M19.250 3.750v4.500h-4.500"/>',
    "export": '<path d="M12 15.500V3.750M7.250 8.250L12 3.500l4.750 4.750M4.250 14v6.250h15.500V14"/>',
    "more": '<path d="M12 4v15M6.250 13.500L12 19.250l5.750-5.750"/>',
    "all": '<path d="M12 3.500v12M6.250 10L12 15.750 17.750 10M4.750 20.250h14.500"/>',
    "record": '<path d="M3.750 5.500h5M3.750 12h5M3.750 18.500h5M12.250 5.500h8M12.250 12h8M12.250 18.500h8"/>',
    "search": '<circle cx="10.500" cy="10.500" r="6"/><path d="M15 15l5.500 5.500"/>',
    "close": '<path d="M5.500 5.500l13 13M18.500 5.500l-13 13"/>',
    "up": '<path d="M5.500 15l6.500-6.500 6.500 6.500"/>',
    "down": '<path d="M5.500 9l6.500 6.500L18.500 9"/>',
    "left": '<path d="M15 5.500L8.500 12l6.500 6.500"/>',
    "right": '<path d="M9 5.500l6.500 6.500L9 18.500"/>',
    "add": '<path d="M12 4.500v15M4.500 12h15"/>',
    "lock": '<path d="M5.750 10.750h12.500v9.500H5.750zM8.250 10.750V7.500a3.750 3.750 0 0 1 7.500 0v3.250"/>',
    "light": '<circle cx="12" cy="12" r="4"/><path d="M12 2.500V5M12 19v2.500M2.500 12H5M19 12h2.500M5.300 5.300L7 7M17 17l1.700 1.700M18.700 5.300L17 7M7 17l-1.700 1.700"/>',
    "dark": '<path d="M19.750 14.500A8.250 8.250 0 0 1 9.500 4.250a8.250 8.250 0 1 0 10.250 10.250z"/>',
    # Giám sát
    "pulse": '<path d="M2.750 12.500h4l2.500-7 4.500 13 3-8.500 1.500 2.500h3"/>',
    "users": '<circle cx="9" cy="8.250" r="3.500"/><path d="M2.750 19.250c0-3.500 2.800-5.500 6.250-5.500s6.250 2 6.250 5.500M15.500 5.200a3.500 3.500 0 0 1 0 6.100M17.500 14.200c2.300.7 3.750 2.500 3.750 5.050"/>',
    "chip": '<path d="M6.750 6.750h10.500v10.500H6.750zM10 10h4v4h-4zM9 3.500v3.250M15 3.500v3.250M9 17.250v3.250M15 17.250v3.250M3.500 9h3.250M3.500 15h3.250M17.250 9h3.250M17.250 15h3.250"/>',
    "bars": '<path d="M4.250 20.250h15.500M7 17v-6M12 17V4.500M17 17V8.500" stroke-width="1.8"/>',
    "disk": '<path d="M4 13.500l3-8.750h10l3 8.750v5.750H4zM4 13.500h16M12.500 16.400H14M16 16.400h1.500"/>',
    "redo": '<path d="M15.500 4.500L20 9l-4.500 4.500M20 9H10a5.250 5.250 0 0 0 0 10.500h6"/>',
    "hourglass": '<path d="M6.500 3.750h11M6.500 20.250h11M8 3.750v3.500L12 12l4-4.750v-3.500M8 20.250v-3.500L12 12l4 4.750v3.500"/>',
    "sliders": '<path d="M4 7h8M16 7h4M4 12h3M11 12h9M4 17h10M18 17h2"/><circle cx="14" cy="7" r="2"/><circle cx="9" cy="12" r="2"/><circle cx="16" cy="17" r="2"/>',
    "log": '<path d="M5 3.750h14v16.500H5zM8 8h8M8 12h8M8 16h5"/>',
    "ban": '<circle cx="12" cy="12" r="8.500"/><path d="M6 6l12 12"/>',
    "copy": '<path d="M8.750 8.750h11.500v11.500H8.750zM5.250 15.250h-1.500V3.750h11.500v1.500"/>',
    "dot": f'<circle cx="12" cy="12" r="4.500" {_FILL}/>',
    "ring": '<circle cx="12" cy="12" r="3.750"/>',
    # Trạng thái
    "error": '<circle cx="12" cy="12" r="8.500"/><path d="M12 7.250v6M12 15.250v1.750" stroke-width="1.8"/>',
    "warning": '<path d="M12 3.750L21 19.750H3zM12 9.500v5M12 16v1.750" stroke-width="1.7"/>',
    "success": '<circle cx="12" cy="12" r="8.500"/><path d="M8 12.250l2.750 2.750 5.250-6"/>',
    "info": '<circle cx="12" cy="12" r="8.500"/><path d="M12 11v6M12 7.250V9" stroke-width="1.8"/>',
    "question": '<circle cx="12" cy="12" r="8.500"/><path d="M9.500 9.750a2.500 2.500 0 1 1 3.750 2.150c-.8.500-1.250.9-1.250 1.850M12 15.500v1.750"/>',
    # Đối tượng database
    "table": '<path d="M3.750 4.750h16.500v14.500H3.750zM3.750 9.500h16.500M3.750 14.400h16.500M9.500 9.500v9.750"/>',
    "view": '<path d="M2.500 12S6 5.750 12 5.750 21.500 12 21.500 12 18 18.250 12 18.250 2.500 12 2.500 12z"/><circle cx="12" cy="12" r="2.750"/>',
    "mview": f'{_CYLINDER}<path d="M4.750 12c0 1.520 3.250 2.750 7.250 2.750s7.250-1.230 7.250-2.750"/>',
    "package": '<path d="M12 3.250l7.750 4.250v9L12 20.750 4.250 16.500v-9zM4.250 7.500L12 11.750l7.750-4.250M12 11.750v9M8 5.400l7.750 4.300"/>',
    "procedure": '<path d="M12 8.750a3.250 3.250 0 1 0 0 6.500 3.250 3.250 0 0 0 0-6.500zM12 3v3M12 18v3M3 12h3M18 12h3M5.600 5.600l2.150 2.150M16.250 16.250l2.150 2.150M18.400 5.600l-2.150 2.150M7.750 16.250L5.600 18.400"/>',
    "function": '<path d="M17 4.500h-1.500a3 3 0 0 0-3 2.600L10.750 17a3 3 0 0 1-3 2.500H6.500M8 10.750h7.500"/>',
    "trigger": '<path d="M13.250 2.750L5 13.750h6l-1.250 7.500 8.250-11h-6z"/>',
    "type": '<path d="M4.750 7.500V4.750h14.500V7.500M12 4.750v14.500M8.750 19.250h6.500"/>',
    "sequence": '<path d="M5 5.500l2-1.250v6M4.750 10.250h4.500M15 13.750h4.500l-4.500 6h4.750M12.500 7.250h7M17 4.750l2.500 2.500L17 9.750M11.500 16.750h-7"/>',
    "synonym": '<path d="M10 14a3.750 3.750 0 0 0 5.300 0l3.600-3.600a3.750 3.750 0 0 0-5.300-5.300L12.400 6.300M14 10a3.750 3.750 0 0 0-5.300 0l-3.600 3.600a3.750 3.750 0 0 0 5.300 5.300l1.200-1.200"/>',
    "index": '<path d="M4 5.750h9.500M4 12h6.500M4 18.250h4.500M17.250 4.500v14.750M13.750 15.750l3.500 3.500 3.500-3.500"/>',
    "link": '<circle cx="6.250" cy="17.750" r="3"/><circle cx="17.750" cy="6.250" r="3"/><path d="M8.400 15.600l7.200-7.200M6.250 11.250v-1a4 4 0 0 1 4-4h1M17.750 12.750v1a4 4 0 0 1-4 4h-1"/>',
    "queue": '<path d="M3.500 7.250h4v9.500h-4zM10 7.250h4v9.500h-4zM16.500 12h5M18.750 9l3 3-3 3"/>',
    "job": '<circle cx="12" cy="12" r="8.500"/><path d="M12 6.750V12l3.500 2.500"/>',
    "java": '<path d="M9.250 4.250H8a2.250 2.250 0 0 0-2.250 2.250v3.250A2.250 2.250 0 0 1 3.500 12a2.250 2.250 0 0 1 2.250 2.250v3.250A2.250 2.250 0 0 0 8 19.750h1.250M14.750 4.250H16a2.250 2.250 0 0 1 2.250 2.250v3.250A2.250 2.250 0 0 0 20.500 12a2.250 2.250 0 0 0-2.250 2.250v3.250A2.250 2.250 0 0 1 16 19.750h-1.250"/>',
    "column": '<path d="M8.750 4.750h6.500v14.500h-6.500zM8.750 9.500h6.500"/>',
    "folder": '<path d="M3.750 19.250V4.750h6l2 2.500h8.500v12z"/>',
}
OBJECT_ICONS = {
    "TABLE": "table", "VIEW": "view", "MATERIALIZED VIEW": "mview", "PACKAGE": "package",
    "PACKAGE BODY": "package", "PROCEDURE": "procedure", "FUNCTION": "function",
    "TRIGGER": "trigger", "TYPE": "type", "TYPE BODY": "type", "SEQUENCE": "sequence",
    "SYNONYM": "synonym", "INDEX": "index", "DATABASE LINK": "link", "QUEUE": "queue", "JOB": "job",
    "JAVA SOURCE": "java", "JAVA CLASS": "java", "JAVA RESOURCE": "java",
}


@lru_cache(maxsize=512)
def _renderer(name: str, color: str, dot: str) -> QSvgRenderer:
    body = _SHAPES[name].replace("{color}", color)
    if dot:     # chấm báo đối tượng INVALID ở góc
        body += f'<circle cx="18.500" cy="18.500" r="4.500" fill="{dot}" stroke="none"/>'
    return QSvgRenderer(QByteArray((
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}"'
        f' stroke-width="1.5" stroke-linejoin="miter">{body}</svg>'
    ).encode()))


class _Engine(QIconEngine):
    """Vẽ thẳng từ SVG ở đúng cỡ cần dùng, nên nét ở mọi tỉ lệ màn hình."""

    def __init__(self, name: str, tone: str, dot: str) -> None:
        super().__init__()
        self._shape = (name, tone, dot)

    def paint(self, painter: QPainter, rect: QRect, mode: QIcon.Mode, _state) -> None:
        name, tone, dot = self._shape
        if mode == QIcon.Mode.Disabled:
            tone = "disabled"
        size = min(rect.width(), rect.height())
        area = QRectF(rect.x() + (rect.width() - size) / 2, rect.y() + (rect.height() - size) / 2, size, size)
        _renderer(name, theme.color(tone), theme.color(dot) if dot else "").render(painter, area)

    def pixmap(self, size: QSize, mode: QIcon.Mode, state) -> QPixmap:
        pixmap = QPixmap(size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        self.paint(painter, QRect(0, 0, size.width(), size.height()), mode, state)
        painter.end()
        return pixmap

    def clone(self) -> QIconEngine:
        return _Engine(*self._shape)


@lru_cache(maxsize=None)
def icon(name: str, tone: str = "text", dot: str = "") -> QIcon:
    return QIcon(_Engine(name, tone, dot))


def object_icon(object_type: str, valid: bool = True) -> QIcon:
    name = OBJECT_ICONS.get(object_type)
    return icon(name or "column", object_type if name else "muted", "" if valid else "error")


def app_icon() -> QIcon:
    return QIcon(str(ASSETS / "ssql.svg"))
