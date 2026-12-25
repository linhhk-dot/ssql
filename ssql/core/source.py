"""Chuyển mã nguồn trong ALL_SOURCE thành câu CREATE để sửa và biên dịch."""

from __future__ import annotations

import re

from .splitter import parse_unit

BROKEN = "\ufffd"       # dấu � mà driver đặt vào chỗ có byte hỏng khi đọc chữ từ database

# "Oracle SQL Reserved Words" trong SQL Language Reference: đặt làm tên thì phải có ngoặc kép.
_RESERVED = frozenset("""
ACCESS ADD ALL ALTER AND ANY AS ASC AUDIT BETWEEN BY CHAR CHECK CLUSTER COLUMN COLUMN_VALUE COMMENT COMPRESS CONNECT CREATE
CURRENT DATE DECIMAL DEFAULT DELETE DESC DISTINCT DROP ELSE EXCLUSIVE EXISTS FILE FLOAT FOR FROM GRANT GROUP HAVING IDENTIFIED
IMMEDIATE IN INCREMENT INDEX INITIAL INSERT INTEGER INTERSECT INTO IS LEVEL LIKE LOCK LONG MAXEXTENTS MINUS MLSLABEL MODE MODIFY
NESTED_TABLE_ID NOAUDIT NOCOMPRESS NOT NOWAIT NULL NUMBER OF OFFLINE ON ONLINE OPTION OR ORDER PCTFREE PRIOR PUBLIC RAW RENAME
RESOURCE REVOKE ROW ROWID ROWNUM ROWS SELECT SESSION SET SHARE SIZE SMALLINT START SUCCESSFUL SYNONYM SYSDATE TABLE THEN TO
TRIGGER UID UNION UNIQUE UPDATE USER VALIDATE VALUES VARCHAR VARCHAR2 VIEW WHENEVER WHERE WITH
""".split())


def quote_name(name: str) -> str:
    return name if re.fullmatch(r"[A-Z][A-Z0-9_$#]*", name) and name not in _RESERVED else f'"{name}"'


def typed_name(name: str) -> str:
    """Tên như người dùng tự gõ: chữ thường, chỉ thêm ngoặc kép khi Oracle bắt buộc."""
    quoted = quote_name(name)
    return quoted if quoted.startswith('"') else quoted.lower()


def typed_link(name: str) -> str:
    """Tên database link để gõ sau dấu @: có dấu chấm vẫn không cần ngoặc kép."""
    return name.lower() if re.fullmatch(r"[A-Z][A-Z0-9_$#.@]*", name) else f'"{name}"'


def to_create(source: str, owner: str, current_user: str) -> str:
    """Thêm CREATE OR REPLACE, và tên schema nếu đối tượng thuộc user khác."""
    source = source.rstrip("\n\0 ") + "\n"
    header = parse_unit(source)
    if header and header.owner is None and owner != current_user:
        source = f"{source[:header.name_offset]}{quote_name(owner)}.{source[header.name_offset:]}"
    return "CREATE OR REPLACE " + source.lstrip()


_TEMPLATES = {
    "PACKAGE": "CREATE OR REPLACE PACKAGE {name} AS\n\n  PROCEDURE main;\n\nEND {name};\n",
    "PACKAGE BODY": (
        "CREATE OR REPLACE PACKAGE BODY {name} AS\n\n  PROCEDURE main IS\n  BEGIN\n    NULL;\n  END main;\n\nEND {name};\n"
    ),
    "PROCEDURE": "CREATE OR REPLACE PROCEDURE {name} IS\nBEGIN\n  NULL;\nEND {name};\n",
    "FUNCTION": "CREATE OR REPLACE FUNCTION {name} RETURN VARCHAR2 IS\nBEGIN\n  RETURN NULL;\nEND {name};\n",
    "TRIGGER": (
        "CREATE OR REPLACE TRIGGER {name}\n  BEFORE INSERT ON ten_bang\n  FOR EACH ROW\nBEGIN\n  NULL;\nEND {name};\n"
    ),
}


def template(object_type: str, name: str) -> str:
    return _TEMPLATES[object_type].format(name=name)
