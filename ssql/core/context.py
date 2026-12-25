"""Hiểu câu SQL đang gõ để gợi ý tên bảng và cột."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .lexer import QIDENT, WORD, Token, code_tokens
from .splitter import identifier


@dataclass(frozen=True)
class TableRef:
    owner: str | None
    name: str
    alias: str | None


_TABLE_NEXT = {"FROM", "JOIN", "UPDATE", "INTO", "USING"}
_CLAUSE = {
    "SELECT", "WHERE", "GROUP", "ORDER", "CONNECT", "START", "HAVING", "UNION",
    "MINUS", "INTERSECT", "SET", "ON", "VALUES", "RETURNING", "FOR", "WHEN",
    "LOOP", "BULK", "FETCH", "OFFSET",
}
_NOT_ALIAS = _TABLE_NEXT | _CLAUSE | {
    "LEFT", "RIGHT", "FULL", "INNER", "OUTER", "CROSS", "NATURAL", "PARTITION",
    "SAMPLE", "PIVOT", "UNPIVOT", "BEGIN", "END", "THEN", "ELSE", "IF", "LOG",
}


def table_refs(text: str) -> list[TableRef]:
    """Các bảng xuất hiện trong câu lệnh, kèm bí danh."""
    tokens = code_tokens(text)
    refs: list[TableRef] = []
    from_list = [False]     # theo từng mức ngoặc: có đang ở danh sách FROM không
    expecting = False
    index = 0
    while index < len(tokens):
        token = tokens[index]
        word = token.upper if token.kind == WORD else ""
        if token.text == "(":
            from_list.append(False)
            expecting = False
        elif token.text == ")":
            if len(from_list) > 1:
                from_list.pop()
        elif token.text == ";":
            from_list, expecting = [False], False
        elif token.text == "," and from_list[-1]:
            expecting = True
        elif word == "UPDATE" and index and tokens[index - 1].upper == "FOR":
            pass  # SELECT ... FOR UPDATE [OF ...]
        elif word in _TABLE_NEXT:
            from_list[-1] = word in ("FROM", "JOIN")
            expecting = True
        elif word in _CLAUSE:
            from_list[-1] = expecting = False
        elif expecting and token.kind in (WORD, QIDENT):
            ref, index = _table(tokens, index)
            refs.append(ref)
            expecting = False
            continue
        index += 1
    return refs


def _table(tokens: list[Token], index: int) -> tuple[TableRef, int]:
    parts = [identifier(tokens[index])]
    index += 1
    while index + 1 < len(tokens) and tokens[index].text == "." and tokens[index + 1].kind in (WORD, QIDENT):
        parts.append(identifier(tokens[index + 1]))
        index += 2
    if index + 1 < len(tokens) and tokens[index].text == "@":
        index += 2  # bỏ tên dblink
    if index < len(tokens) and tokens[index].kind == WORD and tokens[index].upper == "AS":
        index += 1
    alias = None
    if index < len(tokens):
        token = tokens[index]
        if token.kind == QIDENT or (token.kind == WORD and token.upper not in _NOT_ALIAS):
            alias = identifier(token)
            index += 1
    owner = parts[-2] if len(parts) > 1 else None
    return TableRef(owner, parts[-1], alias), index


_BEFORE_CURSOR = re.compile(r"((?:[^\W\d][\w$#]*\s*\.\s*)*)([^\W\d][\w$#]*)?$")


def word_before(text: str, offset: int) -> tuple[list[str], str]:
    """(các phần đứng trước dấu chấm, phần đang gõ dở), đều viết hoa."""
    line_start = text.rfind("\n", 0, offset) + 1
    match = _BEFORE_CURSOR.search(text[line_start:offset])
    qualifiers = [part.strip().upper() for part in (match[1] or "").split(".") if part.strip()]
    return qualifiers, (match[2] or "").upper()


def resolve_qualifier(name: str, refs: list[TableRef]) -> TableRef | None:
    """Tìm bảng ứng với bí danh hoặc tên đứng trước dấu chấm."""
    for ref in refs:
        if ref.alias == name:
            return ref
    for ref in refs:
        if ref.name == name:
            return ref
    return None
