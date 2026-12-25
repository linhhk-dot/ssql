"""Các câu lệnh quản trị được dựng ra và cách viết số."""

import pytest

from ssql.core import admin, units
from ssql.core.admin import FileSpec
from ssql.core.splitter import DDL, split

GB, MB = 1024**3, 1024**2


@pytest.mark.parametrize("sql, wanted", [
    (admin.add_file("USERS", FileSpec("/u01/users02.dbf", 2048)),
     "alter tablespace USERS add datafile '/u01/users02.dbf' size 2G autoextend on next 100M maxsize unlimited"),
    (admin.add_file("TEMP", FileSpec("/u01/temp02.dbf", 500, True, 1024, 32767), temporary=True),
     "alter tablespace TEMP add tempfile '/u01/temp02.dbf' size 500M autoextend on next 1G maxsize 32767M"),
    (admin.add_file("Users Moi", FileSpec("", 100, False)), 'alter tablespace "Users Moi" add datafile size 100M autoextend off'),
    (admin.create_tablespace("KHO", FileSpec("+DATA", 1024)),
     "create tablespace KHO datafile '+DATA' size 1G autoextend on next 100M maxsize unlimited"),
    (admin.resize_file("/u01/o'brien.dbf", 10240), "alter database datafile '/u01/o''brien.dbf' resize 10G"),
    (admin.resize_file("/u01/temp01.dbf", 700, temporary=True), "alter database tempfile '/u01/temp01.dbf' resize 700M"),
    (admin.change_growth("/u01/a.dbf", False), "alter database datafile '/u01/a.dbf' autoextend off"),
    (admin.change_growth("/u01/a.dbf", True, 512, 20480), "alter database datafile '/u01/a.dbf' autoextend on next 512M maxsize 20G"),
    (admin.kill_session(418, 3307), "alter system kill session '418,3307' immediate"),
])
def test_statements(sql, wanted):
    assert " ".join(sql.split()) == wanted
    assert [s.kind for s in split(sql)] == [DDL]


def test_kill_only_takes_numbers():
    with pytest.raises(ValueError):
        admin.kill_session("1' or", 2)


@pytest.mark.parametrize("existing, wanted", [
    (["/u01/users01.dbf"], "/u01/users02.dbf"),
    (["/u01/users.dbf"], "/u01/users02.dbf"),
    (["/u01/users9.dbf"], "/u01/users10.dbf"),
    (["/u01/users009.DBF"], "/u01/users010.DBF"),
    (["/u01/a_txn_data04"], "/u01/a_txn_data05.dbf"),
    (["/u01/users01.dbf", "/u01/users02.dbf", "/u01/USERS03.dbf", "/u02/users01.dbf"], "/u02/users02.dbf"),
    (["/u01/users02.dbf", "/u01/users01.dbf"], "/u01/users03.dbf"),
    (["+DATA/UAT/DATAFILE/users.259.1098"], "+DATA"),
    (["/u01/UAT/datafile/o1_mf_users_k3x_.dbf"], "/u01/UAT/datafile/users02.dbf"),
    (["C:\\ORADATA\\UAT\\USERS01.DBF"], "C:\\ORADATA\\UAT\\USERS02.DBF"),
    ([], ""),
])
def test_next_file_name(existing, wanted):
    assert admin.next_file_name("USERS", existing) == wanted


def test_largest_file():
    assert admin.largest_file(8192) == 32767            # 32 GB trừ một block
    assert admin.largest_file(16384) == 65535
    assert admin.largest_file(8192, bigfile=True) == 32 * 1024 * 1024 - 1


@pytest.mark.parametrize("value, wanted", [
    (0, "0 B"), (900, "900 B"), (1536, "1,5 KB"), (812 * MB, "812 MB"), (int(1.25 * GB), "1,25 GB"), (10 * GB, "10 GB"),
    (32 * GB - 8192, "32 GB"), (1024**4 * 3, "3 TB"), (1024**5 * 2, "2.048 TB"),
])
def test_size(value, wanted):
    assert units.size(value) == wanted


@pytest.mark.parametrize("value, wanted", [
    (0, "0"), (.354, "0,35"), (12, "12"), (12.34, "12,3"), (1840, "1.840"), (25_300, "25,3 nghìn"), (250_000, "250 nghìn"),
    (1_200_000, "1,2 triệu"), (3e9, "3 tỷ"),
])
def test_short(value, wanted):
    assert units.short(value) == wanted


@pytest.mark.parametrize("value, wanted", [(5, "0:05"), (725, "12:05"), (10_931, "3:02:11"), (183_720, "2 ngày 03:02"), (-3, "0:00")])
def test_duration(value, wanted):
    assert units.duration(value) == wanted


def test_number():
    assert units.number(1234567.891, 2) == "1.234.567,89"
