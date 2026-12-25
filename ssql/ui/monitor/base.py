"""Nền chung của các trang giám sát."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable

from PyQt6.QtCore import QSize
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from ...db import monitor as source
from ...db.backend import Connection
from ..table import Column, DataTable, Row
from ..widgets import Card, label

if TYPE_CHECKING:
    from .window import MonitorWindow


class Page(QWidget):
    name = ""
    title = ""
    icon = ""
    every = 0       # số giây giữa hai lần tự tải, 0 là chỉ tải khi bấm nút

    def __init__(self, monitor: "MonitorWindow") -> None:
        super().__init__()
        self.monitor = monitor
        self.loading = False
        self.again = False          # đổi lựa chọn lúc đang đọc: đọc xong thì đọc lại
        self.paused = False         # vừa lỗi hoặc vừa bị dừng: thôi tự tải tới khi người dùng bấm
        self.loaded_at: float | None = None
        self.stamp = ""
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(0, 0, 0, 0)
        self.box.setSpacing(8)

    def job(self) -> Callable[[Connection], Any]:
        """Hàm đọc số liệu, chạy trên luồng nền."""
        raise NotImplementedError

    def fill(self, data: Any) -> None:
        raise NotImplementedError

    def next_wait(self) -> float | None:
        """Chờ bao lâu rồi tải lần kế, nếu phải sớm hơn nhịp người dùng chọn."""
        return None

    def look_for(self, what: Any) -> None:
        """Chọn dòng mà trang khác nhắc tới."""

    def show_state(self) -> None:
        """Bật hay tắt các nút lệnh; gọi lại mỗi khi một lệnh quản trị bắt đầu hoặc xong."""

    def choice_changed(self) -> None:
        if self.loading:
            self.again = True
        else:
            self.monitor.refresh()

    def bar(self, *widgets: QWidget, right: tuple[QWidget, ...] = ()) -> None:
        """Hàng điều khiển ở đầu trang. Nhãn được phép xuống dòng thì chiếm hết chỗ trống."""
        row = QHBoxLayout()
        row.setSpacing(8)
        wraps = [isinstance(widget, QLabel) and widget.wordWrap() for widget in widgets]
        for widget, share in zip(widgets, wraps, strict=True):
            row.addWidget(widget, int(share))
        if not any(wraps):
            row.addStretch()
        for widget in right:
            row.addWidget(widget)
        self.box.addLayout(row)


class ListPage(Page):
    """Trang có một bảng chính và ô lọc."""

    columns: list[Column] = []
    key: tuple[str, ...] = ()
    sort: tuple[str, bool] | None = None
    empty = "Không có dòng nào."

    def __init__(self, monitor: "MonitorWindow") -> None:
        super().__init__(monitor)
        self.table = DataTable(self.columns, self.key, sort=self.sort, mark=self.mark, name=self.name)
        self.count = label(tone="muted", kind="small")
        self.table.counted.connect(self._count)
        self.search = search_field(self.table)
        self.bar(self.search, *self.options(), self.count, right=tuple(self.commands()))
        self.box.addWidget(self.body(), 1)

    def options(self) -> list[QWidget]:
        """Các ô chọn đứng cạnh ô lọc."""
        return []

    def commands(self) -> list[QWidget]:
        """Các nút ở mép phải."""
        return []

    def body(self) -> QWidget:
        return Card(self.table)

    def mark(self, row: Row) -> tuple | None:
        """(biểu tượng, màu, chữ mờ) của một dòng."""
        return None

    def fill(self, rows: list[Row]) -> None:
        self.table.show_rows(rows)

    def _count(self) -> None:
        total, visible = len(self.table.model_.rows), self.table.proxy.rowCount()
        if not self.loaded_at:
            self.count.clear()
        else:
            self.count.setText(self.empty if not total else f"{total} dòng" if visible == total else f"{visible} / {total} dòng")


def reading(sql: str, **binds: Any) -> Callable[[Connection], list[Row]]:
    return lambda connection: source.select(connection, sql, **binds)


class _Search(QLineEdit):
    """Ô lọc rộng 240 px, cửa sổ hẹp thì co lại chứ không đẩy cửa sổ rộng ra."""

    def __init__(self) -> None:
        super().__init__(placeholderText="Lọc, gõ được nhiều từ", clearButtonEnabled=True)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(130)

    def sizeHint(self) -> QSize:
        return QSize(240, super().sizeHint().height())


def search_field(*tables: DataTable) -> QLineEdit:
    field = _Search()
    field.setMaximumWidth(240)
    for table in tables:
        field.textChanged.connect(table.filter)
    return field


def button(text: str, action: Callable[[], None], tip: str = "") -> QPushButton:
    made = QPushButton(text, autoDefault=False, toolTip=tip)
    made.clicked.connect(lambda: action())
    return made


def sql_of(row: Row) -> tuple[str | None, int | None]:
    """Câu đang chạy, hoặc câu gần nhất nếu phiên đang nghỉ."""
    if row.get("sql_id"):
        return row["sql_id"], row.get("child")
    return row.get("prev_sql_id"), row.get("prev_child")


def session_actions(monitor: "MonitorWindow", menu: QMenu, row: Row) -> None:
    """Các việc làm được với một dòng của bảng."""
    if row.get("sid") is not None:
        if monitor.page.name != "sessions":
            menu.addAction("Xem phiên này", lambda: monitor.show_page("sessions", row["sid"]))
        if row.get("blocker") is not None and row.get("blocker_instance") is None:
            menu.addAction("Xem phiên đang chặn nó", lambda: monitor.show_page("sessions", row["blocker"]))
    if sql_of(row)[0]:
        menu.addAction("Mở câu SQL trong SQL Window", lambda: monitor.open_sql(row))
    if "type" in row:
        menu.addAction("Ngắt phiên này…", lambda: monitor.kill(row)).setEnabled(monitor.may_kill(row))
