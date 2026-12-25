"""Khung chi tiết của dòng đang chọn: nhiều tab, chỉ đọc số liệu của tab đang xem."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QHBoxLayout, QPlainTextEdit, QTabWidget, QVBoxLayout, QWidget

from ...core import units
from ...db import monitor as source
from .. import theme
from ..editor import SqlEditor
from ..table import Column, DataTable, Row
from ..widgets import label
from .base import button, search_field, sql_of

if TYPE_CHECKING:
    from .window import MonitorWindow


@dataclass
class _Section:
    job: Callable[[Row], Callable | None]
    show: Callable[[Any], None]     # nhận None khi không có gì để hiện
    needs: tuple[str, ...]          # một trong các cột này đổi thì phải đọc lại
    live: bool                      # đọc lại mỗi khi bảng chính được tải lại
    loaded: tuple | None = None
    fresh: bool = False

    def wanted(self, row: Row | None) -> tuple | None:
        return tuple(row.get(name) for name in self.needs) if row else None


class Details(QTabWidget):
    def __init__(self, monitor: "MonitorWindow") -> None:
        super().__init__()
        self.setDocumentMode(True)
        self.row: Row | None = None
        self._monitor = monitor
        self._sections: list[_Section] = []
        self._busy = False
        self._soon = QTimer(self, singleShot=True, interval=150)    # lướt nhanh thì chỉ đọc dòng cuối
        self._soon.timeout.connect(self._load)
        self.currentChanged.connect(lambda _: self._load())

    def add(self, title: str, widget: QWidget, job: Callable[[Row], Callable | None], show: Callable[[Any], None],
            needs: tuple[str, ...], live: bool = False) -> None:
        self._sections.append(_Section(job, show, needs, live))
        self.addTab(widget, title)

    def add_table(self, title: str, columns: list[Column], sql: str, needs: tuple[str, ...], *, key: tuple[str, ...],
                  sort: tuple[str, bool] | None = None, live: bool = False, searchable: bool = False,
                  convert: Callable[[Row], Row] = lambda row: row,
                  read: Callable[[Row], Callable | None] | None = None) -> DataTable:
        """Tab là một bảng; cột đầu của ``needs`` là bind của câu ``sql``, hoặc ``read`` tự đọc."""
        table = DataTable(columns, key, sort=sort, name=title.lower().replace(" ", "_"))
        job = lambda row: lambda connection: source.select(connection, sql, **{needs[0]: row[needs[0]]})
        show = lambda rows: table.show_rows([convert(row) for row in rows or []])
        self.add(title, with_search(table) if searchable else table, read or job, show, needs, live)
        return table

    def add_sql(self, needs: tuple[str, ...] = ("sql_id", "child", "prev_sql_id", "prev_child")) -> None:
        text = SqlText(self._monitor, self)
        plan = QPlainTextEdit(readOnly=True)
        plan.setObjectName("log")
        plan.setFont(theme.monospace(10))
        plan.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)

        def job(read: Callable) -> Callable[[Row], Callable | None]:
            def prepare(row: Row) -> Callable | None:
                sql_id, child = sql_of(row)
                return (lambda connection: read(connection, sql_id, child)) if sql_id else None

            return prepare

        self.add("Câu SQL", text, job(source.sql_details), text.show_sql, needs)
        self.add("Kế hoạch chạy", plan, job(source.cursor_plan), lambda found: plan.setPlainText(found or ""), needs)

    def look_at(self, row: Row | None) -> None:
        """Dòng đang chọn đổi, hoặc số liệu của nó vừa được tải lại."""
        self.row = row
        for section in self._sections:
            section.fresh = section.fresh and not section.live and section.loaded == section.wanted(row)
        self._soon.start()

    def _load(self) -> None:
        section = self._sections[self.currentIndex()]
        if self._busy or section.fresh:
            return
        wanted = section.wanted(self.row)
        job = section.job(self.row) if self.row else None
        if section.loaded != wanted or job is None:
            section.show(None)      # đừng để số liệu của dòng trước nằm lại trong lúc chờ
        if job is None:
            section.loaded, section.fresh = wanted, True
            return

        def finish(show: Callable[[], None]) -> None:
            self._busy = False
            if section.wanted(self.row) == wanted:
                section.loaded, section.fresh = wanted, True
                show()
            self._load()

        self._busy = self._monitor.ask(
            job, lambda data: finish(lambda: section.show(data)), self,
            lambda error: finish(lambda: self._monitor.show_failure(error)),
        )


def with_search(table: DataTable) -> QWidget:
    holder = QWidget()
    box = QVBoxLayout(holder)
    box.setContentsMargins(0, 6, 0, 0)
    row = QHBoxLayout()
    row.setContentsMargins(8, 0, 8, 0)
    row.addWidget(search_field(table))
    row.addStretch()
    box.addLayout(row)
    box.addWidget(table, 1)
    return holder


class SqlText(QWidget):
    """Nội dung và số liệu chạy của một câu SQL còn trong shared pool."""

    def __init__(self, monitor: "MonitorWindow", details: Details) -> None:
        super().__init__()
        self._details = details
        self.facts = label(tone="muted", kind="small")
        self.facts.setWordWrap(True)
        self.editor = SqlEditor(monitor.workspace.settings.font_size)
        self.editor.setReadOnly(True)
        self.open_button = button("Mở trong SQL Window", lambda: monitor.open_sql(details.row))
        row = QHBoxLayout()
        row.setContentsMargins(10, 6, 8, 0)
        row.addWidget(self.facts, 1)
        row.addWidget(self.open_button)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(4)
        box.addLayout(row)
        box.addWidget(self.editor, 1)
        self.show_sql(None)

    def show_sql(self, found: Row | None) -> None:
        self.open_button.setVisible(bool(found))
        if found:
            self.editor.set_source((found["full_text"] or "").replace("\0", ""))
            self.facts.setText(self._describe(found))
            return
        self.editor.set_source("")
        row = self._details.row
        sql_id = sql_of(row)[0] if row else None
        self.facts.setText(
            "Chọn một dòng để xem câu SQL của nó." if not row else
            f"SQL ID {sql_id}. Câu này không còn trong bộ nhớ của Oracle." if sql_id else "Phiên này chưa chạy câu SQL nào.")

    def _describe(self, found: Row) -> str:
        row = self._details.row
        runs = found["executions"] or 0
        each = max(runs, 1)
        idle = "prev_sql_id" in row and not row.get("sql_id")
        return "   ·   ".join([
            *(["Câu gần nhất, phiên đang nghỉ"] if idle else []),
            f"SQL ID {sql_of(row)[0]}", f"chạy {units.number(runs)} lần",
            f"mỗi lần {units.number(found['elapsed'] / each, 3)} giây, CPU {units.number(found['cpu'] / each, 3)} giây, "
            f"đọc {units.short(found['buffer_gets'] / each)} block (từ đĩa {units.short(found['disk_reads'] / each)}), "
            f"{units.short(found['rows_processed'] / each)} dòng",
            f"schema {found['schema_name']}",
        ])
