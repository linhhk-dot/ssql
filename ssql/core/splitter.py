"""Tách một đoạn văn bản thành từng câu lệnh SQL / khối PL/SQL.

Quy tắc:
* Câu SQL kết thúc ở ``;`` hoặc ở dòng chỉ có ``/``.
* Khối PL/SQL (DECLARE/BEGIN, CREATE PACKAGE/PROCEDURE/...) kết thúc ở ``;``
  của END ngoài cùng, hoặc ở dòng chỉ có ``/``.
* Lệnh riêng của SQL*Plus (SET DEFINE, PROMPT...) chiếm trọn một dòng.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .lexer import OP, QIDENT, WORD, Token, code_tokens, line_of

QUERY, DML, DDL, PLSQL, TCL, SQLPLUS, SESSION, OTHER = (
    "query", "dml", "ddl", "plsql", "tcl", "sqlplus", "session", "other",
)

_KIND = {
    "SELECT": QUERY, "WITH": QUERY,
    "INSERT": DML, "UPDATE": DML, "DELETE": DML, "MERGE": DML,
    "CREATE": DDL, "ALTER": DDL, "DROP": DDL, "TRUNCATE": DDL, "RENAME": DDL,
    "COMMENT": DDL, "GRANT": DDL, "REVOKE": DDL, "ANALYZE": DDL, "PURGE": DDL,
    "FLASHBACK": DDL, "AUDIT": DDL, "NOAUDIT": DDL,
    "COMMIT": TCL, "ROLLBACK": TCL, "SAVEPOINT": TCL,
    "DECLARE": PLSQL, "BEGIN": PLSQL, "CALL": PLSQL,
}
_UNIT_TYPES = {"FUNCTION", "PROCEDURE", "PACKAGE", "TRIGGER", "TYPE"}
_CREATE_NOISE = {"OR", "REPLACE", "EDITIONABLE", "NONEDITIONABLE", "FORCE"}
_SQLPLUS = {
    "PROMPT", "SPOOL", "WHENEVER", "DEFINE", "UNDEFINE", "COLUMN", "COL",
    "SHOW", "PAUSE", "ACCEPT", "TTITLE", "BTITLE", "CLEAR", "EXIT", "QUIT",
    "REM", "REMARK", "VARIABLE", "VAR", "DESC", "DESCRIBE", "CONNECT", "CONN", "DISCONNECT", "DISC", "HOST", "PRINT",
    "START", "STORE", "TIMING", "RUN",
}
_SQL_SET = {"ROLE", "TRANSACTION", "CONSTRAINT", "CONSTRAINTS"}


@dataclass(frozen=True)
class Statement:
    text: str       # nội dung gửi cho Oracle (không có ; cuối với câu SQL)
    start: int      # vị trí bắt đầu trong văn bản gốc
    end: int        # vị trí ngay sau `text`
    span_end: int   # vị trí ngay sau dấu kết thúc (; hoặc /)
    kind: str
    line: int       # dòng bắt đầu, đếm từ 0
    shift: int = 0  # vị trí trong văn bản gốc = start + shift + vị trí trong `text`; khác 0 khi EXEC được viết lại

    @property
    def is_create_unit(self) -> bool:
        return self.kind == DDL and _is_unit_create(code_tokens(self.text), 0)


def split(text: str) -> list[Statement]:
    tokens = code_tokens(text)
    statements: list[Statement] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token.text == ";" or _is_slash_line(text, token):
            index += 1
            continue
        if _is_sqlplus(text, tokens, index):
            statement, index = _take_sqlplus_line(text, tokens, index)
            if index and tokens[index - 1].end > statement.span_end:
                # Dấu nháy lẻ trong PROMPT/REM nuốt cả các dòng sau: tách lại từ dòng kế.
                tokens = _tokens_from(text, statement.span_end)
                index = 0
        elif token.kind == WORD and token.upper in ("EXEC", "EXECUTE"):
            statement, index = _take_exec(text, tokens, index)
        else:
            statement, index = _take_statement(text, tokens, index)
        statements.append(statement)
    return statements


def statement_at(text: str, offset: int) -> Statement | None:
    """Câu lệnh tại con trỏ.

    Con trỏ nằm sau dấu ``;`` trên cùng dòng vẫn tính là câu vừa kết thúc;
    nằm ở khoảng trống giữa hai câu thì lấy câu phía sau.
    """
    statements = split(text)
    previous = None
    for statement in statements:
        if statement.start <= offset <= statement.span_end:
            return statement
        if statement.start > offset:
            if previous and "\n" not in text[previous.span_end : offset]:
                return previous
            return statement
        previous = statement
    return previous


def _is_slash_line(text: str, token: Token) -> bool:
    if token.text != "/":
        return False
    line_start = text.rfind("\n", 0, token.start) + 1
    line_end = text.find("\n", token.end)
    return text[line_start : None if line_end < 0 else line_end].strip() == "/"


def _tokens_from(text: str, offset: int) -> list[Token]:
    return [
        Token(t.kind, t.start + offset, t.end + offset, t.text)
        for t in code_tokens(text[offset:])
    ]


def _word(tokens: list[Token], index: int) -> str:
    """Từ khóa viết hoa tại index, hoặc chuỗi rỗng."""
    if 0 <= index < len(tokens) and tokens[index].kind == WORD:
        return tokens[index].upper
    return ""


def _is_unit_create(tokens: list[Token], index: int) -> bool:
    if _word(tokens, index) != "CREATE":
        return False
    index += 1
    while _word(tokens, index) in _CREATE_NOISE:
        index += 1
    return _word(tokens, index) in _UNIT_TYPES


def _is_sqlplus(text: str, tokens: list[Token], index: int) -> bool:
    word = _word(tokens, index)
    if word == "SET":
        return _word(tokens, index + 1) not in _SQL_SET
    if word in _SQLPLUS:
        return True
    return tokens[index].text in ("@", "!")


def _line_end(text: str, offset: int) -> int:
    newline = text.find("\n", offset)
    return len(text) if newline < 0 else newline


def _skip_to(tokens: list[Token], index: int, offset: int) -> int:
    while index < len(tokens) and tokens[index].start < offset:
        index += 1
    return index


def _take_sqlplus_line(text, tokens, index):
    start = tokens[index].start
    end = _line_end(text, start)
    body = text[start:end].rstrip()
    statement = Statement(
        body.rstrip("; \t"), start, start + len(body), end, SQLPLUS, line_of(text, start)
    )
    return statement, _skip_to(tokens, index, end)


def _take_exec(text, tokens, index):
    """EXEC goi_ham(...) được bọc thành BEGIN goi_ham(...); END;"""
    start = tokens[index].start
    end = _line_end(text, start)
    rest = text[tokens[index].end : end]
    body = rest.strip().rstrip(";").rstrip()
    first = tokens[index].end + len(rest) - len(rest.lstrip())      # chỗ lời gọi bắt đầu trong văn bản gốc
    statement = Statement(
        f"BEGIN {body}; END;", start, start + len(text[start:end].rstrip()), end,
        PLSQL, line_of(text, start), first - start - len("BEGIN "),
    )
    return statement, _skip_to(tokens, index, end)


def _take_statement(text, tokens, index):
    first = index
    start = tokens[index].start
    word = _word(tokens, index)
    is_unit = _is_unit_create(tokens, index)
    is_block = word in ("DECLARE", "BEGIN") or tokens[index].text == "<<"
    # CREATE JAVA SOURCE và WITH FUNCTION chỉ kết thúc bằng dòng "/".
    only_slash = (
        word == "CREATE"
        and "JAVA" in {_word(tokens, i) for i in range(index + 1, index + 6)}
    ) or (word == "WITH" and _word(tokens, index + 1) in ("FUNCTION", "PROCEDURE"))
    tracker = _BlockTracker() if is_unit or is_block else None

    end = span_end = None
    while index < len(tokens):
        token = tokens[index]
        if index > first and _is_slash_line(text, token):
            end, span_end = tokens[index - 1].end, token.end
            index += 1
            break
        if tracker:
            index = tracker.feed(tokens, index)
            if tracker.finished:
                end = span_end = tokens[index - 1].end
                if index < len(tokens) and _is_slash_line(text, tokens[index]):
                    span_end = tokens[index].end
                    index += 1
                break
            continue
        index += 1
        if token.text == ";" and not only_slash:
            end, span_end = tokens[index - 2].end, token.end
            break
    if end is None:
        end = span_end = tokens[index - 1].end

    if is_unit:
        kind = DDL
    elif is_block:
        kind = PLSQL
    elif tokens[first].text == "(":
        kind = QUERY
    elif word == "ALTER" and _word(tokens, first + 1) == "SESSION":
        kind = SESSION  # không commit và không đổi dữ liệu
    else:
        kind = _KIND.get(word, OTHER)
    return Statement(text[start:end], start, end, span_end, kind, line_of(text, start)), index


class _BlockTracker:
    """Theo dõi độ lồng BEGIN/END để biết khối PL/SQL kết thúc ở đâu.

    Ngăn xếp chứa: SCOPE (phần khai báo đang chờ BEGIN), UNIT (thân package
    hoặc type, có thể không có BEGIN), BLOCK (trong BEGIN...END) và CASE.
    """

    def __init__(self) -> None:
        self.stack: list[str] = []
        self.finished = False
        self._routine = False   # vừa gặp PROCEDURE/FUNCTION, chờ IS/AS
        self._unit = False      # vừa gặp PACKAGE / TYPE BODY, chờ IS/AS
        self._parens = 0

    def feed(self, tokens: list[Token], index: int) -> int:
        """Xử lý token tại index, trả về index kế tiếp."""
        token = tokens[index]
        previous = tokens[index - 1] if index else None
        following = index + 1

        if token.kind == OP:
            if token.text == "(":
                self._parens += 1
            elif token.text == ")":
                self._parens = max(0, self._parens - 1)
            elif token.text == ";":
                self._parens = 0
                self._routine = self._unit = False
                self.finished = not self.stack
            return following
        # a.end, :begin, $end không phải từ khóa
        glued = previous and previous.end == token.start and previous.text in (".", ":", "$", "%")
        if token.kind != WORD or glued:
            return following

        word = token.upper
        if word == "DECLARE":
            self.stack.append("SCOPE")
        elif word == "BEGIN":
            if self.stack and self.stack[-1] in ("SCOPE", "UNIT"):
                self.stack[-1] = "BLOCK"
            else:
                self.stack.append("BLOCK")
        elif word == "CASE":
            self.stack.append("CASE")
        elif word == "END":
            following = self._end(tokens, index)
        elif word in ("PROCEDURE", "FUNCTION"):
            self._routine = not self.stack or self.stack[-1] in ("SCOPE", "UNIT")
        elif word == "PACKAGE":
            self._unit = not self.stack
        elif word == "TYPE" and not self.stack:
            self._unit = _word(tokens, index + 1) == "BODY"
        elif word == "COMPOUND" and _word(tokens, index + 1) == "TRIGGER":
            self.stack.append("UNIT")
            following = index + 2
        elif word in ("IS", "AS") and not self._parens:
            self._open_scope(tokens, index)
        return following

    def _open_scope(self, tokens: list[Token], index: int) -> None:
        if self._unit:
            self.stack.append("UNIT")
        elif self._routine:
            if _word(tokens, index + 1) not in ("LANGUAGE", "EXTERNAL"):
                self.stack.append("SCOPE")
        elif self.stack and _word(tokens, index - 1) in ("STATEMENT", "ROW"):
            self.stack.append("SCOPE")  # compound trigger: BEFORE STATEMENT IS
        self._unit = self._routine = False

    def _end(self, tokens: list[Token], index: int) -> int:
        following = _word(tokens, index + 1)
        if following in ("IF", "LOOP"):
            return index + 2
        if self.stack:
            self.stack.pop()
        return index + 2 if following == "CASE" else index + 1


def is_harmless(statement: Statement) -> bool:
    """Chạy được trên kết nối chỉ đọc: không đổi dữ liệu và cũng không khóa dòng nào."""
    if statement.kind == QUERY:
        words = [token.upper for token in code_tokens(statement.text) if token.kind == WORD]
        return ("FOR", "UPDATE") not in zip(words, words[1:], strict=False)
    return statement.kind in (SQLPLUS, SESSION, TCL)


def define_off(statements: list[Statement]) -> bool:
    """Đoạn lệnh có SET DEFINE OFF hay không."""
    pattern = re.compile(r"set\s+def(ine)?\s+off", re.I)
    return any(s.kind == SQLPLUS and pattern.match(s.text) for s in statements)


@dataclass(frozen=True)
class UnitHeader:
    """Phần đầu của một câu CREATE PACKAGE/PROCEDURE/..."""

    type: str               # 'PACKAGE BODY', 'TRIGGER'...
    owner: str | None
    name: str
    type_offset: int        # vị trí từ khóa loại đối tượng: dòng 1 trong ALL_SOURCE
    name_offset: int
    body_offset: int | None  # vị trí DECLARE/BEGIN của trigger


def identifier(token: Token) -> str:
    return token.text.strip('"') if token.kind == QIDENT else token.upper


def parse_unit(text: str) -> UnitHeader | None:
    tokens = code_tokens(text)
    index = 0
    if _word(tokens, 0) == "CREATE":
        index = 1
        while _word(tokens, index) in _CREATE_NOISE:
            index += 1
    unit_type = _word(tokens, index)
    if unit_type not in _UNIT_TYPES:
        return None
    type_offset = tokens[index].start
    index += 1
    if unit_type in ("PACKAGE", "TYPE") and _word(tokens, index) == "BODY":
        unit_type += " BODY"
        index += 1
    if index >= len(tokens) or tokens[index].kind not in (WORD, QIDENT):
        return None
    name_offset = tokens[index].start
    owner, name = None, identifier(tokens[index])
    if index + 2 < len(tokens) and tokens[index + 1].text == ".":
        owner, name = name, identifier(tokens[index + 2])
        index += 2
    body_offset = None
    if unit_type == "TRIGGER":
        for token in tokens[index + 1 :]:
            if token.kind == WORD and token.upper in ("DECLARE", "BEGIN", "COMPOUND"):
                body_offset = token.start
                break
    return UnitHeader(unit_type, owner, name, type_offset, name_offset, body_offset)
