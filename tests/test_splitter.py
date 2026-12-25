import pytest

from ssql.core.splitter import (
    DDL, DML, PLSQL, QUERY, SQLPLUS, TCL, define_off, is_harmless, parse_unit, split, statement_at,
)


def texts(sql):
    return [s.text for s in split(sql)]


def test_simple_statements():
    sql = "select 1 from dual;\n\nupdate t set a = 1;\ncommit;"
    assert texts(sql) == ["select 1 from dual", "update t set a = 1", "commit"]
    assert [s.kind for s in split(sql)] == [QUERY, DML, TCL]
    assert [s.line for s in split(sql)] == [0, 2, 3]


def test_no_terminator_and_empty():
    assert texts("select 1 from dual") == ["select 1 from dual"]
    assert texts("  \n -- chỉ có chú thích\n") == []
    assert texts(";;\n/\n") == []


@pytest.mark.parametrize("literal", ["'a;b'", "'it''s;'", "q'[a;'b]'", "nq'!x;y!'", '"cot;1"', "/* ; */ 1", "1 -- ;\n"])
def test_semicolon_inside_literals(literal):
    sql = f"select {literal} from dual"
    assert texts(sql + "; select 2 from dual") == [sql, "select 2 from dual"]


def test_division_is_not_a_terminator():
    assert texts("select a / b from t;") == ["select a / b from t"]


def test_slash_terminates_sql():
    assert texts("select 1 from dual\n/\nselect 2 from dual\n/") == ["select 1 from dual", "select 2 from dual"]


def test_anonymous_block_keeps_final_semicolon():
    block = "begin\n  if a then b; end if;\n  for i in 1..2 loop null; end loop;\n  x := case when y then 1 else 2 end;\n  case z when 1 then null; end case;\nend;"
    assert texts(block + "\nselect 1 from dual;") == [block, "select 1 from dual"]
    assert split(block)[0].kind == PLSQL


def test_declare_with_nested_routines():
    block = (
        "declare\n  procedure p(a number);\n  procedure p(a number) is x number; begin null; end p;\n"
        "  function f return number as begin return 1; end;\n  cursor c is select 1 from dual;\n"
        "begin\n  p(1);\n  begin null; exception when others then null; end;\nend;"
    )
    assert texts(block + "\n/\nselect 1 from dual;") == [block, "select 1 from dual"]


PACKAGE_SPEC = (
    "create or replace package apps.xx_pkg as\n  type t_rec is record (a number);\n"
    "  type t_tab is table of t_rec index by binary_integer;\n  procedure p(a number default 1);\n"
    "  function f return varchar2;\nend xx_pkg;"
)
PACKAGE_BODY = (
    "create or replace package body xx_pkg is\n  g number;\n  procedure p(a number) is\n    cursor c is select 1 from dual;\n"
    "  begin\n    for r in c loop null; end loop;\n  end p;\n"
    "  function f return varchar2 is\n    procedure inner_p is begin null; end;\n  begin\n    return case when g = 1 then 'x' end;\n  end;\n"
    "begin\n  g := 1;\nend xx_pkg;"
)


def test_package_spec_and_body_without_slash():
    assert texts(PACKAGE_SPEC + "\n" + PACKAGE_BODY) == [PACKAGE_SPEC, PACKAGE_BODY]


def test_package_with_slashes():
    statements = split(PACKAGE_SPEC + "\n/\n" + PACKAGE_BODY + "\n/\n")
    assert [s.text for s in statements] == [PACKAGE_SPEC, PACKAGE_BODY]
    assert all(s.kind == DDL and s.is_create_unit for s in statements)


def test_package_body_without_init_block():
    body = "create package body p as\n  procedure a is begin null; end;\nend;"
    assert texts(body + " select 1 from dual;") == [body, "select 1 from dual"]


def test_standalone_units():
    function = "create or replace function f(a in number) return number deterministic is\n  b number;\nbegin\n  return a;\nend;"
    java = "create function j return number as language java name 'A.b() return int';"
    type_spec = "create or replace type t as object (a number, member function f return number);"
    type_body = "create type body t as\n  member function f return number is begin return 1; end;\nend;"
    trigger = "create or replace trigger trg before insert on t for each row when (new.a is null)\ndeclare\n  x number;\nbegin\n  :new.a := 1;\nend;"
    source = "\n".join([function, java, type_spec, type_body, trigger])
    assert texts(source) == [function, java, type_spec, type_body, trigger]


def test_compound_trigger():
    trigger = (
        "create or replace trigger trg for insert on t compound trigger\n  g number;\n"
        "  before statement is begin null; end before statement;\n"
        "  after each row is x number; begin null; end after each row;\nend trg;"
    )
    assert texts(trigger + "\nselect 1 from dual;") == [trigger, "select 1 from dual"]


def test_members_and_directives_are_not_keywords():
    block = "begin\n  r.begin := :end;\n  $if $$x $then null; $end\nend;"
    assert texts(block + "\ncommit;") == [block, "commit"]


def test_unfinished_block_runs_to_slash_or_end():
    assert texts("begin\n  null;\n/\nselect 1 from dual;") == ["begin\n  null;", "select 1 from dual"]
    assert texts("begin\n  null;") == ["begin\n  null;"]


def test_with_function_needs_slash():
    sql = "with function f return number is begin return 1; end;\nselect f from dual"
    assert texts(sql + "\n/\ncommit;") == [sql, "commit"]


def test_sqlplus_and_exec():
    statements = split("set define off\nprompt it's here\nexec pkg.p('a;b');\nset role none;\nselect 1 from dual;")
    assert [s.kind for s in statements] == [SQLPLUS, SQLPLUS, PLSQL, "other", QUERY]
    assert statements[2].text == "BEGIN pkg.p('a;b'); END;"
    assert define_off(statements)
    assert not define_off(split("select 'set define off' from dual"))


def test_alter_session_is_not_ddl():
    assert [s.kind for s in split("alter session set nls_language = 'AMERICAN'; alter table t add (a number);")] == ["session", DDL]


def test_statement_at_cursor():
    sql = "select 1 from dual;  -- xong\n\n-- câu hai\nselect 2\nfrom dual;\n\n"
    at = lambda needle, extra=0: statement_at(sql, sql.index(needle) + extra).text
    assert at("select 1") == "select 1 from dual"
    assert at("-- xong", 3) == "select 1 from dual"
    assert at("-- câu hai") == "select 2\nfrom dual"
    assert statement_at(sql, len(sql)).text == "select 2\nfrom dual"
    assert statement_at("", 0) is None


def test_parse_unit():
    header = parse_unit('create or replace editionable package body Apps."Xx_Pkg" is')
    assert (header.type, header.owner, header.name) == ("PACKAGE BODY", "APPS", "Xx_Pkg")
    trigger = "create trigger t1\nbefore insert on x\nbegin null; end;"
    assert parse_unit(trigger).body_offset == trigger.index("begin")
    assert parse_unit("select 1 from dual") is None


def test_large_package_is_fast():
    import time

    body = "create package body big is\n" + "  procedure p is begin if a = 'x' then null; end if; end;\n" * 20000 + "end;"
    started = time.perf_counter()
    assert len(split(body)) == 1
    assert time.perf_counter() - started < 5


@pytest.mark.parametrize("sql, harmless", [
    ("select * from t", True), ("select 'for update' from t -- for update", True), ('select "FOR" update from t', True),
    ("select * from t for update", False), ("select * from t for\n/* x */ update skip locked", False),
    ("with a as (select 1 from t for update) select * from a", False), ("set role none", False),
    ("alter session set current_schema = ONT", True), ("commit", True), ("rollback to a", True), ("prompt xin chào", True),
    ("insert into t select * from x", False), ("call p()", False), ("exec p", False), ("explain plan for select 1 from t", False),
    ("comment on table t is 'x'", False), ("alter system switch logfile", False), ("truncate table t", False),
])
def test_what_a_read_only_connection_may_run(sql, harmless):
    statement, = split(sql)
    assert is_harmless(statement) == harmless


def test_sqlplus_lines_found_in_ebs_scripts():
    lines = ["SET VERIFY OFF", "WHENEVER SQLERROR EXIT FAILURE ROLLBACK;", "WHENEVER OSERROR EXIT FAILURE ROLLBACK;", "CONNECT &1/&2@&3",
             "REM $Header: xx.sql 1.0 $", "define x = 1", "undefine x", "column a format a10", "col b new_value c", "accept y prompt 'y? '",
             "var r refcursor", "variable n number", "print r", "spool x.log", "spool off", "@@con.sql a b", "@/tmp/x.sql", "start x.sql",
             "host ls", "! ls", "timing start", "show errors", "desc emp", "describe emp", "ttitle off", "pause", "clear screen", "exit"]
    statements = split("\n".join(lines) + "\nselect 1 from dual;")
    assert [s.kind for s in statements] == [SQLPLUS] * len(lines) + [QUERY]
    assert [s.text for s in statements[:4]] == [line.rstrip(";") for line in lines[:4]]


def test_words_that_only_look_like_sqlplus():
    """Các từ này đứng đầu dòng nhưng ở giữa một câu SQL."""
    sql = "select a,\n  start_date,\n  col,\nhost,\nprint,\nstart\nfrom t\nconnect by prior a = b\nstart with c = 1;"
    assert texts(sql) == [sql[:-1]]


def test_query_in_parentheses_and_unfinished_units():
    statement, = split("(select 1 from dual) union all (select 2 from dual);")
    assert statement.kind == QUERY and statement.text.endswith("dual)")
    from ssql.core.splitter import parse_unit

    assert parse_unit("create or replace procedure") is None and parse_unit("create or replace package body 12") is None
