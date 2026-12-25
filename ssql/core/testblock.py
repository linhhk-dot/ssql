"""Sinh khối PL/SQL chạy thử từ danh sách tham số của thủ tục/hàm."""

from __future__ import annotations

from dataclasses import dataclass

# Kiểu trong ALL_ARGUMENTS -> kiểu bind của cửa sổ Test
_BIND_TYPES = {
    "VARCHAR2": "VARCHAR2", "VARCHAR": "VARCHAR2", "CHAR": "VARCHAR2",
    "NVARCHAR2": "VARCHAR2", "NCHAR": "VARCHAR2", "LONG": "VARCHAR2", "ROWID": "VARCHAR2",
    "NUMBER": "NUMBER", "INTEGER": "NUMBER", "FLOAT": "NUMBER", "BINARY_INTEGER": "NUMBER",
    "PLS_INTEGER": "NUMBER", "BINARY_DOUBLE": "NUMBER", "BINARY_FLOAT": "NUMBER",
    "DATE": "DATE", "TIMESTAMP": "DATE",
    "CLOB": "CLOB", "NCLOB": "CLOB", "REF CURSOR": "CURSOR",
}


@dataclass(frozen=True)
class Argument:
    name: str | None    # None: giá trị trả về của hàm
    data_type: str
    direction: str      # IN, OUT, IN/OUT
    type_name: str = ""  # kiểu do người dùng định nghĩa, dạng OWNER.PKG.TYPE
    has_default: bool = False


@dataclass(frozen=True)
class TestBind:
    name: str
    type: str
    is_input: bool


def build_test_block(target: str, arguments: list[Argument]) -> tuple[str, list[TestBind]]:
    """Trả về (khối PL/SQL, các biến bind).

    Tham số kiểu record, bảng PL/SQL hoặc BOOLEAN không bind được nên được
    khai báo thành biến cục bộ để người dùng tự gán.
    """
    declares: list[str] = []
    before: list[str] = []
    calls: list[str] = []
    binds: list[TestBind] = []
    result = ""

    for argument in arguments:
        name = (argument.name or "RESULT").lower()
        base = argument.data_type.split("(")[0].strip().upper()
        is_input = argument.name is not None and "IN" in argument.direction
        bind_type = _BIND_TYPES.get(base)
        if bind_type:
            binds.append(TestBind(name.upper(), bind_type, is_input))
            value = f":{name}"
        else:
            value = f"l_{name}"[:30]
            local_type = argument.type_name.lower() or base.lower().replace("pl/sql ", "")
            declares.append(f"  {value} {local_type};")
            if is_input:
                before.append(f"  -- {value} := ...;")
        if argument.name is None:
            result = f"{value} := "
        else:
            calls.append(f"{name} => {value}")

    lines = []
    if declares:
        lines += ["DECLARE", *declares]
    lines.append("BEGIN")
    lines += before
    if not calls:
        lines.append(f"  {result}{target};")
    else:
        pad = " " * (len(result) + len(target) + 3)
        lines.append(f"  {result}{target}(" + f",\n{pad}".join(calls) + ");")
    lines.append("END;")
    return "\n".join(lines) + "\n", binds
