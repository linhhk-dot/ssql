"""Trang Tổng quan: các chỉ số chính, biểu đồ và những việc cần chú ý."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QScrollArea, QToolButton, QVBoxLayout, QWidget

from ...core import units
from ...db import monitor as source
from ..charts import Series, Tile, TimeChart
from ..table import WARNING, Row, severity
from ..widgets import Card, Glyph, label
from .base import Page
from .lists import READ_WRITE, recovery_percent, say_recovery_area

_WAITS = [
    Series("cpu", "CPU", "chart_green"), Series("io", "I/O", "chart_blue"), Series("commit", "Commit", "chart_ochre"),
    Series("contention", "Tranh chấp", "chart_purple"), Series("lock", "Khóa", "chart_red"), Series("other", "Khác", "chart_other"),
]
_WAIT_GROUPS = {
    "CPU": "cpu", "User I/O": "io", "System I/O": "io", "Commit": "commit", "Concurrency": "contention", "Application": "lock",
}
_SPACE_EVERY = 600      # giây; câu này nặng hơn các câu khác
_MOST_FINDINGS = 5
_GAP = 8


@dataclass(frozen=True)
class Finding:
    tone: str
    text: str
    page: str = ""          # trang có chi tiết
    about: Any = None       # dòng cần chọn ở trang đó


def percent_of(row: Row) -> float | None:
    """Mức dùng của một dòng V$RESOURCE_LIMIT; giới hạn là chữ, có thể là UNLIMITED."""
    most = row["most"] or ""
    return 100 * row["used"] / int(most) if most.isdigit() and int(most) else None


def findings(data: Row, space: list[Row], user: str) -> list[Finding]:
    """Những điều người quản trị nên biết, việc gấp đứng trước."""
    found = []
    if blocked := (data["counts"] or {}).get("blocked"):
        found.append(Finding("warning", f"{blocked} phiên đang phải chờ khóa của phiên khác.", "locks"))
    percent = recovery_percent(data["area"])
    if percent is not None and percent >= WARNING:
        found.append(Finding(
            severity(percent), f"Vùng khôi phục (FRA) đã dùng {units.number(percent, 1)}%. Đầy hẳn thì database ngừng nhận giao dịch.", "redo"))
    for row in data["limits"]:
        percent = percent_of(row)
        if percent is not None and percent >= WARNING:
            what = {"processes": "tiến trình", "sessions": "phiên"}[row["name"]]
            found.append(Finding(
                severity(percent), f"Số {what} là {units.number(row['used'])} / {units.number(int(row['most']))}, gần chạm giới hạn. "
                "Chạm giới hạn thì không ai đăng nhập được nữa.", "processes"))
    full = [Finding(severity(row["used_pct"]), f"Tablespace {row['name']} đã dùng {units.number(row['used_pct'], 1)}% cỡ tối đa.",
                    "tablespaces", row["name"]) for row in space if row["used_pct"] is not None]
    found += full
    found.sort(key=lambda item: item.tone != "error")
    if len(found) > _MOST_FINDINGS:
        left = len(found) - _MOST_FINDINGS + 1
        found = [*found[:_MOST_FINDINGS - 1], Finding("warning", f"Còn {left} mục nữa, chủ yếu là tablespace gần đầy.", "tablespaces")]
    if not found:
        found = [Finding("success", "Không thấy gì bất thường.")]
    if data["database"] and data["database"]["open_mode"] != "READ WRITE":
        found.append(Finding("info", f"Database đang mở ở chế độ {data['database']['open_mode']}."))
    if data["instance"] and data["instance"]["parallel"] == "YES":
        found.append(Finding("info", f"Database chạy RAC, ở đây chỉ có số liệu của instance {data['instance']['instance_name']}."))
    if data["denied"]:
        found.append(Finding("info", f"User {user} chưa được xem một phần số liệu. Nhờ DBA cấp quyền select_catalog_role để thấy đủ."))
    return found


class _Scroller(QScrollArea):
    """Vùng cuộn báo bề rộng phần nhìn thấy mỗi khi đổi cỡ."""

    resized = pyqtSignal(int)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.resized.emit(self.viewport().width())


class OverviewPage(Page):
    name, title, icon, every = "overview", "Tổng quan", "pulse", 5

    def __init__(self, monitor) -> None:
        super().__init__(monitor)
        self._last: Row | None = None
        self._space: list[Row] = []
        self._space_at: float | None = None
        self._findings: list[Finding] = []
        self.facts = label(tone="muted", kind="small")
        self.tiles = {name: Tile(title) for name, title in (
            ("cpu", "CPU máy chủ"), ("active", "Phiên đang chạy"), ("processes", "Tiến trình"), ("sga", "SGA"),
            ("pga", "PGA đã cấp"), ("area", "Vùng khôi phục (FRA)"))}
        self.attention = QVBoxLayout()
        self.attention.setSpacing(2)
        notes = QWidget()
        notes.setLayout(self.attention)
        speed = lambda value: f"{units.size(value)}/s"
        self.waits = TimeChart("Phiên đang chạy, chia theo việc đang chờ", _WAITS, stacked=True)
        self.cpu = TimeChart("CPU máy chủ", [Series("cpu", "CPU", "chart_green")], lambda value: f"{units.number(value)}%", top=100)
        self.disk = TimeChart("Đọc và ghi đĩa", READ_WRITE, speed, binary=True)
        self.commits = TimeChart("Giao dịch mỗi giây", [Series("rate", "Giao dịch mỗi giây", "chart_ochre")])
        self.runs = TimeChart("Câu lệnh chạy mỗi giây", [Series("rate", "Câu lệnh mỗi giây", "chart_green")])
        self.redo = TimeChart("Redo sinh ra", [Series("rate", "Redo", "chart_ochre")], speed, binary=True)
        self._numbers, self._charts = QGridLayout(), QGridLayout()
        self._columns: tuple[int, int] = (0, 0)
        for grid in (self._numbers, self._charts):
            grid.setSpacing(_GAP)
        body = QWidget()
        body.setObjectName("plain")
        box = QVBoxLayout(body)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(8)
        box.addWidget(self.facts)
        box.addLayout(self._numbers)
        box.addWidget(Card(notes, margin=4))
        box.addLayout(self._charts, 1)
        self._arrange(1000)
        scroll = _Scroller(widgetResizable=True, frameShape=QFrame.Shape.NoFrame)
        scroll.resized.connect(self._arrange)
        scroll.setObjectName("plain")
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(body)
        self.box.addWidget(scroll)

    def _arrange(self, width: int) -> None:
        """Cửa sổ hẹp thì xếp ít cột hơn, không để các ô bên phải bị khuất."""
        fit = lambda narrowest, *counts: next((count for count in counts if width >= count * (narrowest + _GAP) - _GAP), 1)
        columns = fit(118, 6, 3, 2), fit(230, 3, 2)
        if columns == self._columns:
            return
        self._columns = columns
        charts = (self.waits, self.cpu, self.disk, self.commits, self.runs, self.redo)
        for grid, widgets, count in zip((self._numbers, self._charts), (self.tiles.values(), charts), columns, strict=True):
            for index, widget in enumerate(widgets):
                grid.addWidget(widget, index // count, index % count)       # đã ở trong lưới thì được dời chỗ
            for column in range(6):
                grid.setColumnStretch(column, int(column < count))

    def job(self):
        with_space = self._space_at is None or time.monotonic() - self._space_at >= _SPACE_EVERY
        return lambda connection: source.overview(connection, with_space)

    def next_wait(self) -> float | None:
        return 2 if len(self.cpu.points) < 1 else None      # tốc độ cần hai lần đọc, đừng bắt chờ lâu

    def fill(self, data: Row) -> None:
        old, self._last = self._last, data
        if "space" in data:
            self._space, self._space_at = data["space"], time.monotonic()
        seconds = data["at"] - old["at"] if old else 0

        def growth(part: str, name: str) -> float | None:
            """Tăng bao nhiêu từ lần đọc trước; None nếu chưa có gì để so hoặc database vừa khởi động lại."""
            new, past = data[part].get(name), old[part].get(name) if old else None
            return new - past if seconds > 0 and None not in (new, past) and new >= past else None

        def rate(name: str) -> float | None:
            change = growth("counters", name)
            return None if change is None else change / seconds

        busy, idle = growth("host", "BUSY_TIME"), growth("host", "IDLE_TIME")
        cpu = 100 * busy / (busy + idle) if None not in (busy, idle) and busy + idle else None
        active = dict.fromkeys((item.key for item in _WAITS), 0)
        for row in data["active"]:
            active[_WAIT_GROUPS.get(row["wait_class"], "other")] += row["total"] or 0
        self.waits.add(data["at"], {} if "active" in data["denied"] else active)
        if old:
            ends = [rate("user commits"), rate("user rollbacks")]
            self.cpu.add(data["at"], {"cpu": cpu})
            self.disk.add(data["at"], {"read": rate("physical read total bytes"), "write": rate("physical write total bytes")})
            self.commits.add(data["at"], {"rate": None if None in ends else sum(ends)})
            self.runs.add(data["at"], {"rate": rate("execute count")})
            self.redo.add(data["at"], {"rate": rate("redo size")})
        self._show_tiles(data, cpu, sum(active.values()), growth)
        self._show_findings(findings(data, self._space, self.monitor.workspace.user))
        self._show_facts(data)

    def _show_tiles(self, data: Row, cpu: float | None, active: int, growth) -> None:
        tiles, counts = self.tiles, data["counts"] or {}
        cores = data["host"].get("NUM_CPUS")
        tiles["cpu"].say("–" if cpu is None else f"{units.number(cpu)}%", f"{cores} CPU" if cores else "", cpu)
        if counts:
            tiles["active"].say(str(active), f"trong {units.number(counts['users'] or 0)} phiên",
                                more="không kể phiên ACTIVE mà đang chờ việc")
        limits = {row["name"]: row for row in data["limits"]}
        if row := limits.get("processes"):
            more = "tính cho cả instance" if row["peak"] is None else f"cao nhất {row['peak']}"
            tiles["processes"].say(units.number(row["used"]), f"giới hạn {row['most']}" if row["most"] else "", percent_of(row), more)
        hit = None
        if gets := sum(growth("counters", name) or 0 for name in ("db block gets from cache", "consistent gets from cache")):
            hit = max(0.0, 100 - 100 * (growth("counters", "physical reads cache") or 0) / gets)
        if data["sga"]:
            cache = units.size(data["sga"].get("Buffer Cache Size", 0))
            notes = [f"cache {cache}"] if hit is None else [f"trúng cache {units.number(hit, 1)}%", f"cache {cache}"]
            tiles["sga"].say(units.size(data["sga"].get("Maximum SGA Size", 0)), notes[0], more="".join(notes[1:]))
        if data["pga"]:
            target = data["pga"].get("aggregate PGA target parameter")
            tiles["pga"].say(units.size(data["pga"].get("allocated") or 0), f"mục tiêu {units.size(target)}" if target else "")
        if "area" not in data["denied"]:
            say_recovery_area(tiles["area"], data["area"])

    def _show_facts(self, data: Row) -> None:
        database, instance = data["database"], data["instance"]
        parts = []
        if database:
            name, here = database["db_name"], database["here"]
            if here and here.upper() != name.upper():
                name = f"PDB {here} trong {name}"
            parts.append(f"{name}, {database['database_role']}, {database['log_mode']}")
        if instance:
            uptime = (instance["read_at"] - instance["startup_time"]).total_seconds()
            parts += [f"instance {instance['instance_name']} trên máy {instance['host_name']}", f"đã chạy {units.duration(uptime)}"]
        self.facts.setText("   ·   ".join(parts))

    def _show_findings(self, found: list[Finding]) -> None:
        if found == self._findings:
            return
        self._findings = found
        while item := self.attention.takeAt(0):
            item.widget().deleteLater()
        for finding in found:
            self.attention.addWidget(self._line(finding))

    def _line(self, finding: Finding) -> QWidget:
        line = QWidget()
        row = QHBoxLayout(line)
        row.setContentsMargins(8, 1, 4, 1)
        row.setSpacing(8)
        icon = {"error": "error", "warning": "warning", "success": "success"}.get(finding.tone, "info")
        row.addWidget(Glyph(icon, finding.tone, 18))
        text = label(finding.text)
        text.setWordWrap(True)
        row.addWidget(text, 1)
        if finding.page:
            link = QToolButton(text="Xem")
            link.setAccessibleName(f"Xem: {finding.text}")
            link.clicked.connect(lambda: self.monitor.show_page(finding.page, finding.about))
            row.addWidget(link)
        return line
