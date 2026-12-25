from ssql.core.errors import block_errors, char_offset, hint_for, is_connection_lost, map_compile_errors


def rows(*items):
    return [(line, col, text, "ERROR") for line, col, text in items]


def test_unit_on_same_line_as_create():
    source = "create or replace package body p is\n  x numbr;\nend;"
    error, = map_compile_errors(source, 0, 0, rows((2, 5, "PLS-00201: identifier 'NUMBR' must be declared")))
    assert (error.line, error.column) == (1, 4)


def test_first_line_adds_create_prefix():
    source = "create or replace procedure p(a numbr) is begin null; end;"
    column = source.index("numbr") - source.index("procedure") + 1
    error, = map_compile_errors(source, 0, 0, rows((1, column, "PLS-00201")))
    assert error.column == source.index("numbr")


def test_unit_after_other_text_and_split_create():
    source = "create or replace\npackage body p is\n  x numbr;\nend;"
    error, = map_compile_errors(source, 10, 0, rows((2, 5, "PLS-00201")))
    assert error.line == 12


def test_trigger_lines_count_from_body():
    source = "create or replace trigger t\nbefore insert on x\nfor each row\nbegin\n  loi;\nend;"
    error, = map_compile_errors(source, 0, 0, rows((2, 3, "PLS-00201")))
    assert (error.line, error.column) == (4, 2)


def test_ignored_lines_and_warnings():
    data = rows((3, 1, "PL/SQL: SQL Statement ignored"), (3, 9, "PL/SQL: ORA-00942: table or view does not exist"))
    data.append((4, 1, "PLW-06002: Unreachable code", "WARNING"))
    errors = map_compile_errors("procedure p is", 0, 0, data)
    assert [(e.message[:17], e.is_warning) for e in errors] == [("PL/SQL: ORA-00942", False), ("PLW-06002: Unreac", True)]
    only_noise = map_compile_errors("procedure p is", 0, 0, rows((3, 1, "PL/SQL: Statement ignored")))
    assert len(only_noise) == 1


def test_block_errors():
    message = (
        "ORA-06550: line 3, column 5:\nPLS-00201: identifier 'ABC' must be declared\n"
        "ORA-06550: line 3, column 5:\nPL/SQL: Statement ignored"
    )
    error, = block_errors(message, 7)
    assert (error.line, error.column, error.message) == (9, 4, "PLS-00201: identifier 'ABC' must be declared")


def test_runtime_stack():
    message = 'ORA-01403: no data found\nORA-06512: at "APPS.XX", line 20\nORA-06512: at line 4'
    error, = block_errors(message, 0)
    assert (error.line, error.message) == (3, "ORA-01403: no data found")
    assert block_errors("ORA-00942: table or view does not exist", 0) == []


def test_hints():
    assert "Instant Client" in hint_for("DPY-3010: connections to this database server version are not supported")
    assert "VPN" in hint_for("DPY-6005: cannot connect to database\n[Errno 113]")
    assert "cấp quyền" in hint_for("ORA-00942: x") and hint_for("ORA-01722: invalid number") == ""
    assert is_connection_lost("DPY-4011: the database or network closed the connection")
    assert not is_connection_lost("ORA-00942: x")


def test_offset_counts_bytes():
    sql = "select 'Đã gửi' x, khong_co from dual"
    at = sql.index("khong_co")
    assert char_offset("select a from b", 7) == 7
    assert char_offset(sql, len(sql[:at].encode())) == at
    assert char_offset(sql, at) == at       # database một byte mỗi ký tự


def test_instant_client_network_errors_have_hints():
    for code in ("ORA-12170", "ORA-12535", "ORA-12543", "ORA-12545"):
        assert "VPN" in hint_for(f"{code}: TNS: x")


def test_offsets_and_positions_go_both_ways():
    from ssql.core.lexer import line_col, offset_of

    text = "ab\n\ncđe\n"
    for offset in range(len(text) + 1):
        assert offset_of(text, *line_col(text, offset)) == offset
    assert offset_of(text, 0, 99) == 2 and offset_of(text, 99, 0) == len(text)


def test_positions_in_a_rewritten_exec():
    from ssql.core.errors import CompileError, on_screen
    from ssql.core.lexer import line_col
    from ssql.core.splitter import split

    source = "prompt a\nexec  pkg.sai(1);"
    statement = split(source)[1]
    inside = statement.text.index("sai")
    item, = on_screen([CompileError(0, inside, "x")], statement, lambda offset: line_col(source, offset))
    assert (item.line, item.column) == (1, 10)
