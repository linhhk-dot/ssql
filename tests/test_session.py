"""Phiên, luồng nền và việc mở, đổi, bỏ kết nối."""

import threading
import time

import pytest

from conftest import discard
from PyQt6.QtCore import QObject
from ssql.config import Profile, Settings
from ssql.db.backend import DbError
from ssql.db.session import Session, SessionClosed, run_async
from ssql.ui.workspace import ConnectionChanged, Workspace


def profile(target="UAT", **more):
    return Profile(user="apps", host="h", target=target, **more)


@pytest.fixture
def workspace(app, wait, database):
    made = Workspace(Settings(), database)
    yield made
    if database.gate:
        database.gate.set()
    made.disconnect()
    wait(lambda: database.open_connections == 0)


@pytest.fixture
def connect(workspace, wait):
    def start(target="UAT", **more):
        workspace.connect(profile(target, **more), "x", lambda: None, lambda error: pytest.fail(str(error)))
        wait(lambda: workspace.is_connected and target in workspace.main.connection.place)

    return start


@pytest.fixture
def session(app, database, wait):
    from ssql.ui.workspace import make_spec

    made = Session(database.connect(make_spec(profile(), "x", "")))
    yield made
    made.close()
    wait(lambda: database.open_connections == 0)


# --- Một phiên

def test_results_come_back_in_order(session, wait):
    got = []
    for number in range(5):
        session.submit(lambda connection, number=number: number, got.append)
    assert session.busy and got == []
    wait(lambda: len(got) == 5)
    assert got == [0, 1, 2, 3, 4] and not session.busy


def test_error_goes_to_the_right_place(session, wait):
    got = []
    session.submit(lambda connection: 1 / 0, lambda _: pytest.fail("không được báo xong"), got.append)
    session.submit(lambda connection: 1 / 0)       # không ai nhận lỗi cũng không sao
    session.submit(lambda connection: "xong", got.append)
    wait(lambda: len(got) == 2)
    assert isinstance(got[0], ZeroDivisionError) and got[1] == "xong" and session.alive


def test_closed_session_answers_every_job(session, wait):
    got = []
    started, hold = threading.Event(), threading.Event()

    def slow(connection):
        started.set()
        hold.wait(5)

    session.submit(slow, lambda _: got.append("xong"), got.append)
    assert started.wait(5)      # chưa kịp chạy mà phiên đã đóng thì việc này cũng nhận SessionClosed
    session.submit(lambda connection: pytest.fail("không được chạy"), None, got.append)
    session.close()
    session.submit(lambda connection: pytest.fail("không được chạy"), None, got.append)
    hold.set()
    wait(lambda: len(got) == 3)
    assert got.count("xong") == 1 and sum(isinstance(answer, SessionClosed) for answer in got) == 2
    session.close()     # đóng hai lần cũng được


def test_session_closed_before_its_thread_starts(app, database, wait, monkeypatch):
    from ssql.ui.workspace import make_spec

    ready = threading.Event()
    work = Session._work
    monkeypatch.setattr(Session, "_work", lambda self: ready.wait(5) and work(self))
    made = Session(database.connect(make_spec(profile(), "x", "")))
    got = []
    for _ in range(3):
        made.submit(lambda connection: pytest.fail("không được chạy"), None, got.append)
    made.close()
    ready.set()
    wait(lambda: len(got) == 3 and database.open_connections == 0)
    assert all(isinstance(error, SessionClosed) for error in got) and not made.busy


def test_widget_gone_before_the_answer(session, wait):
    owner = QObject()
    hold = threading.Event()
    got = []
    session.submit(lambda connection: hold.wait(5), lambda _: pytest.fail("widget đã mất"), lambda _: pytest.fail("widget đã mất"), owner)
    session.submit(lambda connection: None, got.append)
    discard(owner)
    hold.set()
    wait(lambda: got)


def test_lost_connection_is_told_once(session, wait):
    lost, failed = [], []
    session.lost.connect(lost.append)

    def cut(connection):
        raise DbError("DPY-4011: the database or network closed the connection")

    session.submit(cut, None, failed.append)
    session.submit(cut, None, failed.append)
    wait(lambda: len(failed) == 2)
    assert len(lost) == 1 and not session.alive


def test_pending_follows_the_transaction(session, wait):
    changes = []
    session.transaction_changed.connect(changes.append)
    session.submit(lambda connection: connection.cursor().execute("update t set a = 1"))
    wait(lambda: not session.busy)
    session.commit()
    wait(lambda: not session.busy)
    session.submit(lambda connection: connection.cursor().execute("delete from t"))
    session.rollback()
    wait(lambda: not session.busy)
    assert changes == [True, False, True, False]


def test_closing_never_lets_the_next_job_run(session, wait, monkeypatch):
    """Lệnh dừng có thể tới nơi trước khi close() làm xong; việc đang xếp hàng (có thể là một câu DDL) vẫn không được chạy."""
    started, ran, failed = threading.Event(), [], []

    def slow(connection):
        started.set()
        connection.interrupt.wait(5)
        raise DbError("ORA-01013: user requested cancel of current operation")

    session.submit(slow, None, failed.append)
    session.submit(lambda connection: ran.append(True), None, failed.append)
    wait(started.is_set)
    start = threading.Thread.start
    monkeypatch.setattr(threading.Thread, "start", lambda thread: (start(thread), time.sleep(.1)))
    session.close()
    wait(lambda: len(failed) + len(ran) == 2)
    assert ran == [] and "ORA-01013" in str(failed[0]) and isinstance(failed[1], SessionClosed)


def test_cancel_with_nothing_running(session, wait, database):
    session.cancel()
    got = []
    session.submit(lambda connection: connection.interrupt.is_set(), got.append)
    wait(lambda: got)
    assert got == [False]       # không được để lại lệnh dừng cho câu sau


# --- Hàm chạy nền không cần phiên

def test_unwanted_result_is_handed_over_for_cleaning(app, wait):
    owner, cleaned = QObject(), []
    hold = threading.Event()
    run_async(lambda: hold.wait(5) and "kết nối", lambda _: pytest.fail("widget đã mất"), lambda _: None, owner, cleaned.append)
    discard(owner)
    hold.set()
    wait(lambda: cleaned)
    assert cleaned == ["kết nối"]


def test_failure_after_the_widget_is_gone(app, wait):
    owner, hold, ended = QObject(), threading.Event(), []

    def job():
        hold.wait(5)
        ended.append(True)
        raise OSError("x")

    run_async(job, None, lambda _: pytest.fail("widget đã mất"), owner, lambda _: pytest.fail("không có gì để dọn"))
    discard(owner)
    hold.set()
    wait(lambda: ended)
    app.processEvents()


# --- Kết nối

def test_cancelled_connection_is_closed_when_it_arrives(workspace, wait, database):
    database.gate = threading.Event()
    workspace.connect(profile(), "x", lambda: pytest.fail("đã hủy"), lambda _: pytest.fail("đã hủy"))
    workspace.cancel_connect()
    database.gate.set()
    wait(lambda: database.logins == 2 and database.open_connections == 0)
    assert not workspace.is_connected and workspace.profile is None


def test_cancelling_keeps_the_current_connection(workspace, connect, wait, database):
    connect("UAT")
    before = workspace.main
    database.gate = threading.Event()
    workspace.connect(profile("PROD"), "x", lambda: pytest.fail("đã hủy"), lambda _: pytest.fail("đã hủy"))
    workspace.cancel_connect()
    database.gate.set()
    wait(lambda: database.logins == 4 and database.open_connections == 2)
    assert workspace.main is before and before.alive and workspace.profile.target == "UAT"


def test_error_after_cancelling_is_not_shown(workspace, wait, database):
    database.gate, database.fail_connect = threading.Event(), DbError("ORA-12541: x")
    workspace.connect(profile(), "x", lambda: pytest.fail("đã hủy"), lambda _: pytest.fail("đã hủy"))
    workspace.cancel_connect()
    database.gate.set()
    seen = []
    workspace.probe(profile(), "x", None, seen.append)
    wait(lambda: seen)


def test_second_session_refused_closes_the_first(workspace, wait, database, monkeypatch):
    original, errors = database.connect, []

    def limited(spec):
        if database.open_connections:
            raise DbError("ORA-02391: exceeded simultaneous SESSIONS_PER_USER limit")
        return original(spec)

    monkeypatch.setattr(database, "connect", limited)
    workspace.connect(profile(), "x", lambda: pytest.fail("phải lỗi"), errors.append)
    wait(lambda: errors)
    assert "ORA-02391" in str(errors[0]) and database.open_connections == 0


def test_extra_session_never_belongs_to_the_previous_database(workspace, connect, wait, database):
    connect("UAT")
    database.gate, hold = threading.Event(), None
    errors = []
    workspace.open_session(lambda _: pytest.fail("phiên này thuộc UAT"), errors.append)
    wait(lambda: database.logins == 3)
    hold, database.gate = database.gate, None
    connect("PROD")
    hold.set()
    wait(lambda: errors)
    assert isinstance(errors[0], ConnectionChanged)
    wait(lambda: database.open_connections == 2)
    assert "PROD" in workspace.main.connection.place


def test_extra_session_for_a_closed_window(workspace, connect, wait, database):
    connect()
    owner = QObject()
    database.gate = threading.Event()
    workspace.open_session(lambda _: pytest.fail("cửa sổ đã đóng"), lambda _: pytest.fail("cửa sổ đã đóng"), owner)
    discard(owner)
    database.gate.set()
    wait(lambda: database.logins == 3 and database.open_connections == 2)


# --- Phiên phụ cho việc đọc lâu

def cut(connection):
    raise DbError("DPY-4011: the database or network closed the connection")


def test_spare_session_opens_once_and_only_when_needed(workspace, connect, wait, database):
    connect()
    assert database.logins == 2
    got = []
    for number in range(3):
        workspace.spare.run(lambda connection, number=number: (number, connection), got.append, pytest.fail)
    wait(lambda: len(got) == 3)
    assert [number for number, _ in got] == [0, 1, 2] and len({id(connection) for _, connection in got}) == 1 and database.logins == 3
    assert got[0][1] not in (workspace.main.connection, workspace.util.connection)
    workspace.disconnect()
    wait(lambda: database.open_connections == 0)


def test_stop_before_the_spare_session_is_open(workspace, connect, wait, database):
    connect()
    database.gate = threading.Event()
    failed, later = [], []
    errand = workspace.spare.run(lambda connection: pytest.fail("đã dừng"), lambda _: pytest.fail("đã dừng"), failed.append)
    errand.stop()
    errand.stop()
    assert len(failed) == 1 and "ORA-01013" in str(failed[0])
    workspace.spare.run(lambda connection: "sau", later.append, pytest.fail)
    database.gate.set()
    wait(lambda: later)
    assert later == ["sau"] and len(failed) == 1 and database.logins == 3


def test_stop_what_is_running_on_the_spare_session(workspace, connect, wait):
    connect()
    started, failed, done = threading.Event(), [], []

    def slow(connection):
        started.set()
        if connection.interrupt.wait(5):
            connection.interrupt.clear()
            raise DbError("ORA-01013: user requested cancel of current operation")

    errand = workspace.spare.run(slow, lambda _: pytest.fail("đã dừng"), failed.append)
    workspace.spare.run(lambda connection: "việc sau", done.append, pytest.fail)
    wait(started.is_set)
    errand.stop()
    wait(lambda: failed and done)
    assert "ORA-01013" in str(failed[0]) and done == ["việc sau"]
    errand.stop()       # xong rồi thì thôi
    assert len(failed) == 1


def test_spare_session_cut_while_idle_is_replaced(workspace, connect, wait, database):
    connect()
    got, lost = [], []
    workspace.lost.connect(lost.append)
    workspace.spare.run(lambda connection: connection, got.append, pytest.fail)
    wait(lambda: got)

    def job(connection):
        return cut(connection) if connection is got[0] else connection

    workspace.spare.run(job, got.append, pytest.fail)
    workspace.spare.run(job, got.append, pytest.fail)       # việc xếp sau cũng phải được chạy lại, không mất
    wait(lambda: len(got) == 3)
    assert got[1] is got[2] is not got[0] and database.logins == 4 and lost == []


def test_network_really_down_is_told_once(workspace, connect, wait):
    connect()
    failed = []
    workspace.spare.run(cut, lambda _: pytest.fail("phải lỗi"), failed.append)
    wait(lambda: failed)
    assert "DPY-4011" in str(failed[0]) and len(failed) == 1


def test_spare_session_refused(workspace, connect, wait, database):
    connect()
    database.fail_connect = DbError("ORA-02391: exceeded simultaneous SESSIONS_PER_USER limit")
    failed, done = [], []
    for _ in range(2):
        workspace.spare.run(lambda connection: pytest.fail("không có phiên"), lambda _: pytest.fail("không có phiên"), failed.append)
    wait(lambda: len(failed) == 2)
    assert all("ORA-02391" in str(error) for error in failed)
    database.fail_connect = None
    workspace.spare.run(lambda connection: "được rồi", done.append, pytest.fail)
    wait(lambda: done)


def test_disconnecting_answers_every_errand(workspace, connect, wait, database):
    connect()
    spare, failed, started = workspace.spare, [], threading.Event()

    def slow(connection):
        started.set()
        connection.interrupt.wait(5)
        raise DbError("ORA-01013: user requested cancel of current operation")

    spare.run(slow, lambda _: pytest.fail("đã ngắt"), failed.append)
    spare.run(lambda connection: pytest.fail("đã ngắt"), lambda _: pytest.fail("đã ngắt"), failed.append)
    wait(started.is_set)
    workspace.disconnect()
    wait(lambda: len(failed) == 2 and database.open_connections == 0)
    assert "ORA-01013" in str(failed[0]) and isinstance(failed[1], SessionClosed)
    spare.run(lambda connection: pytest.fail("đã ngắt"), lambda _: pytest.fail("đã ngắt"), failed.append)
    assert len(failed) == 2     # trả lời sau, không gọi ngược ngay trong run()
    wait(lambda: len(failed) == 3)
    assert isinstance(failed[2], SessionClosed) and database.logins == 3


def test_disconnecting_while_the_spare_session_opens(workspace, connect, wait, database):
    connect()
    database.gate, failed = threading.Event(), []
    workspace.spare.run(lambda connection: pytest.fail("đã ngắt"), lambda _: pytest.fail("đã ngắt"), failed.append)
    wait(lambda: database.logins == 3)
    workspace.disconnect()
    assert len(failed) == 1 and isinstance(failed[0], SessionClosed)
    database.gate.set()
    wait(lambda: database.open_connections == 0)
    assert len(failed) == 1


def test_spare_session_and_a_closed_window(workspace, connect, wait):
    connect()
    owner, hold, after = QObject(), threading.Event(), []
    workspace.spare.run(lambda connection: hold.wait(5), lambda _: pytest.fail("cửa sổ đã đóng"), lambda _: pytest.fail("cửa sổ đã đóng"), owner)
    workspace.spare.run(cut, lambda _: pytest.fail("cửa sổ đã đóng"), lambda _: pytest.fail("cửa sổ đã đóng"), owner)
    workspace.spare.run(lambda connection: "xong", after.append, pytest.fail)
    discard(owner)
    hold.set()
    wait(lambda: after)


def test_target_tells_databases_and_schemas_apart(workspace, connect):
    assert workspace.target is None
    connect("UAT")
    first = workspace.target
    connect("UAT")
    assert workspace.target == first
    connect("PROD")
    assert workspace.target != first and workspace.target[0] == "APPS"
    workspace.disconnect()
    assert workspace.target is None and not workspace.is_connected and workspace.user == ""


def test_helper_session_that_cannot_reopen_is_reported(workspace, connect, wait, database):
    connect()
    lost = []
    workspace.lost.connect(lost.append)
    database.fail_connect = DbError("ORA-12541: TNS:no listener")

    def cut(connection):
        raise DbError("DPY-4011: x")

    workspace.util.submit(cut)
    wait(lambda: lost)
    assert "ORA-12541" in lost[0] and len(lost) == 1


def test_reconnect_needs_an_earlier_connection(workspace):
    workspace.reconnect(lambda: pytest.fail("chưa từng kết nối"), lambda _: pytest.fail("chưa từng kết nối"))
    assert not workspace.is_connected


def test_probe_closes_even_when_the_question_fails(workspace, wait, database, monkeypatch):
    from ssql.db import dictionary

    def refuse(connection):
        raise DbError("ORA-01033: ORACLE initialization or shutdown in progress")

    monkeypatch.setattr(dictionary, "whereabouts", refuse)
    errors = []
    workspace.probe(profile(), "x", None, errors.append)
    wait(lambda: errors)
    assert "ORA-01033" in str(errors[0]) and database.open_connections == 0
