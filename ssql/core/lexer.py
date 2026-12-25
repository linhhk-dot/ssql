"""Tách văn bản SQL/PLSQL thành token. Không phụ thuộc giao diện."""

from __future__ import annotations

import re
from typing import Iterator, NamedTuple

COMMENT = "comment"
STRING = "string"
QIDENT = "qident"  # "Tên trong nháy kép"
WORD = "word"
NUMBER = "number"
OP = "op"


class Token(NamedTuple):
    kind: str
    start: int
    end: int
    text: str

    @property
    def upper(self) -> str:
        return self.text.upper()


_SPACE = re.compile(r"\s+")
_WORD = re.compile(r"[^\W\d][\w$#]*")
_NUMBER = re.compile(r"\d+(?:\.(?!\.)\d*)?(?:[eE][+-]?\d+)?")
_OPS = (":=", "||", "..", "=>", "<<", ">>", "<=", ">=", "<>", "!=", "**")
_Q_CLOSE = {"[": "]", "(": ")", "{": "}", "<": ">"}


def tokenize(text: str) -> Iterator[Token]:
    """Sinh token theo thứ tự, bỏ khoảng trắng.

    Chuỗi hay chú thích chưa đóng kéo dài tới hết văn bản, vì đó là
    trạng thái bình thường khi người dùng đang gõ dở.
    """
    pos, size = 0, len(text)
    while pos < size:
        space = _SPACE.match(text, pos)
        if space:
            pos = space.end()
            continue
        char = text[pos]
        kind, end = OP, pos + 1

        if text.startswith("--", pos):
            newline = text.find("\n", pos)
            kind, end = COMMENT, size if newline < 0 else newline
        elif text.startswith("/*", pos):
            close = text.find("*/", pos + 2)
            kind, end = COMMENT, size if close < 0 else close + 2
        elif (prefix := _string_prefix(text, pos)) is not None:
            kind, end = STRING, _string_end(text, pos, prefix)
        elif char == '"':
            close = text.find('"', pos + 1)
            kind, end = QIDENT, size if close < 0 else close + 1
        elif word := _WORD.match(text, pos):
            kind, end = WORD, word.end()
        elif number := _NUMBER.match(text, pos):
            kind, end = NUMBER, number.end()
        elif text[pos : pos + 2] in _OPS:
            end = pos + 2

        yield Token(kind, pos, end, text[pos:end])
        pos = end


def _string_prefix(text: str, pos: int) -> str | None:
    """Trả về phần đứng trước dấu nháy ('', n, q, nq) nếu tại pos là chuỗi."""
    for length in (0, 1, 2):
        if text[pos + length : pos + length + 1] == "'":
            prefix = text[pos : pos + length].lower()
            return prefix if prefix in ("", "n", "q", "nq") else None
    return None


def _string_end(text: str, pos: int, prefix: str) -> int:
    quote = pos + len(prefix)
    if prefix.endswith("q") and quote + 1 < len(text):
        opener = text[quote + 1]
        close = text.find(_Q_CLOSE.get(opener, opener) + "'", quote + 2)
        return len(text) if close < 0 else close + 2
    cursor = quote + 1
    while True:
        close = text.find("'", cursor)
        if close < 0:
            return len(text)
        if text[close + 1 : close + 2] != "'":
            return close + 1
        cursor = close + 2


def code_tokens(text: str) -> list[Token]:
    """Mọi token trừ chú thích."""
    return [token for token in tokenize(text) if token.kind != COMMENT]


def line_of(text: str, offset: int) -> int:
    """Số dòng (từ 0) của một vị trí."""
    return text.count("\n", 0, offset)


def line_col(text: str, offset: int) -> tuple[int, int]:
    """(dòng, cột), đều đếm từ 0."""
    offset = max(0, min(offset, len(text)))
    return text.count("\n", 0, offset), offset - (text.rfind("\n", 0, offset) + 1)


def offset_of(text: str, line: int, column: int) -> int:
    """Ngược với ``line_col``. Cột vượt quá thì lấy cuối dòng, dòng vượt quá thì lấy cuối văn bản."""
    start = 0
    for _ in range(line):
        newline = text.find("\n", start)
        if newline < 0:
            return len(text)
        start = newline + 1
    end = text.find("\n", start)
    return min(start + column, len(text) if end < 0 else end)
