"""Các trang SQL nặng, I/O, Undo và Temp, Redo và Archive, Tác vụ dài, Tham số, Alert log."""

from __future__ import annotations

import datetime as dt
import re

from PyQt6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QPlainTextEdit, QTabWidget, QWidget

from ...core import units
from ...db import monitor as source
from ..charts import HourMap, Series, Tile, TimeChart
from ..table import Column, DataTable, Row
from ..widgets import Card, label
from ..windows import stack
from .base import ListPage, Page, reading, search_field, session_actions
from .details import Details
from .sessions import session_mark

READ_WRITE = [Series("read", "Đọc", "chart_blue"), Series("write", "Ghi", "chart_ochre")]
_WHO = [
    Column("sid", "SID"), Column("serial", "Serial#"), Column("username", "User"), Column("status", "Trạng thái"),
    Column("osuser", "User máy trạm"), Column("machine", "Máy trạm"), Column("program", "Chương trình"), Column("module", "Module"),
]


def picker(choices: dict, changed) -> QComboBox:
    box = QComboBox()
    for key, text in choices.items():
        box.addItem(text, key)
    box.setMinimumWidth(110)        # cửa sổ hẹp thì ô này co lại, đừng đẩy cửa sổ rộng ra
    box.activated.connect(lambda _: changed())
    return box


def tabbed(**pages: tuple[str, QWidget]) -> QTabWidget:
    tabs = QTabWidget()
    tabs.setDocumentMode(True)
    for title, widget in pages.values():
        tabs.addTab(widget, title)
    return tabs


def row_of(*widgets: QWidget) -> QHBoxLayout:
    row = QHBoxLayout()
    row.setSpacing(8)
    for widget in widgets:
        row.addWidget(widget, 1)
    return row


class TopSqlPage(ListPage):
    name, title, icon = "top_sql", "SQL nặng", "bars"
    columns = [
        Column("sql_id", "SQL ID"), Column("sql_text", "Câu SQL"), Column("schema_name", "Schema"), Column("module", "Module"),
        Column("executions", "Số lần chạy", "integer"), Column("elapsed", "Tổng thời gian (giây)", "decimal"),
        Column("per_run", "Mỗi lần (giây)", "decimal"), Column("cpu", "CPU (giây)", "decimal"),
        Column("io_wait", "Chờ I/O (giây)", "decimal"), Column("buffer_gets", "Đọc logic", "integer"),
        Column("disk_reads", "Đọc đĩa", "integer"), Column("rows_processed", "Số dòng", "integer"),
        Column("active_at", "Chạy lần cuối", "date"),
    ]
    key = ("sql_id", "plan_hash")
    sort = ("elapsed", True)
    empty = "Không có câu nào chạy trong khoảng này."

    def __init__(self, monitor) -> None:
        super().__init__(monitor)
        self.table.more_actions = lambda menu, row: session_actions(monitor, menu, row)
        self.table.opened.connect(monitor.open_sql)
        self.table.chosen.connect(self.details.look_at)

    def options(self) -> list[QWidget]:
        self.order = picker(source.TOP_SQL_ORDERS, self._order_changed)
        self.minutes = picker({15: "15 phút qua", 60: "1 giờ qua", 1440: "24 giờ qua"}, self.choice_changed)
        self.minutes.setCurrentIndex(1)
        return [label("50 câu nặng nhất theo", "muted"), self.order, self.minutes]

    def body(self) -> QWidget:
        self.details = Details(self.monitor)
        self.details.add_sql(("sql_id",))
        return stack((self.table, 380), (self.details, 260))

    def _order_changed(self) -> None:
        self.table.sort_by(self.order.currentData())
        self.choice_changed()

    def job(self):
        order, minutes = self.order.currentData(), self.minutes.currentData()
        return lambda connection: source.top_sql(connection, order, minutes)


def _io_columns(*first: Column) -> list[Column]:
    return [
        *first, Column("read_bytes_rate", "Đọc", "speed"), Column("write_bytes_rate", "Ghi", "speed"),
        Column("reads_rate", "Lần đọc/giây", "decimal"), Column("writes_rate", "Lần ghi/giây", "decimal"),
    ]


class IoPage(Page):
    name, title, icon, every = "io", "I/O", "disk", 10

    def __init__(self, monitor) -> None:
        super().__init__(monitor)
        self._last: Row | None = None
        self.volume = TimeChart("Dung lượng đọc và ghi mỗi giây", READ_WRITE, lambda value: f"{units.size(value)}/s", binary=True)
        self.requests = TimeChart("Số lần đọc và ghi mỗi giây", READ_WRITE)
        totals = [Column("reads", "Tổng lần đọc", "integer"), Column("writes", "Tổng lần ghi", "integer")]
        self.files = DataTable([
            *_io_columns(Column("tablespace_name", "Tablespace"), Column("file_name", "File", "path")),
            Column("read_ms_now", "Mỗi lần đọc", "ms", "Trung bình trong khoảng vừa qua"),
            Column("write_ms_now", "Mỗi lần ghi", "ms", "Trung bình trong khoảng vừa qua"),
            Column("read_ms_all", "Mỗi lần đọc, từ lúc khởi động", "ms"), Column("write_ms_all", "Mỗi lần ghi, từ lúc khởi động", "ms"), *totals,
        ], ("file_name",), sort=("read_bytes_rate", True), name="io_theo_file")
        self.functions = DataTable([*_io_columns(Column("name", "Loại việc")), *totals], ("name",),
                                   sort=("read_bytes_rate", True), name="io_theo_loai")
        self.waits = DataTable([
            Column("name", "Sự kiện chờ"), Column("wait_class", "Loại"), Column("waits_rate", "Lần chờ/giây", "decimal"),
            Column("wait_ms_now", "Mỗi lần chờ", "ms", "Trung bình trong khoảng vừa qua"),
            Column("wait_ms_all", "Mỗi lần chờ, từ lúc khởi động", "ms"), Column("waits", "Tổng lần chờ", "integer"),
        ], ("name",), sort=("waits_rate", True), name="cho_io")
        self.note = label("Đang đo, chờ lần đọc thứ hai để tính tốc độ…", "muted")
        self.bar(search_field(self.files, self.functions, self.waits), self.note)
        self.box.addLayout(row_of(self.volume, self.requests))
        self.box.addWidget(Card(tabbed(
            files=("Theo file", self.files), functions=("Theo loại việc", self.functions), waits=("Theo sự kiện chờ", self.waits),
        )), 1)
        for chart in (self.volume, self.requests):
            chart.setFixedHeight(170)

    def job(self):
        return source.io_snapshot

    def next_wait(self) -> float | None:
        return 3 if self.note.isVisible() else None

    def fill(self, data: Row) -> None:
        old, self._last = self._last, data
        seconds = data["at"] - old["at"] if old else 0
        rows = {name: source.io_rates(data[name], old and old[name], seconds) for name in ("files", "functions", "waits")}
        self.files.show_rows(rows["files"])
        self.functions.show_rows(rows["functions"])
        self.waits.show_rows(rows["waits"])
        self.note.setVisible(old is None)
        total = lambda name: _sum(row[name] for row in rows["functions"])
        if old:
            now = dt.datetime.now().timestamp()
            self.volume.add(now, {"read": total("read_bytes_rate"), "write": total("write_bytes_rate")})
            self.requests.add(now, {"read": total("reads_rate"), "write": total("writes_rate")})


def _sum(values) -> float | None:
    known = [value for value in values if value is not None]
    return sum(known) if known else None


class UndoTempPage(Page):
    name, title, icon = "undo_temp", "Undo và Temp", "rollback"

    def __init__(self, monitor) -> None:
        super().__init__(monitor)
        self.tiles = {name: Tile(title) for name, title in (
            ("undo", "Undo đang dùng"), ("temp", "Temp đang dùng"), ("longest", "Câu dài nhất trong 24 giờ"), ("errors", "Lỗi undo trong 24 giờ"))}
        size = Column("bytes", "Dung lượng", "size")
        since = Column("call_seconds", "Ở trạng thái này", "seconds")
        self.undo = DataTable([*_WHO[:4], size, Column("records", "Số bản ghi undo", "integer"), Column("started", "Giao dịch bắt đầu", "date"),
                               since, *_WHO[4:]], ("sid", "serial", "started"), sort=("bytes", True), mark=session_mark, name="undo")
        self.temp = DataTable([*_WHO[:4], Column("tablespace_name", "Tablespace"), Column("kind", "Dùng để"), size, since, *_WHO[4:]],
                              ("sid", "serial", "tablespace_name", "kind"), sort=("bytes", True), mark=session_mark, name="temp")
        self.extents = DataTable([Column("tablespace_name", "Tablespace"), Column("meaning", "Tình trạng"), size, Column("extents", "Số extent", "integer")],
                                 ("tablespace_name", "status"), sort=("bytes", True), name="undo_extent")
        self.details = Details(monitor)
        self.details.add_sql()
        for table in (self.undo, self.temp):
            table.more_actions = lambda menu, row: session_actions(monitor, menu, row)
            table.chosen.connect(lambda row, table=table: table is self.tabs.currentWidget() and self.details.look_at(row))
        self.tabs = tabbed(undo=("Giao dịch đang giữ undo", self.undo), temp=("Phiên đang dùng temp", self.temp),
                           extents=("Undo theo tình trạng", self.extents))
        self.tabs.currentChanged.connect(lambda _: self.details.look_at(self.tabs.currentWidget().current()))
        self.box.addLayout(row_of(*self.tiles.values()))
        self.box.addWidget(stack((self.tabs, 340), (self.details, 220)), 1)

    def job(self):
        def read(connection) -> Row:
            return {name: source.select(connection, sql) for name, sql in (
                ("undo", source.UNDO_SESSIONS), ("temp", source.TEMP_SESSIONS), ("extents", source.UNDO_EXTENTS),
            )} | {"history": source.one(connection, source.UNDO_HISTORY)}

        return read

    def fill(self, data: Row) -> None:
        meaning = {"ACTIVE": "Giao dịch đang dùng", "UNEXPIRED": "Còn giữ cho truy vấn cũ", "EXPIRED": "Dùng lại được"}
        self.undo.show_rows(data["undo"])
        self.temp.show_rows(data["temp"])
        self.extents.show_rows([row | {"meaning": meaning.get(row["status"], row["status"])} for row in data["extents"]])
        for name in ("undo", "temp"):
            rows = data[name]
            self.tiles[name].say(units.size(sum(row["bytes"] or 0 for row in rows)), f"{len({row['sid'] for row in rows})} phiên")
        past = data["history"]
        known = past.get("longest") is not None
        self.tiles["longest"].say(units.duration(past["longest"]) if known else "–",
                                  f"undo giữ được {units.duration(past['retention'])}" if known else "")
        too_old, no_space = past.get("too_old") or 0, past.get("no_space") or 0
        self.tiles["errors"].say(str(too_old + no_space), f"{too_old} lần ORA-01555", more=f"{no_space} lần hết chỗ")


class RedoPage(Page):
    name, title, icon = "redo", "Redo và Archive", "redo"
    _DAYS = 7
    _STATUS = {"CURRENT": "Đang ghi", "ACTIVE": "Còn cần để khôi phục", "INACTIVE": "Rảnh", "UNUSED": "Chưa dùng"}

    def __init__(self, monitor) -> None:
        super().__init__(monitor)
        self.area = Tile("Vùng khôi phục (FRA)")
        self.group_size = Tile("Cỡ mỗi nhóm redo")
        self.archived = Tile("Chưa lưu archive")
        self.switches = HourMap("Số lần chuyển redo log theo giờ", "lần chuyển log")
        self.groups = DataTable([
            Column("group_no", "Nhóm"), Column("thread_no", "Thread"), Column("sequence_no", "Sequence"), Column("bytes", "Cỡ", "size"),
            Column("meaning", "Tình trạng"), Column("archived_name", "Đã lưu archive"), Column("first_time", "Bắt đầu ghi lúc", "date"),
            Column("member", "File", "path"),
        ], ("group_no", "member"), name="redo")
        self.usage = DataTable([
            Column("file_type", "Loại file"), Column("used_pct", "Chiếm", "progress"), Column("reclaimable_pct", "Xóa bớt được", "progress"),
            Column("files", "Số file", "integer"),
        ], ("file_type",), sort=("used_pct", True), name="fra")
        self.box.addLayout(row_of(self.area, self.group_size, self.archived))
        self.box.addWidget(self.switches)
        self.box.addWidget(Card(tabbed(groups=("Các nhóm redo", self.groups), usage=("Trong vùng khôi phục", self.usage))), 1)

    def job(self):
        def read(connection) -> Row:
            return {
                "groups": source.select(connection, source.REDO_GROUPS), "area": source.recovery_area(connection),
                "switches": source.select(connection, source.LOG_SWITCHES, days=self._DAYS - 1),
                "usage": source.select(connection, source.RECOVERY_USAGE), "database": source.one(connection, source.DATABASE),
                "today": (source.one(connection, source.INSTANCE).get("read_at") or dt.datetime.now()).date(),
            }

        return read

    def fill(self, data: Row) -> None:
        self.groups.show_rows([row | {
            "meaning": self._STATUS.get(row["status"], row["status"]), "archived_name": "Rồi" if row["archived"] == "YES" else "Chưa",
        } for row in data["groups"]])
        self.usage.show_rows(data["usage"])
        self.switches.show_counts(
            [data["today"] - dt.timedelta(days=back) for back in range(self._DAYS)],
            {(row["at_hour"].date(), row["at_hour"].hour): row["total"] for row in data["switches"] if row["at_hour"]})
        sizes = {row["group_no"]: row["bytes"] or 0 for row in data["groups"]}
        self.group_size.say(units.size(max(sizes.values())) if sizes else "–", f"{len(sizes)} nhóm")
        archiving = data["database"].get("log_mode") == "ARCHIVELOG"
        waiting = {row["group_no"] for row in data["groups"] if row["archived"] == "NO" and row["status"] not in ("CURRENT", "UNUSED")}
        self.archived.say(f"{len(waiting)} nhóm" if archiving else "Không dùng", "ARCHIVELOG" if archiving else "NOARCHIVELOG")
        say_recovery_area(self.area, data["area"])


def recovery_percent(area: Row | None) -> float | None:
    """Phần thật sự bị chiếm, không tính những file Oracle tự xóa được."""
    if not area or not area.get("space_limit"):
        return None
    return 100 * (area["space_used"] - area["space_reclaimable"]) / area["space_limit"]


def say_recovery_area(tile: Tile, area: Row | None) -> None:
    percent = recovery_percent(area)
    if area and area.get("hidden"):
        tile.say("–", "chỉ xem từ CDB", more="database có bật FRA nhưng trong PDB không thấy số liệu")
    elif percent is None:
        tile.say("Không dùng")
    else:
        tile.say(f"{units.number(percent, 1)}%", f"giới hạn {units.size(area['space_limit'])}", percent)


def _unfinished(row: Row) -> bool:
    return (row["sofar"] or 0) < (row["totalwork"] or 0)


class LongPage(ListPage):
    name, title, icon, every = "long_operations", "Tác vụ dài", "hourglass", 10
    columns = [
        Column("sid", "SID"), Column("serial", "Serial#"), Column("username", "User"), Column("opname", "Việc đang làm"),
        Column("target", "Đối tượng"), Column("done_pct", "Tiến độ", "progress"), Column("time_remaining", "Còn khoảng", "seconds"),
        Column("elapsed_seconds", "Đã chạy", "seconds"), Column("start_time", "Bắt đầu lúc", "date"), Column("message", "Chi tiết"),
        Column("sql_id", "SQL ID"),
    ]
    key = ("sid", "serial", "opname", "target", "start_time")
    sort = ("start_time", True)
    empty = "Không có tác vụ dài nào trong 1 giờ qua."

    def __init__(self, monitor) -> None:
        super().__init__(monitor)
        self.table.more_actions = lambda menu, row: session_actions(monitor, menu, row)
        self.table.opened.connect(lambda row: monitor.show_page("sessions", row["sid"]))
        self.table.refilter(lambda row: not self.unfinished.isChecked() or _unfinished(row))

    def options(self) -> list[QWidget]:
        self.unfinished = QCheckBox("Chỉ việc chưa xong")
        self.unfinished.toggled.connect(lambda _: self.table.refilter())
        return [self.unfinished]

    def mark(self, row: Row) -> tuple:
        return ("dot", "success", False) if _unfinished(row) else ("ring", "muted", True)

    def job(self):
        return reading(source.LONG_OPERATIONS)


class ParametersPage(ListPage):
    name, title, icon = "parameters", "Tham số", "sliders"
    columns = [
        Column("name", "Tham số"), Column("value", "Giá trị"), Column("origin", "Nguồn"),
        Column("change", "Đổi được lúc đang chạy"), Column("description", "Ý nghĩa"),
    ]
    key = ("name",)
    _CHANGE = {"IMMEDIATE": "Có, áp dụng ngay", "DEFERRED": "Có, cho phiên mới", "FALSE": "Phải khởi động lại"}

    def options(self) -> list[QWidget]:
        self.changed = QCheckBox("Chỉ tham số đã đặt khác mặc định")
        self.changed.toggled.connect(lambda _: self.table.refilter(lambda row: not self.changed.isChecked() or row["origin"] != "Mặc định"))
        return [self.changed]

    def job(self):
        return reading(source.PARAMETERS)

    def fill(self, rows: list[Row]) -> None:
        super().fill([row | {
            "origin": "Mặc định" if row["isdefault"] == "TRUE" and row["ismodified"] == "FALSE" else
                      "Đặt trong file tham số" if row["ismodified"] == "FALSE" else "Đổi sau khi khởi động",
            "change": self._CHANGE.get(row["issys_modifiable"], row["issys_modifiable"]),
        } for row in rows])


class AlertPage(ListPage):
    name, title, icon = "alert_log", "Alert log", "log"
    columns = [Column("at_time", "Lúc", "date"), Column("message", "Nội dung")]
    key = ("at_time", "message")
    sort = ("at_time", True)
    empty = "Không có dòng nào trong khoảng này."

    def __init__(self, monitor) -> None:
        super().__init__(monitor)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.chosen.connect(lambda row: self.message.setPlainText((row or {}).get("message") or ""))
        self.table.refilter(lambda row: not self.errors_only.isChecked() or is_alert_error(row))

    def options(self) -> list[QWidget]:
        self.hours = picker({1: "1 giờ qua", 6: "6 giờ qua", 24: "24 giờ qua", 72: "3 ngày qua", 168: "7 ngày qua"}, self.choice_changed)
        self.hours.setCurrentIndex(2)
        self.errors_only = QCheckBox("Chỉ lỗi")
        self.errors_only.toggled.connect(lambda _: self.table.refilter())
        return [self.hours, self.errors_only]

    def body(self) -> QWidget:
        self.message = QPlainTextEdit(readOnly=True)
        self.message.setObjectName("log")
        return stack((self.table, 420), (self.message, 130))

    def mark(self, row: Row) -> tuple | None:
        return ("error", "error", False) if is_alert_error(row) else None

    def job(self):
        return reading(source.ALERT_LOG, hours=self.hours.currentData())

    def fill(self, rows: list[Row]) -> None:
        super().fill([row | {"message": (row["message"] or "").strip()} for row in rows])


def is_alert_error(row: Row) -> bool:
    """Loại 2 và 3 là lỗi; nhiều lỗi khác chỉ nhận ra được qua mã ORA-."""
    return row["message_type"] in (2, 3) or bool(re.search(r"\bORA-\d+", row["message"] or ""))
