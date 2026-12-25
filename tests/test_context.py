from ssql.core.context import TableRef, resolve_qualifier, table_refs, word_before
from ssql.core.testblock import Argument, build_test_block


def names(sql):
    return [(r.owner, r.name, r.alias) for r in table_refs(sql)]


def test_from_list_and_joins():
    sql = "select h. from apps.oe_headers_all h, oe_lines_all l left join mtl_items as i on i.id = l.id where h.x = 1"
    assert names(sql) == [("APPS", "OE_HEADERS_ALL", "H"), (None, "OE_LINES_ALL", "L"), (None, "MTL_ITEMS", "I")]


def test_subquery_does_not_break_outer_list():
    sql = "select * from (select a, b from t1 x) v, t2 y where exists (select 1 from t3)"
    assert names(sql) == [(None, "T1", "X"), (None, "T2", "Y"), (None, "T3", None)]


def test_dml_and_for_update():
    assert names("update t1 a set a.x = 1") == [(None, "T1", "A")]
    assert names("insert into t1 (a) values (1)") == [(None, "T1", None)]
    assert names("merge into t1 a using t2 b on (a.id = b.id)") == [(None, "T1", "A"), (None, "T2", "B")]
    assert names("select 1 from t1@link a for update of x") == [(None, "T1", "A")]


def test_word_before():
    text = "select apps.pkg.pro"
    assert word_before(text, len(text)) == (["APPS", "PKG"], "PRO")
    assert word_before("where h.", 8) == (["H"], "")
    assert word_before("a = ", 4) == ([], "")


def test_resolve_prefers_alias():
    refs = [TableRef(None, "A", "B"), TableRef(None, "B", "C")]
    assert resolve_qualifier("B", refs) is refs[0]
    assert resolve_qualifier("X", refs) is None


def test_block_for_function():
    block, binds = build_test_block(
        "xx_pkg.f",
        [Argument(None, "NUMBER", "OUT"), Argument("P_ID", "NUMBER", "IN"), Argument("X_CUR", "REF CURSOR", "OUT")],
    )
    assert block == "BEGIN\n  :result := xx_pkg.f(p_id => :p_id,\n                      x_cur => :x_cur);\nEND;\n"
    assert [(b.name, b.type, b.is_input) for b in binds] == [
        ("RESULT", "NUMBER", False), ("P_ID", "NUMBER", True), ("X_CUR", "CURSOR", False)]


def test_block_with_record_and_no_arguments():
    block, binds = build_test_block("p", [Argument("P_REC", "PL/SQL RECORD", "IN", "APPS.XX.T_REC")])
    assert "l_p_rec apps.xx.t_rec;" in block and binds == []
    assert build_test_block("p", [])[0] == "BEGIN\n  p;\nEND;\n"
