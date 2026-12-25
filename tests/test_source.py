from ssql.core.source import template, to_create
from ssql.core.splitter import parse_unit, split


def test_own_object():
    assert to_create("PACKAGE p AS\nEND;\n\n", "APPS", "APPS") == "CREATE OR REPLACE PACKAGE p AS\nEND;\n"


def test_other_schema_gets_owner():
    text = to_create("PACKAGE BODY p AS\nEND;", "XX", "APPS")
    assert text.startswith("CREATE OR REPLACE PACKAGE BODY XX.p AS")
    assert parse_unit(text).owner == "XX"
    assert to_create('PROCEDURE "XX".p IS BEGIN NULL; END;', "XX", "APPS").count("XX") == 1


def test_templates_are_single_units():
    for kind in ("PACKAGE", "PACKAGE BODY", "PROCEDURE", "FUNCTION", "TRIGGER"):
        statement, = split(template(kind, "xx_moi"))
        header = parse_unit(statement.text)
        assert (header.type, header.name) == (kind, "XX_MOI")
