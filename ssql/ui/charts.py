"""Biểu đồ của phần giám sát, tự vẽ bằng QPainter nên không cần thêm thư viện."""

from __future__ import annotations

import datetime as dt
import math
from collections import deque
from dataclasses import dataclass
from html import escape
from typing import Callable

from PyQt6.QtCore import QEvent, QPointF, QRectF, Qt
from PyQt6.QtGui import QBrush, QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QPolygonF
from PyQt6.QtWidgets import QApplication, QFrame, QMenu, QSizePolicy, QToolTip, QVBoxLayout

from ..core import export, units
from . import theme
from .dialogs import TextDialog
from .widgets import label

_PAD = 12
_LINE = 18          # chiều cao một dòng chữ nhỏ
_KEY = 14           # chỗ cho dấu màu đứng trước tên trong chú giải
_SHORTEST = 60.0    # trục thời gian không ngắn hơn chừng này giây


@dataclass(frozen=True)
class Series:
    key: str
    label: str
    tone: str


def nice_top(highest: float, binary: bool = False) -> tuple[float, float]:
    """(đỉnh trục, khoảng cách vạch) tròn số, đủ chứa ``highest``. ``binary`` cho dung lượng (bội số 1024)."""
    scale = 1.0
    if binary:
        highest = max(highest, 1024.0)      # dưới 1 KB thì các vạch chỉ toàn "0 B"
        while highest / scale >= 1024:
            scale *= 1024
    highest = highest / scale or 1.0
    power = 10 ** math.floor(math.log10(highest / 3))
    step = next(power * factor for factor in (1, 2, 5, 10) if highest / (power * factor) <= 4)
    return math.ceil(highest / step - 1e-9) * step * scale, step * scale


class _Plot(QFrame):
    """Khung thẻ, tiêu đề và phông chữ chung cho các biểu đồ."""

    def __init__(self, title: str) -> None:
        super().__init__()
        self.setProperty("card", True)
        self.setAccessibleName(title)
        self.setMouseTracking(True)
        self.title = title
        theme.notifier.changed.connect(self.update)

    def _fonts(self) -> tuple[QFont, QFont]:
        small, strong = QFont(self.font()), QFont(self.font())
        small.setPointSizeF(self.font().pointSizeF() - 1.5)
        strong.setPointSizeF(self.font().pointSizeF() - .5)
        strong.setWeight(QFont.Weight.DemiBold)
        return small, strong


class TimeChart(_Plot):
    """Số đo theo thời gian: các đường, hoặc các vùng xếp chồng khi ``stacked``."""

    def __init__(self, title: str, series: list[Series], shown: Callable[[float], str] = units.short, *,
                 stacked: bool = False, binary: bool = False, top: float | None = None, keep: int = 720) -> None:
        super().__init__(title)
        self.series, self.stacked = series, stacked
        self._shown, self._binary, self._top = shown, binary, top
        self.points: deque[tuple[float, dict[str, float | None]]] = deque(maxlen=keep)
        self._hover: int | None = None
        self.setMinimumSize(230, 150)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)

    def add(self, at: float, values: dict[str, float | None]) -> None:
        self.points.append((at, values))
        self.update()

    def clear(self) -> None:
        self.points.clear()
        self._hover = None
        self.update()

    # Tọa độ

    def _total(self, values: dict[str, float | None]) -> float:
        known = [values.get(item.key) or 0 for item in self.series]
        return sum(known) if self.stacked else max(known, default=0)

    def _span(self) -> tuple[float, float]:
        last = self.points[-1][0]
        return min(self.points[0][0], last - _SHORTEST), last

    def _plot_area(self, metrics, ticks: list[str]) -> QRectF:
        left = _PAD + max(metrics.horizontalAdvance(text) for text in ticks) + 8
        top = _PAD + _LINE * (1 + len(self._legend(metrics))) + 6
        return QRectF(left, top, max(10, self.width() - left - _PAD), max(10, self.height() - top - _PAD - _LINE))

    def _axis(self) -> tuple[float, list[float]]:
        highest = max((self._total(values) for _, values in self.points), default=0)
        top, step = (self._top, self._top / 4) if self._top else nice_top(highest, self._binary)
        count = round(top / step)
        return top, [step * index for index in range(count + 1)]

    def _runs(self) -> list[list[tuple[float, dict]]]:
        """Các đoạn liền nhau; lúc tạm dừng theo dõi thì để trống chứ không nối bừa."""
        gaps = sorted(b[0] - a[0] for a, b in zip(self.points, list(self.points)[1:], strict=False))
        limit = max(15.0, 3 * gaps[len(gaps) // 2]) if gaps else 0
        runs: list[list[tuple[float, dict]]] = [[]]
        for point in self.points:
            if any(point[1].get(item.key) is None for item in self.series):
                continue
            if runs[-1] and point[0] - runs[-1][-1][0] > limit:
                runs.append([])
            runs[-1].append(point)
        return [run for run in runs if run]

    # Vẽ

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        small, strong = self._fonts()
        text, muted = QColor(theme.color("text")), QColor(theme.color("muted"))
        painter.setFont(strong)
        painter.setPen(text)
        title = QRectF(_PAD, _PAD - 4, self.width() - 2 * _PAD, _LINE)
        latest = self.points[-1][1] if self.points else {}
        single = len(self.series) == 1
        now = latest.get(self.series[0].key) if single else None
        value = self._shown(now) if now is not None else ""
        room = title.width() - (painter.fontMetrics().horizontalAdvance(value) + 10 if value else 0)
        painter.drawText(title, Qt.AlignmentFlag.AlignVCenter, painter.fontMetrics().elidedText(
            self.title, Qt.TextElideMode.ElideRight, int(room)))
        painter.drawText(title, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, value)
        painter.setFont(small)
        self._paint_legend(painter)
        top, ticks = self._axis()
        names = [self._shown(tick) for tick in ticks]
        area = self._plot_area(painter.fontMetrics(), names)
        for tick, name in zip(ticks, names, strict=True):
            y = area.bottom() - area.height() * tick / top
            painter.setPen(QPen(QColor(theme.color("line")), 1))
            painter.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
            painter.setPen(muted)
            painter.drawText(QRectF(0, y - _LINE / 2, area.left() - 8, _LINE),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, name)
        runs = self._runs()
        if not runs:
            words = "Không có số liệu" if len(self.points) > 1 else "Đang chờ số liệu…"
            room = painter.boundingRect(area, Qt.AlignmentFlag.AlignCenter, words)
            painter.fillRect(room.adjusted(-6, 0, 6, 0), QColor(theme.color("surface")))      # để vạch lưới khỏi gạch ngang chữ
            painter.setPen(muted)
            painter.drawText(area, Qt.AlignmentFlag.AlignCenter, words)
            return
        first, last = self._span()
        self._paint_times(painter, area, first, last)
        place = lambda at, number: QPointF(
            area.left() + area.width() * (at - first) / (last - first),
            area.bottom() - area.height() * min(1, max(0, number / top)))
        for run in runs:
            self._paint_run(painter, area, run, place)
        self._paint_hover(painter, area, place)

    def _legend(self, metrics: QFontMetrics) -> list[list[tuple[Series, str]]]:
        """Các dòng chú giải. Đủ chỗ thì ghi cả giá trị hiện tại; chật thì chỉ ghi tên, chật nữa thì xuống dòng."""
        if len(self.series) < 2:
            return []
        latest = self.points[-1][1] if self.points else {}
        room, gap = self.width() - 2 * _PAD, 10
        width = lambda words: _KEY + metrics.horizontalAdvance(words) + gap
        full = [(item, item.label if latest.get(item.key) is None else f"{item.label}  {self._shown(latest[item.key])}") for item in self.series]
        if sum(width(words) for _, words in full) - gap <= room:
            return [full]
        rows: list[list[tuple[Series, str]]] = [[]]
        used = 0
        for item in self.series:
            if rows[-1] and used + width(item.label) - gap > room:
                rows.append([])
                used = 0
            rows[-1].append((item, item.label))
            used += width(item.label)
        return rows

    def _paint_legend(self, painter: QPainter) -> None:
        metrics = painter.fontMetrics()
        for number, row in enumerate(self._legend(metrics)):
            x, y = float(_PAD), _PAD + _LINE * (1 + number) - 1
            needed = sum(_KEY + metrics.horizontalAdvance(words) for _, words in row)
            gap = min(14.0, (self.width() - 2 * _PAD - needed) / max(1, len(row) - 1))
            for item, words in row:
                width = metrics.horizontalAdvance(words)
                color = QColor(theme.color(item.tone))
                if self.stacked:
                    painter.fillRect(QRectF(x, y + 5, 8, 8), color)
                else:
                    painter.setPen(QPen(color, 2, cap=Qt.PenCapStyle.RoundCap))
                    painter.drawLine(QPointF(x, y + 9), QPointF(x + 9, y + 9))
                painter.setPen(QColor(theme.color("muted")))
                painter.drawText(QRectF(x + _KEY, y, width + 2, _LINE), Qt.AlignmentFlag.AlignVCenter, words)
                x += _KEY + width + gap

    def _paint_times(self, painter: QPainter, area: QRectF, first: float, last: float) -> None:
        painter.setPen(QColor(theme.color("muted")))
        form = "%H:%M:%S" if last - first < 600 else "%H:%M"
        width = painter.fontMetrics().horizontalAdvance("00:00:00") + 12
        count = max(1, min(4, int(area.width() // (width * 1.6))))
        for index in range(count + 1):
            share = index / count
            x = area.left() + area.width() * share
            box = QRectF(x - width * share, area.bottom() + 3, width, _LINE)
            side = Qt.AlignmentFlag.AlignLeft if index == 0 else Qt.AlignmentFlag.AlignRight if index == count else Qt.AlignmentFlag.AlignHCenter
            painter.drawText(box, side | Qt.AlignmentFlag.AlignVCenter,
                             dt.datetime.fromtimestamp(first + (last - first) * share).strftime(form))

    def _paint_run(self, painter: QPainter, area: QRectF, run: list, place) -> None:
        if self.stacked:
            below = [0.0] * len(run)
            for item in self.series:
                above = [base + (values[item.key] or 0) for base, (_, values) in zip(below, run, strict=True)]
                if any(high > low for high, low in zip(above, below, strict=True)):
                    edge = [place(at, number) for (at, _), number in zip(run, above, strict=True)]
                    floor = [place(at, number) for (at, _), number in zip(run, below, strict=True)]
                    if len(run) == 1:       # mới có một lần đo: vẽ một cột hẹp
                        edge.append(edge[0] - QPointF(4, 0))
                        floor.append(floor[0] - QPointF(4, 0))
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QColor(theme.color(item.tone)))
                    painter.drawPolygon(QPolygonF(edge + floor[::-1]))
                    painter.setPen(QPen(QColor(theme.color("surface")), 1.5))
                    painter.drawPolyline(QPolygonF(edge))
                below = above
            return
        for item in self.series:
            line = [place(at, values[item.key]) for at, values in run]
            color = QColor(theme.color(item.tone))
            if len(self.series) == 1 and len(line) > 1:
                shape = QPainterPath(QPointF(line[0].x(), area.bottom()))
                for point in line:
                    shape.lineTo(point)
                shape.lineTo(QPointF(line[-1].x(), area.bottom()))
                wash = QColor(color)
                wash.setAlphaF(.1)
                painter.fillPath(shape, QBrush(wash))
            painter.setPen(QPen(color, 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            if len(line) > 1:
                painter.drawPolyline(QPolygonF(line))
            else:
                painter.drawPoint(line[0])

    def _paint_hover(self, painter: QPainter, area: QRectF, place) -> None:
        if self._hover is None or self._hover >= len(self.points):
            return
        at, values = self.points[self._hover]
        x = place(at, 0).x()
        painter.setPen(QPen(QColor(theme.color("border")), 1))
        painter.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
        if self.stacked:
            return
        for item in self.series:
            if values.get(item.key) is not None:
                painter.setPen(QPen(QColor(theme.color("surface")), 2))
                painter.setBrush(QColor(theme.color(item.tone)))
                painter.drawEllipse(place(at, values[item.key]), 5, 5)

    # Rê chuột, bàn phím, xem dạng bảng

    def _point_at(self, x: float) -> int | None:
        if not self.points:
            return None
        area = self._plot_area(QFontMetrics(self._fonts()[0]), [self._shown(tick) for tick in self._axis()[1]])
        first, last = self._span()
        wanted = first + (last - first) * (x - area.left()) / area.width()
        return min(range(len(self.points)), key=lambda index: abs(self.points[index][0] - wanted))

    def reading(self, index: int) -> str:
        """Chú thích của một lần đo: đủ mọi đường, giá trị đứng trước."""
        at, values = self.points[index]
        rows = "".join(
            f"<tr><td align='right'><b>{escape(self._shown(values[item.key]))}</b></td><td>&nbsp;&nbsp;{escape(item.label)}</td></tr>"
            for item in self.series if values.get(item.key) is not None)
        return f"{dt.datetime.fromtimestamp(at):%H:%M:%S}<table cellspacing='2'>{rows}</table>"

    def _point_to(self, index: int | None) -> None:
        self._hover = index
        self.update()

    def mouseMoveEvent(self, event) -> None:
        self._point_to(self._point_at(event.position().x()))
        if self._hover is not None:
            QToolTip.showText(event.globalPosition().toPoint(), self.reading(self._hover), self)

    def event(self, event: QEvent) -> bool:
        if event.type() in (QEvent.Type.Leave, QEvent.Type.FocusOut):
            self._point_to(None)
        return super().event(event)

    def keyPressEvent(self, event) -> None:
        step = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1}.get(event.key())
        if step and self.points:
            start = len(self.points) if self._hover is None else self._hover
            self._point_to(max(0, min(len(self.points) - 1, start + step)))
            QToolTip.showText(self.mapToGlobal(self.rect().center()), self.reading(self._hover), self)
        else:
            super().keyPressEvent(event)

    def as_text(self) -> str:
        rows = [[dt.datetime.fromtimestamp(at).strftime("%d/%m/%Y %H:%M:%S"),
                 *("" if values.get(s.key) is None else self._shown(values[s.key]) for s in self.series)]
                for at, values in self.points]
        return export.to_tsv(rows, ["Lúc", *(item.label for item in self.series)])

    def _menu(self, point) -> None:
        menu = QMenu(self)
        menu.addAction("Xem số liệu", lambda: TextDialog(self.title, self.as_text(), self.window()).show())
        menu.addAction("Sao chép số liệu", lambda: QApplication.clipboard().setText(self.as_text()))
        menu.exec(self.mapToGlobal(point))
        menu.deleteLater()


class HourMap(_Plot):
    """Số lần theo từng giờ của từng ngày; ô càng đậm là càng nhiều."""

    _ROW = 21

    def __init__(self, title: str, what: str) -> None:
        super().__init__(title)
        self._what = what
        self.days: list[dt.date] = []
        self.counts: dict[tuple[dt.date, int], int] = {}
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.show_counts([], {})

    def show_counts(self, days: list[dt.date], counts: dict[tuple[dt.date, int], int]) -> None:
        self.days, self.counts = days, counts
        self.setFixedHeight(2 * _PAD + 2 * _LINE + self._ROW * max(1, len(days)))
        self.update()

    def _cell(self) -> tuple[float, float, float]:
        """(mép trái, mép trên, bề rộng ô)"""
        return _PAD + 62, _PAD + 2 * _LINE, (self.width() - 2 * _PAD - 62 - 48) / 24

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        small, strong = self._fonts()
        text, muted = QColor(theme.color("text")), QColor(theme.color("muted"))
        painter.setFont(strong)
        painter.setPen(text)
        painter.drawText(QRectF(_PAD, _PAD - 4, self.width() - 2 * _PAD, _LINE), Qt.AlignmentFlag.AlignVCenter, self.title)
        painter.setFont(small)
        left, top, width = self._cell()
        painter.setPen(muted)
        for hour in range(24):
            painter.drawText(QRectF(left + hour * width, top - _LINE, width, _LINE), Qt.AlignmentFlag.AlignCenter, str(hour))
        painter.drawText(QRectF(left + 24 * width, top - _LINE, 48, _LINE),
                         Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "Cả ngày")
        most = max(self.counts.values(), default=1)
        for number, day in enumerate(self.days):
            y = top + number * self._ROW
            painter.setPen(muted)
            painter.drawText(QRectF(_PAD, y, 58, self._ROW), Qt.AlignmentFlag.AlignVCenter, f"{day:%d/%m}")
            for hour in range(24):
                count = self.counts.get((day, hour), 0)
                share = count / most
                color = QColor(theme.color("chart_blue")) if count else QColor(theme.color("line"))
                color.setAlphaF(.15 + .85 * share if count else .45)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(color)
                painter.drawRoundedRect(QRectF(left + hour * width + 1, y + 1, width - 2, self._ROW - 2), 3, 3)
                if count and width >= 18:
                    painter.setPen(QColor("#161513") if theme.current() is theme.LIGHT or share > .55 else text)
                    painter.drawText(QRectF(left + hour * width, y, width, self._ROW), Qt.AlignmentFlag.AlignCenter, str(count))
            painter.setPen(text)
            painter.drawText(QRectF(left + 24 * width, y, 48, self._ROW),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                             units.number(sum(self.counts.get((day, hour), 0) for hour in range(24))))

    def mouseMoveEvent(self, event) -> None:
        left, top, width = self._cell()
        hour, number = int((event.position().x() - left) // width), int((event.position().y() - top) // self._ROW)
        if 0 <= hour < 24 and 0 <= number < len(self.days):
            count = self.counts.get((self.days[number], hour), 0)
            QToolTip.showText(event.globalPosition().toPoint(),
                              f"<b>{count}</b> {self._what}<br>{hour}:00 đến {hour + 1}:00, {self.days[number]:%d/%m/%Y}", self)
        else:
            QToolTip.hideText()


class Tile(QFrame):
    """Một con số: tên, giá trị, ghi chú và thanh mức đầy (nếu có giới hạn)."""

    def __init__(self, title: str) -> None:
        super().__init__()
        self.setProperty("card", True)
        self.title = title
        self.name = label(title, "muted", "small")
        self.value = label("–", kind="title")
        self.note = label("", "muted", "small")
        self._notes = ("", "")
        self._percent: float | None = None
        box = QVBoxLayout(self)
        box.setContentsMargins(_PAD, 8, _PAD, 12)
        box.setSpacing(1)
        for widget in (self.name, self.value, self.note):
            widget.setMinimumWidth(10)      # hẹp thì rút bớt chữ chứ không đẩy các ô khác
            widget.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            box.addWidget(widget)
        theme.notifier.changed.connect(self.update)

    def say(self, value: str, note: str = "", percent: float | None = None, more: str = "") -> None:
        """``more`` viết tiếp sau ghi chú nếu ô đủ rộng; rê chuột vào ô thì lúc nào cũng thấy đủ."""
        self.value.setText(value)
        self._notes = (note, more)
        self.setToolTip("\n".join(filter(None, (f"{self.title}: {value}", note, more))))
        self._percent = percent
        self._fit()
        self.update()

    def _fit(self) -> None:
        for widget, texts in ((self.name, (self.title,)), (self.note, (", ".join(filter(None, self._notes)), self._notes[0]))):
            metrics, room = widget.fontMetrics(), widget.width()
            words = next((text for text in texts if metrics.horizontalAdvance(text) <= room), None)
            widget.setText(metrics.elidedText(texts[-1], Qt.TextElideMode.ElideRight, room) if words is None else words)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._fit()         # tới lúc hiện ra mới chắc chắn cỡ chữ

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self._percent is None:
            return
        from .table import severity

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = QColor(theme.color(severity(self._percent)))
        track = QRectF(_PAD, self.height() - 9, self.width() - 2 * _PAD, 4)
        painter.setPen(Qt.PenStyle.NoPen)
        soft = QColor(color)
        soft.setAlphaF(.2)
        painter.setBrush(soft)
        painter.drawRoundedRect(track, 2, 2)
        track.setWidth(track.width() * min(100, max(0, self._percent)) / 100)
        painter.setBrush(color)
        painter.drawRoundedRect(track, 2, 2)
