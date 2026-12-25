"""Dựng các câu lệnh quản trị: thêm datafile, đổi cỡ, ngắt phiên. Ở đây chỉ dựng chữ, không chạy gì."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .source import quote_name
from .units import MB

_SMALLFILE_BLOCKS = 2**22 - 1       # số block tối đa của một file trong tablespace thường
_BIGFILE_BLOCKS = 2**32 - 1


@dataclass(frozen=True)
class FileSpec:
    """Một datafile sắp tạo. Dung lượng tính bằng MB."""

    name: str               # để trống thì Oracle tự đặt tên (Oracle Managed Files)
    size: int
    grow: bool = True
    step: int = 100
    limit: int | None = None    # None là UNLIMITED


def literal(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def size_clause(megabytes: int) -> str:
    return f"{megabytes // 1024}G" if megabytes and megabytes % 1024 == 0 else f"{megabytes}M"


def growth_clause(grow: bool, step: int = 0, limit: int | None = None) -> str:
    if not grow:
        return "autoextend off"
    most = "unlimited" if limit is None else size_clause(limit)
    return f"autoextend on next {size_clause(step)} maxsize {most}"


def _file_clause(spec: FileSpec) -> str:
    name = f"{literal(spec.name)} " if spec.name else ""
    return f"{name}size {size_clause(spec.size)}\n  {growth_clause(spec.grow, spec.step, spec.limit)}"


def add_file(tablespace: str, spec: FileSpec, temporary: bool = False) -> str:
    kind = "tempfile" if temporary else "datafile"
    return f"alter tablespace {quote_name(tablespace)}\n  add {kind} {_file_clause(spec)}"


def create_tablespace(name: str, spec: FileSpec) -> str:
    return f"create tablespace {quote_name(name)}\n  datafile {_file_clause(spec)}"


def _file(path: str, temporary: bool) -> str:
    return f"alter database {'tempfile' if temporary else 'datafile'} {literal(path)}"


def resize_file(path: str, megabytes: int, temporary: bool = False) -> str:
    return f"{_file(path, temporary)}\n  resize {size_clause(megabytes)}"


def change_growth(path: str, grow: bool, step: int = 0, limit: int | None = None, temporary: bool = False) -> str:
    return f"{_file(path, temporary)}\n  {growth_clause(grow, step, limit)}"


def kill_session(sid: int, serial: int) -> str:
    return f"alter system kill session '{int(sid)},{int(serial)}' immediate"


def largest_file(block_size: int, bigfile: bool = False) -> int:
    """Cỡ lớn nhất (MB) mà một file của tablespace được phép có."""
    return (_BIGFILE_BLOCKS if bigfile else _SMALLFILE_BLOCKS) * block_size // MB


def next_file_name(tablespace: str, existing: list[str]) -> str:
    """Gợi ý tên file kế tiếp theo cách đặt tên đang có, ví dụ users05.dbf -> users06.dbf.

    File do Oracle tự đặt tên trên ASM thì trả về tên nhóm đĩa ("+DATA").
    """
    if not existing:
        return ""
    last = existing[-1]
    if last.startswith("+"):
        return last.split("/")[0]
    folder, base = re.fullmatch(r"(.*[/\\])?([^/\\]*)", last).groups()
    stem, extension = re.fullmatch(r"(.*?)(\.[A-Za-z]+)?", base).groups()
    if stem.lower().startswith("o1_mf_"):       # tên do Oracle tự đặt, không theo số thứ tự được
        stem = tablespace.lower() + "01"
    prefix, digits = re.fullmatch(r"(.*?)(\d*)", stem).groups()
    taken = {name.lower() for name in existing}
    number, width = int(digits or 1), max(2, len(digits)) if len(digits) != 1 else 1
    while True:
        number += 1
        name = f"{folder or ''}{prefix}{number:0{width}d}{extension or '.dbf'}"
        if name.lower() not in taken:
            return name
