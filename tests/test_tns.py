import pytest

from ssql.core.tns import build_descriptor, candidate_files, parse_tnsnames, read_file, with_network_options

SAMPLE = """\ufeff# file của EBS
IFILE=/u01/khac/tnsnames.ora
UAT = (DESCRIPTION =
    (ADDRESS = (PROTOCOL = TCP)(HOST = uat.local)(PORT = 1531)) # cổng riêng
    (CONNECT_DATA = (SID = UAT))
  )

PROD.WORLD, PROD=
  (DESCRIPTION=(LOAD_BALANCE=on)
    (ADDRESS_LIST=(ADDRESS=(PROTOCOL=tcp)(HOST=db1)(PORT=1521))(ADDRESS=(PROTOCOL=tcp)(HOST=db2)(PORT=1522)))
    (CONNECT_DATA=(SERVER=dedicated)(SERVICE_NAME=prod.example)))
"""


def test_entries():
    uat, world, prod = parse_tnsnames(SAMPLE)
    assert (uat.alias, uat.host, uat.port, uat.sid, uat.service_name) == ("UAT", "uat.local", 1531, "UAT", "")
    assert uat.descriptor == "(DESCRIPTION=(ADDRESS=(PROTOCOL=TCP)(HOST=uat.local)(PORT=1531))(CONNECT_DATA=(SID=UAT)))"
    assert (world.alias, prod.alias) == ("PROD.WORLD", "PROD")
    assert world.descriptor == prod.descriptor and "db2" in prod.descriptor
    assert prod.summary == "db1:1521/prod.example"


def test_windows_newlines():
    assert [e.alias for e in parse_tnsnames(SAMPLE.replace("\n", "\r\n"))] == ["UAT", "PROD.WORLD", "PROD"]


def test_broken_entry_does_not_hide_the_others():
    content = "HONG = (DESCRIPTION=(ADDRESS=(HOST=x)\nTOT =\n (DESCRIPTION=(ADDRESS=(HOST=y)(PORT=1))(CONNECT_DATA=(SID=z)))\n"
    assert "TOT" in [e.alias for e in parse_tnsnames(content)]


def test_read_file_sorted_and_legacy_encoding(tmp_path):
    path = tmp_path / "tnsnames.ora"
    path.write_bytes(b"# ghi ch\xfa\nB=(DESCRIPTION=(HOST=b))\nA=(DESCRIPTION=(HOST=a))\n")
    assert [e.alias for e in read_file(path)] == ["A", "B"]


def test_build_descriptor():
    assert build_descriptor("h", 1521, sid="UAT").endswith("(CONNECT_DATA=(SID=UAT)))")
    assert "(SERVICE_NAME=svc)" in build_descriptor("h", 1521, service="svc")
    for bad in ({"service": "a", "sid": "b"}, {}, {"sid": "x)(y=1"}):
        with pytest.raises(ValueError):
            build_descriptor("h", 1521, **bad)
    with pytest.raises(ValueError):
        build_descriptor("", 1521, sid="a")


def test_descriptor_is_accepted_by_driver():
    oracledb = pytest.importorskip("oracledb")
    params = oracledb.ConnectParams()
    params.parse_connect_string(build_descriptor("uat.local", 1531, sid="UAT"))
    assert (params.host, params.port, params.sid) == ("uat.local", 1531, "UAT")
    params = oracledb.ConnectParams()
    params.parse_connect_string(parse_tnsnames(SAMPLE)[2].descriptor)
    assert "prod.example" in params.get_connect_string()


def test_network_options_are_added_once():
    from oracledb import ConnectParams

    descriptor = with_network_options(build_descriptor("h", 1521, sid="UAT"), connect_timeout=20, keep_alive=2)
    params = ConnectParams()
    params.parse_connect_string(descriptor)
    assert (params.tcp_connect_timeout, params.expire_time, params.sid) == (20, 2, "UAT")
    own = "(DESCRIPTION=(expire_time=9)(ADDRESS=(HOST=h)(PORT=1))(CONNECT_DATA=(SID=S)))"
    changed = with_network_options(own, connect_timeout=20, keep_alive=2)
    assert "(expire_time=9)" in changed and "EXPIRE_TIME=2" not in changed and "TRANSPORT_CONNECT_TIMEOUT=20" in changed


def test_app_folder_is_searched_first(tmp_path, monkeypatch):
    monkeypatch.setenv("TNS_ADMIN", str(tmp_path / "admin"))
    for name in ("own", "admin"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "tnsnames.ora").touch()
    found = candidate_files(tmp_path / "own")
    assert found[:2] == [tmp_path / "own" / "tnsnames.ora", tmp_path / "admin" / "tnsnames.ora"]


def test_included_files(tmp_path):
    """EBS đặt tên riêng của công ty vào file thứ hai, gọi bằng IFILE."""
    (tmp_path / "con").mkdir()
    main, second, third = tmp_path / "tnsnames.ora", tmp_path / "con" / "UAT_ifile.ora", tmp_path / "con" / "nua.ora"
    main.write_text("UAT=(DESCRIPTION=(HOST=a))\n ifile = con/UAT_ifile.ora  # riêng\nIFILE=/khong/co.ora\n# IFILE=con/nua.ora\n", "utf-8")
    second.write_text(f'uat=(DESCRIPTION=(HOST=khac))\nKHO=(DESCRIPTION=(HOST=b))\nIFILE="{third}"\nIFILE=../tnsnames.ora\n', "utf-8")
    assert [(e.alias, e.host) for e in read_file(main)] == [("KHO", "b"), ("UAT", "a")]
    third.write_text("BA=(DESCRIPTION=(HOST=c))", "utf-8")
    assert [e.alias for e in read_file(main)] == ["BA", "KHO", "UAT"]
    with pytest.raises(OSError):
        read_file(tmp_path / "khong_co.ora")


def test_spaces_inside_quotes_are_kept():
    text = 'S = (DESCRIPTION = (ADDRESS = (HOST = h)) (SECURITY = (SSL_SERVER_CERT_DN = "CN=db, O=Cong ty")))'
    assert '(SSL_SERVER_CERT_DN="CN=db, O=Cong ty")' in parse_tnsnames(text)[0].descriptor


def test_several_names_on_two_lines():
    entries = parse_tnsnames("rác\nUAT,\nUAT.WORLD = (DESCRIPTION=(ADDRESS=(HOST=h)(PORT=1521))(CONNECT_DATA=(SERVICE_NAME=s)))")
    assert [entry.alias for entry in entries] == ["UAT", "UAT.WORLD"]


def test_file_in_the_oracle_home(tmp_path, monkeypatch):
    from ssql.core.tns import candidate_files

    folder = tmp_path / "nha" / "network" / "admin"
    folder.mkdir(parents=True)
    (folder / "tnsnames.ora").write_text("", "utf-8")
    monkeypatch.setenv("ORACLE_HOME", str(tmp_path / "nha"))
    assert folder / "tnsnames.ora" in candidate_files(tmp_path)
