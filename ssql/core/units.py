"""Cách viết số, dung lượng và thời gian trong giao diện, theo kiểu Việt Nam: 1.234,5."""

from __future__ import annotations

MB = 1024 * 1024
_SWAP = str.maketrans(",.", ".,")


def number(value: float, digits: int = 0) -> str:
    return f"{value:,.{digits}f}".translate(_SWAP)


def short(value: float) -> str:
    """Số gọn cho trục biểu đồ và ô chỉ số: 0,35 · 12 · 1.840 · 25,3 nghìn · 1,2 triệu."""
    for limit, unit in ((1e9, " tỷ"), (1e6, " triệu"), (1e4, " nghìn")):
        if abs(value) >= limit:
            scaled = value / (1e3 if limit == 1e4 else limit)
            return _trim(scaled, 0 if abs(scaled) >= 100 else 1) + unit
    return _trim(value, 0 if abs(value) >= 100 else 1 if abs(value) >= 10 else 2)


def size(value: float) -> str:
    """Dung lượng tính bằng byte: 812 MB, 1,25 GB."""
    value = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(value) < 1024 or unit == "TB":
            break
        value /= 1024
    return f"{_trim(value, 0 if unit == 'B' or abs(value) >= 100 else 1 if abs(value) >= 10 else 2)} {unit}"


def duration(seconds: float) -> str:
    """0:12 · 12:05 · 3:02:11 · 2 ngày 03:02"""
    seconds = int(max(0, seconds))
    minutes, second = divmod(seconds, 60)
    hours, minute = divmod(minutes, 60)
    days, hour = divmod(hours, 24)
    if days:
        return f"{days} ngày {hour:02d}:{minute:02d}"
    return f"{hour}:{minute:02d}:{second:02d}" if hour else f"{minute}:{second:02d}"


def _trim(value: float, digits: int) -> str:
    text = number(value, digits)
    return text.rstrip("0").rstrip(",") if "," in text else text
