"""Các trang về phiên: Phiên, Tiến trình, Khóa."""

from __future__ import annotations

from collections import defaultdict

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtWidgets import QCheckBox, QComboBox, QTreeWidget, QTreeWidgetItem, QWidget

from ...core import units
from ...db import monitor as source
from .. import icons
from ..table import Column, DataTable, Row
from ..widgets import label
from ..windows import stack
from .base import ListPage, Page, button, reading, search_field, session_actions
from .details import Details

_WHO = [
    Column("username", "User"), Column("status", "Trạng thái"), Column("osuser", "User máy trạm"),
    Column("machine", "Máy trạm"), Column("program", "Chương trình"), Column("module", "Module"),
]
_IDS = [Column("sid", "SID"), Column("serial", "Serial#")]
_SESSION_KEY = ("sid", "serial")


def session_mark(row: Row) -> tuple | None:
    if row.get("blocker") is not None:
        return "warning", "warning", False
    return {
        "ACTIVE": ("dot", "success", False), "KILLED": ("ban", "error", True), "SNIPED": ("ban", "muted", True),
    }.get(row.get("status"), ("ring", "muted", True))


class SessionsPage(ListPage):
    name, title, icon, every = "sessions", "Phiên", "users", 10
    columns = [
        *_IDS, *_WHO, Column("action", "Action"), Column("client_id", "Client identifier"),
        Column("event", "Đang chờ", tip="Sự kiện chờ hiện tại hoặc gần nhất"), Column("wait_class", "Loại chờ"),
        Column("wait_seconds", "Chờ được", "seconds"), Column("blocker", "Bị phiên này chặn"),
        Column("call_seconds", "Ở trạng thái này", "seconds", "Đang chạy hoặc đang nghỉ được bao lâu"),
        Column("sql_id", "SQL ID"), Column("logical_reads", "Đọc logic", "integer", "Số block đọc từ lúc đăng nhập"),
        Column("disk_reads", "Đọc đĩa", "integer", "Số block đọc từ lúc đăng nhập"), Column("pga", "PGA", "size"),
        Column("logon_time", "Đăng nhập lúc", "date"), Column("spid", "SPID", tip="Số tiến trình trên máy chủ"),
        Column("server", "Kiểu"), Column("service_name", "Service"),
    ]
    key = _SESSION_KEY
    sort = ("status", False)
    mark = staticmethod(session_mark)

    def __init__(self, monitor) -> None:
        self._wanted: int | None = None
        super().__init__(monitor)
        self.table.more_actions = lambda menu, row: session_actions(monitor, menu, row)
        self.table.chosen.connect(self._chosen)
        self.table.refilter(self._accept)
        self._chosen(None)

    def options(self) -> list[QWidget]:
        self.view = QComboBox()
        for key, text in (("all", "Mọi phiên"), ("active", "Đang chạy"), ("blocked", "Đang chờ khóa")):
            self.view.addItem(text, key)
        self.background = QCheckBox("Cả tiến trình nền")
        self.view.currentIndexChanged.connect(lambda _: self.table.refilter())
        self.background.toggled.connect(lambda _: self.table.refilter())
        return [self.view, self.background]

    def commands(self) -> list[QWidget]:
        self.kill_button = button("Ngắt phiên…", lambda: self.monitor.kill(self.details.row))
        return [self.kill_button]

    def body(self) -> QWidget:
        self.details = Details(self.monitor)
        self.details.add_sql()
        self.details.add_table(
            "Thời gian chờ", [Column("event", "Sự kiện"), Column("wait_class", "Loại"), Column("waits", "Số lần", "integer"),
                              Column("seconds", "Tổng (giây)", "decimal"), Column("average_ms", "Trung bình", "ms"),
                              Column("max_ms", "Lâu nhất", "ms")],
            source.SESSION_WAITS, _SESSION_KEY, key=("event",), sort=("seconds", True), live=True)
        self.details.add_table(
            "Khóa", [Column("lock_type", "Loại"), Column("held_name", "Đang giữ"), Column("wanted_name", "Đang xin"),
                     Column("object_name", "Đối tượng"), Column("seconds", "Được", "seconds"), Column("blocking", "Chặn phiên khác")],
            source.SESSION_LOCKS, _SESSION_KEY, key=("lock_type", "object_name"), sort=("seconds", True), live=True,
            convert=name_modes)
        self.details.add_table(
            "Cursor đang mở", [Column("sql_id", "SQL ID"), Column("sql_text", "Câu SQL"), Column("cursor_type", "Loại"),
                               Column("active_at", "Chạy lần cuối", "date")],
            source.SESSION_CURSORS, _SESSION_KEY, key=("sql_id", "cursor_type"), sort=("active_at", True), live=True, searchable=True)
        self.details.add_table(
            "Thống kê", [Column("name", "Chỉ số"), Column("value", "Giá trị", "integer")],
            source.SESSION_STATS, _SESSION_KEY, key=("name",), live=True, searchable=True)
        return stack((self.table, 380), (self.details, 240))

    def job(self):
        return reading(source.SESSIONS)

    def fill(self, rows: list[Row]) -> None:
        for row in rows:
            if row["blocker_instance"] is not None:
                row["blocker"] = f"{row['blocker']} ở instance {row['blocker_instance']}"
        super().fill(rows)
        self._select_wanted()

    def look_for(self, sid: int) -> None:
        self._wanted = sid
        self.view.setCurrentIndex(0)
        self.background.setChecked(False)
        self.search.clear()
        if not self._select_wanted():
            self.choice_changed()

    def _select_wanted(self) -> bool:
        if self._wanted is None:
            return True
        found = self.table.select(lambda row: row["sid"] == self._wanted)
        if found:
            self._wanted = None
        return found

    def _accept(self, row: Row) -> bool:
        if row["type"] != "USER" and not self.background.isChecked():
            return False
        kind = self.view.currentData()
        return kind == "all" or (row["status"] == "ACTIVE" if kind == "active" else row["blocker"] is not None)

    def _chosen(self, row: Row | None) -> None:
        self.details.look_at(row)
        self.show_state()

    def show_state(self) -> None:
        self.kill_button.setEnabled(self.monitor.may_kill(self.details.row))


def name_modes(row: Row) -> Row:
    return row | {
        "held_name": source.LOCK_MODES.get(row["held"], row["held"]),
        "wanted_name": source.LOCK_MODES.get(row.get("wanted"), row.get("wanted")),
        "blocking": "Có" if row.get("blocking") else "",
    }


class ProcessesPage(ListPage):
    name, title, icon, every = "processes", "Tiến trình", "chip", 30
    columns = [
        Column("spid", "SPID", tip="Số tiến trình trên máy chủ"), Column("pname", "Tên"), Column("program", "Tiến trình"),
        *_IDS, *(column for column in _WHO if column.key != "program"), Column("event", "Đang chờ"),
        Column("pga_used", "PGA đang dùng", "size"), Column("pga", "PGA đã cấp", "size"),
        Column("pga_peak", "PGA cao nhất", "size"), Column("logon_time", "Bắt đầu lúc", "date"), Column("tracefile", "File trace", "path"),
    ]
    key = ("spid", "sid", "serial")
    sort = ("pga", True)

    def __init__(self, monitor) -> None:
        super().__init__(monitor)
        self.table.more_actions = lambda menu, row: session_actions(monitor, menu, row)
        self.table.opened.connect(lambda row: row["sid"] is not None and row["type"] == "USER" and monitor.show_page("sessions", row["sid"]))
        self.table.chosen.connect(lambda _: self.show_state())
        self.show_state()

    def show_state(self) -> None:
        self.kill_button.setEnabled(self.monitor.may_kill(self.table.current()))

    def options(self) -> list[QWidget]:
        self.view = QComboBox()
        for key, text in (("all", "Mọi tiến trình"), ("user", "Của người dùng"), ("background", "Tiến trình nền")):
            self.view.addItem(text, key)
        self.view.currentIndexChanged.connect(lambda _: self.table.refilter(self._accept))
        return [self.view]

    def commands(self) -> list[QWidget]:
        self.total = label(tone="muted")
        self.kill_button = button("Ngắt phiên…", lambda: self.monitor.kill(self.table.current()))
        return [self.total, self.kill_button]

    def mark(self, row: Row) -> tuple | None:
        if row["background"]:
            return "chip", "muted", False
        return session_mark(row) if row["sid"] is not None else ("ring", "muted", True)

    def _accept(self, row: Row) -> bool:
        kind = self.view.currentData()
        return kind == "all" or bool(row["background"]) == (kind == "background")

    def job(self):
        return reading(source.PROCESSES)

    def fill(self, rows: list[Row]) -> None:
        super().fill(rows)
        self.total.setText(f"PGA đã cấp: {units.size(sum(row['pga'] or 0 for row in rows))}")


def blocking_order(rows: list[Row]) -> list[tuple[Row, Row | None]]:
    """Từng (phiên, phiên đang chặn nó), phiên chặn luôn đứng trước phiên bị chặn.

    Nếu các phiên chặn nhau thành vòng (deadlock) thì cắt vòng ở một chỗ.
    """
    by_sid = {row["sid"]: row for row in rows}
    waiting: dict[int, list[Row]] = defaultdict(list)
    roots = []
    for row in rows:
        if row["blocker"] in by_sid and row["blocker_instance"] is None:
            waiting[row["blocker"]].append(row)
        else:
            roots.append(row)
    result: list[tuple[Row, Row | None]] = []
    seen: set[int] = set()

    def visit(row: Row, parent: Row | None) -> None:
        if row["sid"] not in seen:
            seen.add(row["sid"])
            result.append((row, parent))
            for child in waiting[row["sid"]]:
                visit(child, row)

    for row in [*roots, *rows]:
        visit(row, None)
    return result


class LocksPage(Page):
    name, title, icon, every = "locks", "Khóa", "lock", 10
    _TREE = ("Phiên", "User", "Máy trạm", "Chương trình", "Module", "Đang chờ", "Đối tượng", "Chờ được")

    def __init__(self, monitor) -> None:
        super().__init__(monitor)
        self.summary = label()
        self.summary.setWordWrap(True)
        self.summary.setMinimumWidth(230)
        self.kill_button = button("Ngắt phiên…", lambda: monitor.kill(self.details.row))
        self.show_button = button("Xem phiên", lambda: monitor.show_page("sessions", self.details.row["sid"]))
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(self._TREE)
        self.tree.setIconSize(QSize(16, 16))
        self.tree.currentItemChanged.connect(lambda item, _: item and self._chosen(item.data(0, Qt.ItemDataRole.UserRole)))
        self.table = DataTable([
            *_IDS, Column("username", "User"), Column("object_name", "Đối tượng đang bị khóa"),
            Column("held_name", "Kiểu khóa"), Column("started", "Giao dịch bắt đầu", "date"), Column("status", "Trạng thái"),
            Column("call_seconds", "Ở trạng thái này", "seconds"), Column("osuser", "User máy trạm"), Column("machine", "Máy trạm"),
            Column("program", "Chương trình"), Column("module", "Module"),
        ], (*_SESSION_KEY, "object_name"), sort=("started", False), mark=session_mark, name="doi_tuong_bi_khoa")
        self.table.more_actions = lambda menu, row: session_actions(monitor, menu, row)
        self.table.clicked.connect(lambda _: self._chosen(self.table.current()))
        self.table.chosen.connect(lambda row: self.table.hasFocus() and self._chosen(row))
        self.details = Details(monitor)
        self.details.add_sql()
        self.bar(self.summary, right=(search_field(self.table), self.show_button, self.kill_button))
        self.box.addWidget(stack((self.tree, 190), (self.table, 210), (self.details, 190)), 1)
        self._chosen(None)

    def job(self):
        return lambda connection: (source.select(connection, source.BLOCKING), source.select(connection, source.LOCKED_OBJECTS))

    def fill(self, data: tuple[list[Row], list[Row]]) -> None:
        blocking, locked = data
        self.table.show_rows([name_modes(row) for row in locked])
        self._show_tree(blocking)
        waiting = sum(row["blocker"] is not None for row in blocking)
        self.summary.setText(
            f"{waiting} phiên đang chờ khóa. Dòng ngoài cùng là phiên gây ra." if waiting else "Không có phiên nào phải chờ khóa.")
        chosen = self.details.row
        same = lambda row: chosen and all(row[name] == chosen[name] for name in _SESSION_KEY)
        self._chosen(next((row for row in [*blocking, *locked] if same(row)), None))

    def _show_tree(self, rows: list[Row]) -> None:
        chosen = self.details.row
        self.tree.blockSignals(True)
        self.tree.clear()
        items: dict[int, QTreeWidgetItem] = {}
        for row, parent in blocking_order(rows):
            waits = row["blocker"] is not None
            where = f", bị phiên {row['blocker']} ở instance {row['blocker_instance']} chặn" if row["blocker_instance"] else ""
            item = QTreeWidgetItem([
                f"{row['sid']},{row['serial']}{where}", row["username"] or "", row["machine"] or "", row["program"] or "",
                row["module"] or "", row["event"] if waits else f"Đang giữ khóa ({row['status']})", row["wait_object"] or "",
                units.duration(row["wait_seconds"] or 0) if waits else "",
            ])
            item.setIcon(0, icons.icon("hourglass", "warning") if waits else icons.icon("lock", "error"))
            item.setData(0, Qt.ItemDataRole.UserRole, row)
            items[row["sid"]] = item
            items[parent["sid"]].addChild(item) if parent else self.tree.addTopLevelItem(item)
            if chosen and (chosen["sid"], chosen["serial"]) == (row["sid"], row["serial"]):
                self.tree.setCurrentItem(item)
        self.tree.expandAll()
        for column in range(len(self._TREE)):
            self.tree.resizeColumnToContents(column)
            self.tree.setColumnWidth(column, min(320, self.tree.columnWidth(column) + 12))
        self.tree.blockSignals(False)

    def _chosen(self, row: Row | None) -> None:
        self.details.look_at(row)
        self.show_button.setEnabled(row is not None)
        self.show_state()

    def show_state(self) -> None:
        self.kill_button.setEnabled(self.monitor.may_kill(self.details.row))
