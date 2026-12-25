from ssql.core.variables import Substituted, find_binds, find_substitutions, unique_names


def test_names_and_sticky():
    found = find_substitutions("select &&Owner..t, '&name' from &tab. where x = &1")
    assert unique_names(found) == ["OWNER", "NAME", "TAB", "1"]
    assert [item.sticky for item in found] == [True, False, False, False]


def test_comments_and_plain_ampersand_ignored():
    assert find_substitutions("select 'R & D' from dual -- &a\n/* &b */") == []


def test_replacement_consumes_one_dot():
    values = {"OWNER": "apps", "N": "5"}
    assert Substituted("&owner..t = &n and &khac", values).text == "apps.t = 5 and &khac"


def test_original_offset():
    text = "where a = &x and b = 1"
    result = Substituted(text, {"X": "12345678"})
    assert result.original_offset(0) == 0
    assert result.original_offset(result.text.index("456")) == text.index("&x")
    assert result.original_offset(result.text.index("b = 1")) == text.index("b = 1")


def test_binds():
    sql = "begin :Kq := f(:a, ':b', 'HH24:MI'); x := :a; -- :c\n end;"
    assert find_binds(sql) == ["KQ", "A"]
    assert find_binds("select :1 from dual") == ["1"]
