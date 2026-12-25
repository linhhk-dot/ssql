"""Object Browser: mở nhánh, lọc, menu chuột phải và tên đặc biệt."""

import threading

import pytest

from PyQt6.QtWidgets import QApplication, QMenu
from ssql.core.source import quote_name, typed_link, typed_name
from ssql.db import dictionary
from ssql.db.backend import DbError
from ssql.db.dictionary import Column, DbObject
from ssql.ui import browser as browser_module
from ssql.ui.windows import ProgramWindow, TestWindow


@pytest.fixture
def tree(window):
    return window.browser.tree


def top(tree, name):
    """Nhánh lớn theo tên, không kể số đối tượng ghi kèm."""
    return next(tree.topLevelItem(i) for i in range(tree.topLevelItemCount()) if tree.topLevelItem(i).text(0).split(" (")[0] == name)


def loaded(item):
    return item.childCount() and item.child(item.childCount() - 1).text(0) != "đang tải…"


@pytest.fixture
def open_branch(tree, wait):
    """Mở một nhánh theo tên, chờ tải hết, trả về các dòng con."""
    def go(*path):
        item = top(tree, path[0])
        for name in (*path[1:], None):
            item.setExpanded(True)
            wait(lambda: loaded(item))
            if name is not None:
                item = next(item.child(i) for i in range(item.childCount()) if item.child(i).text(0) == name)
        return [item.child(i) for i in range(item.childCount())]

    return go


@pytest.fixture
def menu(tree, monkeypatch):
    """Mở menu chuột phải của một dòng, trả về {tên mục: hàm bấm}."""
    def of(item):
        shown = {}
        monkeypatch.setattr(tree, "itemAt", lambda point: item)
        monkeypatch.setattr(QMenu, "exec", lambda self, *a: shown.update({a.text(): a.trigger for a in self.actions() if a.text()}))
        from PyQt6.QtCore import QPoint

        window = tree.window()
        window.browser._context_menu(QPoint(0, 0))
        return shown

    return of


def names(items):
    return [item.text(0) for item in items]


def test_every_kind_of_object_has_a_branch(tree):
    assert tree.topLevelItemCount() == len(dictionary.OBJECT_TYPES)
    assert names([tree.topLevelItem(i) for i in range(tree.topLevelItemCount())]) == [
        "Tables", "Views", "Materialized views", "Packages", "Procedures", "Functions", "Triggers", "Types", "Sequences", "Synonyms",
        "Indexes", "Database links", "Queues", "Jobs", "Java sources", "Java classes", "Java resources"]


@pytest.mark.parametrize("branch, kind, wanted", [
    ("Database links", "DATABASE LINK", ["User   KHO_RO", "Nơi đến   (DESCRIPTION=", "Tạo lúc   01/12/2026 08:00"]),
    ("Queues", "QUEUE", ["Bảng   XX_ORDER_QT", "Loại   NORMAL_QUEUE", "Cho gửi vào   YES", "Cho lấy ra   NO", "Số lần thử lại   5"]),
    ("Jobs", "JOB", ["Trạng thái   SCHEDULED", "Việc   begin", "Lịch   FREQ=DAILY", "Chạy lần tới   26/12/2026", "Số lần chạy   0", "Số lần lỗi   0"]),
])
def test_links_queues_and_jobs_open_to_their_details(window, tree, open_branch, menu, wait, database, branch, kind, wanted):
    database.objects.append(("KHO.CONGTY", kind, "VALID"))
    shown = open_branch(branch, "KHO.CONGTY")
    assert [item.text(0).startswith(text) for item, text in zip(shown, wanted, strict=True)] == [True] * len(wanted)
    assert all(item.toolTip(0) and item.text(0).endswith(item.toolTip(0)) and menu(item) == {} for item in shown)
    assert top(tree, branch).text(0) == f"{branch} (1)"
    tree.itemActivated.emit(shown[0].parent(), 0)
    wait(lambda: not window.current.running)
    assert window.current.editor.text().startswith("CREATE ") and window.current.title == "KHO.CONGTY"


def test_java_classes_have_no_source_to_show(window, tree, open_branch, menu, database):
    database.objects.append(("oracle/apps/Report", "JAVA CLASS", "VALID"))
    item, = open_branch("Java classes")
    assert item.text(0) == "oracle/apps/Report" and not item.childCount()
    tree.itemActivated.emit(item, 0)
    assert window.tabs.count() == 0 and "Java class" in window.statusBar().currentMessage()
    menu(item)["Sao chép tên"]()
    assert QApplication.clipboard().text() == '"oracle/apps/Report"'


@pytest.mark.parametrize("name, typed", [("KHO.CONGTY.COM.VN", "kho.congty.com.vn"), ("KHO@RO", "kho@ro"), ("Kho", '"Kho"'), ("1KHO", '"1KHO"')])
def test_link_names_as_typed_after_the_at_sign(menu, name, typed):
    from PyQt6.QtWidgets import QTreeWidgetItem

    assert typed_link(name) == typed
    item = QTreeWidgetItem([name])
    item.setData(0, browser_module._ROLE, DbObject("APPS", name, "DATABASE LINK"))
    menu(item)["Sao chép tên"]()
    assert QApplication.clipboard().text() == typed


def test_empty_branch_and_invalid_objects(open_branch):
    assert names(open_branch("Views")) == ["(trống)"]
    valid, invalid = sorted(open_branch("Packages"), key=lambda item: item.text(0), reverse=True)
    assert invalid.text(0) == "XX_ORDER_PKG" or invalid.toolTip(0).startswith("Đang INVALID")
    assert {item.text(0): bool(item.toolTip(0)) for item in (valid, invalid)} == {"XX_ORDER_PKG": False, "XX_OLD_PKG": True}


def test_details_of_a_table(open_branch):
    assert names(open_branch("Tables", "OE_ORDER_HEADERS_ALL")) == ["Columns", "Constraints", "Indexes", "Triggers"]
    assert names(open_branch("Tables", "OE_ORDER_HEADERS_ALL", "Indexes")) == ["(trống)"]


def test_members_of_a_package_can_be_tested(window, open_branch, menu, wait):
    member, = open_branch("Packages", "XX_ORDER_PKG")
    actions = menu(member)
    assert list(actions) == ["Chạy thử (Test)", "Mở package", "Chèn tên vào ô soạn thảo", "Sao chép tên"]
    actions["Chạy thử (Test)"]()
    wait(lambda: window.tabs.count() == 1)
    assert isinstance(window.current, TestWindow) and "xx_order_pkg.get_total" in window.current.editor.text()
    actions["Mở package"]()
    assert isinstance(window.current, ProgramWindow)
    wait(lambda: window.current.panes)
    actions["Sao chép tên"]()
    assert QApplication.clipboard().text() == "xx_order_pkg.get_total"


def test_menu_of_a_table(window, open_branch, menu, wait):
    table = open_branch("Tables")[0]
    actions = menu(table)
    assert list(actions) == ["Xem dữ liệu", "Xem câu lệnh DDL", "Chèn tên vào ô soạn thảo", "Sao chép tên"]
    actions["Xem dữ liệu"]()
    wait(lambda: not window.current.running)
    assert window.current.title == "OE_ORDER_HEADERS_ALL"
    actions["Xem câu lệnh DDL"]()
    assert window.tabs.count() == 2 and window.current.title == "OE_ORDER_HEADERS_ALL" and window.current.running      # tab mở ngay
    wait(lambda: not window.current.running)
    assert window.current.editor.text() == "CREATE TABLE OE_ORDER_HEADERS_ALL\n" and not window.current.editor.isModified()
    window.new_sql("select * from ").editor.setCursorPosition(0, 14)
    actions["Chèn tên vào ô soạn thảo"]()
    assert window.current.editor.text() == "select * from oe_order_headers_all"


def test_menu_on_empty_space_and_on_a_branch(tree, menu):
    assert menu(None) == {} and menu(tree.topLevelItem(0)) == {}


def test_double_click(window, tree, open_branch, wait):
    table = open_branch("Tables")[0]
    column = open_branch("Tables", "OE_ORDER_HEADERS_ALL", "Columns")[0]
    window.new_sql()
    tree.itemActivated.emit(column, 0)
    assert window.current.editor.text() == "header_id"
    tree.itemActivated.emit(table, 0)
    assert window.current.title == "OE_ORDER_HEADERS_ALL"
    wait(lambda: not window.current.running)
    tree.itemActivated.emit(open_branch("Packages")[0], 0)
    assert isinstance(window.current, ProgramWindow)
    wait(lambda: window.current.panes)
    count = window.tabs.count()
    tree.itemActivated.emit(tree.topLevelItem(0), 0)
    assert window.tabs.count() == count


@pytest.mark.parametrize("name, typed", [
    ("HEADER_ID", "header_id"), ("Ma_Hang", '"Ma_Hang"'), ("COMMENT", '"COMMENT"'), ("DATE", '"DATE"'), ("SỐ_LƯỢNG", '"SỐ_LƯỢNG"'),
    ("A B", '"A B"'), ("1A", '"1A"'), ("SYS$X#", "sys$x#"), ("NAME", "name"), ("_A", '"_A"'),
])
def test_names_as_typed_in_sql(name, typed):
    assert typed_name(name) == typed
    assert quote_name(name) in (name, f'"{name}"')


def test_reserved_words_match_the_documentation():
    from oracle_views import RESERVED
    from ssql.core.source import _RESERVED

    assert {word.upper() for word in RESERVED} <= _RESERVED


def test_odd_names_in_queries(window, wait, database):
    window.query_object(DbObject("Kho", "Đơn hàng", "TABLE"))
    wait(lambda: not window.current.running)
    assert 'from "Kho"."Đơn hàng" t' in window.current.editor.text()
    window._insert_name(typed_name("COMMENT"))
    window.query_object(DbObject("PUBLIC", "DUAL", "SYNONYM"))
    wait(lambda: not window.current.running)
    assert "from dual t" in window.current.editor.text()


def test_filter_and_other_schema(window, open_branch, wait, database):
    browser = window.browser
    assert browser.schema.findText("ONT") >= 0
    browser.schema.setCurrentText("ont")
    browser.schema.lineEdit().returnPressed.emit()
    assert names(open_branch("Tables")) == ["(trống)"]
    browser.schema.setCurrentText("APPS")
    browser.filter.setText("%LINES%")
    browser.filter.returnPressed.emit()
    assert names(open_branch("Tables")) == ["OE_ORDER_LINES_ALL"]


def test_reload_keeps_open_branches(window, tree, open_branch, wait):
    open_branch("Tables")
    window.browser.reload()
    assert tree.topLevelItem(0).isExpanded() and not tree.topLevelItem(1).isExpanded()
    wait(lambda: tree.topLevelItem(0).childCount() == 2)


def test_reload_while_a_branch_loads(window, tree, wait):
    """Câu trả lời của lần tải trước về sau khi cây đã làm mới thì phải bị bỏ."""
    window.workspace.util.submit(lambda connection: __import__("time").sleep(0.1))
    tree.topLevelItem(0).setExpanded(True)
    window.browser.reload()
    wait(lambda: not window.workspace.util.busy)
    assert tree.topLevelItem(0).childCount() == 2


@pytest.mark.parametrize("path, loader, answer", [
    (("Synonyms", "OM_HEADERS"), "resolve", lambda: DbObject("ONT", "OE_ORDER_HEADERS_ALL", "TABLE")),
    (("Tables", "OE_ORDER_HEADERS_ALL", "Constraints"), "constraints", lambda: [("OE_PK", "PRIMARY KEY (HEADER_ID)")]),
    (("Tables", "OE_ORDER_HEADERS_ALL", "Indexes"), "indexes", lambda: 1 / 0),
])
def test_reload_while_details_or_a_synonym_load(window, tree, open_branch, wait, monkeypatch, database, path, loader, answer):
    """Dòng cha đã bị xóa khi câu trả lời, hoặc lỗi, về tới nơi."""
    database.objects.append(("OM_HEADERS", "SYNONYM", "VALID"))
    parent = next(item for item in open_branch(*path[:-1]) if item.text(0) == path[-1])
    started, passed = threading.Event(), threading.Event()

    def slow(*asked):
        started.set()
        passed.wait(5)
        return answer()

    monkeypatch.setattr(dictionary, loader, slow)
    parent.setExpanded(True)
    wait(started.is_set)
    window.browser.reload()
    passed.set()
    wait(lambda: not window.workspace.util.busy)
    assert ("division" in window.statusBar().currentMessage()) == (loader == "indexes")
    assert loaded(top(tree, path[0])) and top(tree, path[0]).isExpanded()


# --- Danh sách dài: schema APPS của EBS có hàng chục nghìn đối tượng, phải liệt kê hết

def test_every_object_is_listed(tree, open_branch, database):
    wanted = [f"XX_{number:05}_PKG" for number in range(2 * dictionary.PAGE + 345)]
    database.objects = [(name, "PACKAGE", "VALID") for name in wanted] + [("MOT_BANG", "TABLE", "VALID")]
    assert names(open_branch("Packages")) == wanted
    assert top(tree, "Packages").text(0) == "Packages (10.345)"
    assert names(open_branch("Tables")) == ["MOT_BANG"] and database.open_cursors == 0


def test_typing_jumps_to_a_name(window, tree, open_branch, database):
    """Danh sách dài thì cuộn không xuể: bấm vào danh sách rồi gõ mấy chữ đầu."""
    from PyQt6.QtTest import QTest

    database.objects = [(f"XX_{number:05}_PKG", "PACKAGE", "VALID") for number in range(dictionary.PAGE + 20)]
    first = open_branch("Packages")[0]
    tree.setCurrentItem(first)
    tabs = window.tabs.count()
    QTest.keyClicks(tree, "xx_0501")
    assert tree.currentItem().text(0) == "XX_05010_PKG" and window.tabs.count() == tabs
    assert tree.viewport().rect().intersects(tree.visualItemRect(tree.currentItem()))


@pytest.fixture
def long_list(database, monkeypatch):
    """Bảy package, mỗi trang hai tên. Trả về tên của chúng."""
    monkeypatch.setattr(dictionary, "PAGE", 2)
    wanted = [f"PKG_{number}" for number in range(7)]
    database.objects = [(name, "PACKAGE", "VALID") for name in wanted]
    return wanted


@pytest.fixture
def pages(monkeypatch, long_list):
    """Giữ mỗi trang lại tới khi test cho qua."""
    class Pages:
        def __init__(self):
            self.passed, self.asked, self.error = threading.Semaphore(0), 0, None

        def __call__(self, *wanted):
            for page in real(*wanted):
                self.asked += 1
                assert self.passed.acquire(timeout=5)
                if self.error:
                    raise self.error
                yield page

    real, gate = dictionary.list_objects, Pages()
    monkeypatch.setattr(dictionary, "list_objects", gate)
    yield gate
    gate.passed.release(1000)


def test_names_show_as_soon_as_they_arrive(tree, wait, pages, long_list, database):
    branch = top(tree, "Packages")
    branch.setExpanded(True)
    assert names([branch.child(0)]) == ["đang tải…"] and branch.text(0) == "Packages"
    for count in (2, 4, 6):
        pages.passed.release()
        wait(lambda: branch.childCount() == count + 1)
        assert names([branch.child(i) for i in range(count + 1)]) == [*long_list[:count], "đang tải…"]
        assert branch.text(0) == f"Packages ({count}…)"
    pages.passed.release()
    wait(lambda: loaded(branch))
    assert names([branch.child(i) for i in range(branch.childCount())]) == long_list
    assert branch.text(0) == "Packages (7)" and database.open_cursors == 0


def test_other_work_gets_in_between_two_pages(window, tree, wait, monkeypatch, long_list):
    """Gợi ý tên và các nhánh khác dùng chung phiên phụ, không phải chờ hết danh sách."""
    order, real = [], dictionary.list_objects

    def spied(*wanted):
        for page in real(*wanted):
            order.append(len(page))
            yield page

    monkeypatch.setattr(dictionary, "list_objects", spied)
    top(tree, "Packages").setExpanded(True)
    window.workspace.util.submit(lambda connection: order.append("việc khác"))
    wait(lambda: loaded(top(tree, "Packages")))
    assert order == [2, "việc khác", 2, 2, 1]


@pytest.mark.parametrize("count, wanted", [(0, "Packages (0)"), (1, "Packages (1)"), (2, "Packages (2)"), (4, "Packages (4)")])
def test_lists_that_end_with_a_full_page(tree, open_branch, database, long_list, count, wanted):
    database.objects = database.objects[:count]
    assert names(open_branch("Packages")) == (long_list[:count] or ["(trống)"])
    assert top(tree, "Packages").text(0) == wanted and database.open_cursors == 0


def test_reload_drops_the_rest_of_a_long_list(window, tree, wait, pages, long_list, database):
    top(tree, "Packages").setExpanded(True)
    pages.passed.release()
    wait(lambda: pages.asked == 2)
    window.browser.filter.setText("PKG_3")
    window.browser.reload()
    pages.passed.release(1000)
    wait(lambda: not window.workspace.util.busy)
    branch = top(tree, "Packages")
    assert names([branch.child(i) for i in range(branch.childCount())]) == ["PKG_3"] and branch.text(0) == "Packages (1)"
    assert pages.asked == 3 and database.open_cursors == 0      # hai trang của lần trước, một trang của lần này


def test_lists_that_nobody_waits_for_are_not_read(window, tree, wait, database):
    """Gõ bộ lọc từng chữ một: chỉ lần cuối cùng mới đáng hỏi Oracle, trên EBS mỗi câu này mất mấy giây."""
    held = threading.Event()
    window.workspace.util.submit(lambda connection: held.wait(5))
    for name in ("Tables", "Packages"):
        top(tree, name).setExpanded(True)
    for text in ("O", "OE", "OE_ORDER_L"):
        window.browser.filter.setText(text)
        window.browser.reload()
    database.log.clear()
    held.set()
    wait(lambda: not window.workspace.util.busy)
    assert len(database.log) == 2 and all("all_objects" in sql for sql in database.log)
    assert top(tree, "Tables").text(0) == "Tables (1)" and top(tree, "Packages").text(0) == "Packages (0)"
    assert top(tree, "Views").text(0) == "Views"        # chưa mở thì chưa biết là bao nhiêu


def test_failure_in_the_middle_of_a_long_list(window, tree, wait, pages, long_list, database):
    """Danh sách tải dở mà để lại thì người dùng tưởng là đủ."""
    branch = top(tree, "Packages")
    branch.setExpanded(True)
    pages.passed.release()
    wait(lambda: branch.childCount() == 3)
    pages.error = DbError("ORA-01555: snapshot too old")
    pages.passed.release()
    wait(lambda: "ORA-01555" in window.statusBar().currentMessage())
    assert branch.childCount() == 0 and not branch.isExpanded() and branch.text(0) == "Packages" and database.open_cursors == 0
    pages.error = None
    pages.passed.release(1000)
    branch.setExpanded(True)
    wait(lambda: loaded(branch))
    assert branch.text(0) == "Packages (7)" and branch.childCount() == 7


def test_disconnecting_in_the_middle_of_a_long_list(window, tree, wait, pages, database):
    top(tree, "Packages").setExpanded(True)
    pages.passed.release()
    wait(lambda: pages.asked == 2)
    window.workspace.disconnect()
    pages.passed.release(1000)
    wait(lambda: database.open_connections == 0)
    QApplication.processEvents()
    assert tree.topLevelItemCount() == 0


def test_failure_is_shown_and_the_branch_can_be_opened_again(window, tree, wait, monkeypatch):
    def refuse(*a):
        raise DbError("ORA-01031: insufficient privileges")

    with monkeypatch.context() as patch:
        patch.setattr(dictionary, "like_pattern", refuse)
        tree.topLevelItem(0).setExpanded(True)
        wait(lambda: "ORA-01031" in window.statusBar().currentMessage())
    assert not tree.topLevelItem(0).isExpanded() and tree.topLevelItem(0).childCount() == 0
    tree.topLevelItem(0).setExpanded(True)
    wait(lambda: tree.topLevelItem(0).childCount() == 2)


def test_synonym_shows_what_it_points_to(window, open_branch, wait, monkeypatch, database):
    database.objects.append(("OM_HEADERS", "SYNONYM", "VALID"))
    monkeypatch.setattr(dictionary, "resolve", lambda c, owner, name: DbObject("ONT", "OE_ORDER_HEADERS_ALL", "TABLE"))
    assert names(open_branch("Synonyms", "OM_HEADERS")) == ["ONT.OE_ORDER_HEADERS_ALL"]


def test_details_of_other_objects(window, open_branch, wait, monkeypatch, database):
    monkeypatch.setattr(dictionary, "triggers", lambda *a: [DbObject("APPS", "XX_TRG", "TRIGGER")])
    monkeypatch.setattr(dictionary, "constraints", lambda *a: [("OE_PK", "PRIMARY KEY (HEADER_ID)")])
    monkeypatch.setattr(dictionary, "columns", lambda *a: [Column("Ma", "VARCHAR2(5)", True, "Mã hàng")])
    assert names(open_branch("Tables", "OE_ORDER_HEADERS_ALL", "Triggers")) == ["XX_TRG"]
    assert names(open_branch("Tables", "OE_ORDER_HEADERS_ALL", "Constraints")) == ["OE_PK   PRIMARY KEY (HEADER_ID)"]
    column, = open_branch("Tables", "OE_ORDER_HEADERS_ALL", "Columns")
    assert column.text(0) == "Ma   VARCHAR2(5)" and column.toolTip(0) == "Mã hàng"


def test_disconnected_browser_is_empty(window, tree):
    window.workspace.disconnect()
    assert tree.topLevelItemCount() == 0 and not window.browser.isEnabled()
    window.browser.reload()


def test_ddl_and_arguments_that_fail(window, wait, monkeypatch):
    from ssql.ui import main as main_module

    def refuse(*a):
        raise DbError("ORA-31603: object not found")

    shown = []
    monkeypatch.setattr(main_module, "show_error", lambda *a: shown.append((a[1], str(a[2]))))
    monkeypatch.setattr(dictionary, "ddl", refuse)
    monkeypatch.setattr(dictionary, "arguments", refuse)
    window.test_object(DbObject("APPS", "X", "PROCEDURE"), None)
    assert "Đang đọc tham số của X" in window.statusBar().currentMessage()
    wait(lambda: shown)
    assert shown == [("Không đọc được tham số", "ORA-31603: object not found")] and window.tabs.count() == 0
    assert window.statusBar().currentMessage() == ""
    window.show_ddl(DbObject("APPS", "X", "TABLE"))
    tab = window.current
    wait(lambda: not tab.running)
    assert "Không lấy được câu lệnh DDL. ORA-31603" in tab.log.toPlainText() and tab.editor.text() == "" and not tab.editor.isReadOnly()


# --- Xem DDL: trên database lớn có thể mất nửa phút

@pytest.fixture
def slow_ddl(monkeypatch):
    """dictionary.ddl chờ tới khi được thả, hoặc tới khi bị dừng như Oracle thật."""
    class Slow:
        started, release, sessions = threading.Event(), threading.Event(), []

        def __call__(self, connection, owner, name, kind):
            self.sessions.append(connection)
            self.started.set()
            for _ in range(2500):
                if connection.interrupt.is_set():
                    connection.interrupt.clear()
                    raise DbError("ORA-01013: user requested cancel of current operation")
                if self.release.wait(.002):
                    return f"CREATE TABLE {name}"

    slow = Slow()
    slow.started, slow.release, slow.sessions = threading.Event(), threading.Event(), []
    monkeypatch.setattr(dictionary, "ddl", slow)
    yield slow
    slow.release.set()


def test_slow_ddl_does_not_hold_up_the_tree(window, open_branch, wait, slow_ddl, database):
    window.show_ddl(DbObject("APPS", "BANG_LON", "TABLE"))
    tab = window.current
    wait(slow_ddl.started.is_set)
    assert tab.running and tab.editor.isReadOnly() and "Đang lấy câu lệnh DDL của APPS.BANG_LON" in tab.log.toPlainText()
    assert window.stop_action.isEnabled() and not window.run_action.isEnabled()
    assert [item.text(0) for item in open_branch("Tables")][0] == "OE_ORDER_HEADERS_ALL"        # cây vẫn mở được trong lúc chờ
    tab.execute()       # F8 lúc đang tải thì không làm gì
    slow_ddl.release.set()
    wait(lambda: not tab.running)
    assert tab.editor.text() == "CREATE TABLE BANG_LON\n" and not tab.editor.isReadOnly() and not tab.editor.isModified()
    assert "Đã lấy câu lệnh DDL" in tab.log.toPlainText() and not window.stop_action.isEnabled()
    window.show_ddl(DbObject("APPS", "BANG_HAI", "TABLE"))
    wait(lambda: not window.current.running)
    assert slow_ddl.sessions[0] is slow_ddl.sessions[1] and database.open_connections == 3      # phiên phụ được giữ lại dùng tiếp


def test_stop_a_slow_ddl(window, wait, slow_ddl):
    window.show_ddl(DbObject("APPS", "BANG_LON", "TABLE"))
    first = window.current
    wait(slow_ddl.started.is_set)
    window.show_ddl(DbObject("APPS", "BANG_HAI", "TABLE"))
    second = window.current
    window.stop()               # đang xếp hàng sau việc kia: thôi ngay, không chờ
    assert not second.running and first.running and "Đã dừng theo yêu cầu" in second.log.toPlainText()
    window.tabs.setCurrentWidget(first)
    window.stop()
    wait(lambda: not first.running)
    assert "Đã dừng theo yêu cầu" in first.log.toPlainText() and first.editor.text() == ""
    assert len(slow_ddl.sessions) == 1
    first.editor.setText("select * from oe_order_headers_all")      # tab dùng tiếp được như một SQL Window thường
    first.execute()
    wait(lambda: not first.running)
    assert first.results.count() == 3


def test_switching_connection_while_ddl_is_loading(window, wait, slow_ddl, monkeypatch):
    from ssql.ui import main as main_module

    window.show_ddl(DbObject("APPS", "BANG_LON", "TABLE"))
    tab = window.current
    wait(slow_ddl.started.is_set)
    asked = []
    monkeypatch.setattr(main_module, "choose", lambda parent, title, text, *rest, **more: asked.append(text) or 0)
    assert window._leave("Ngắt kết nối")
    assert asked == ["“BANG_LON” đang chạy lệnh."] and not tab.running


def test_ddl_tab_gets_its_own_session(window, wait, slow_ddl):
    window.workspace.settings.separate_sessions = True
    slow_ddl.release.set()
    window.show_ddl(DbObject("APPS", "BANG_LON", "TABLE"))
    tab = window.current
    wait(lambda: tab.owns_session and not tab.running)
    assert tab.editor.text() == "CREATE TABLE BANG_LON\n" and tab.session is not window.workspace.main
    window.workspace.settings.separate_sessions = False
    window.close_tab(window.tabs.indexOf(tab))


def test_ddl_with_broken_characters_says_so(window, wait, monkeypatch):
    monkeypatch.setattr(dictionary, "ddl", lambda connection, owner, name, kind: f"CREATE VIEW {name} AS SELECT 'T\ufffdng' c FROM dual")
    window.show_ddl(DbObject("APPS", "V", "VIEW"))
    tab = window.current
    wait(lambda: not tab.running)
    assert "Đã lấy câu lệnh DDL" in tab.log.toPlainText() and "ký tự hỏng" in tab.log.toPlainText().splitlines()[-1]
    assert "T\ufffdng" in tab.editor.text() and not tab.editor.isReadOnly()


def test_ddl_without_a_connection(window):
    window.workspace.disconnect()
    window.show_ddl(DbObject("APPS", "X", "TABLE"))
    assert window.tabs.count() == 0


@pytest.mark.parametrize("row, shown", [
    (("NUMBER", 22, None, 0, None, None), "INTEGER"), (("NUMBER", 22, 10, 2, None, None), "NUMBER(10,2)"), (("NUMBER", 22, None, None, None, None), "NUMBER"),
    (("NUMBER", 22, 9, 0, None, None), "NUMBER(9)"), (("VARCHAR2", 120, None, None, 30, "C"), "VARCHAR2(30 CHAR)"), (("VARCHAR2", 30, None, None, 30, "B"), "VARCHAR2(30)"),
    (("NVARCHAR2", 60, None, None, 30, "C"), "NVARCHAR2(30)"), (("RAW", 16, None, None, 0, None), "RAW(16)"), (("DATE", 7, None, None, 0, None), "DATE"),
    (("TIMESTAMP(6)", 11, None, 6, 0, None), "TIMESTAMP(6)"),
])
def test_column_types(row, shown):
    assert dictionary.format_type(*row) == shown


@pytest.mark.parametrize("kind", dictionary.OBJECT_TYPES)
def test_menu_of_every_kind_of_object(window, menu, kind):
    """Mỗi loại đối tượng: đúng các mục cần có, bấm mục nào cũng ra đúng việc đó."""
    from PyQt6.QtWidgets import QTreeWidgetItem

    target, heard = DbObject("APPS", "VAT_TU", kind), []
    signals = {"Xem dữ liệu": "query_wanted", "Sửa mã nguồn": "edit_wanted", "Chạy thử (Test)": "test_wanted",
               "Xem câu lệnh DDL": "ddl_wanted", "Chèn tên vào ô soạn thảo": "insert_wanted"}
    for name in signals.values():
        signal = getattr(window.browser, name)
        signal.disconnect()
        signal.connect(lambda *values, name=name: heard.append((name, values[0])))
    item = QTreeWidgetItem(["VAT_TU"])
    item.setData(0, browser_module._ROLE, target)
    shown = menu(item)
    wanted = {"Chèn tên vào ô soạn thảo", "Sao chép tên"}
    if kind not in ("JAVA CLASS", "JAVA RESOURCE"):
        wanted.add("Xem câu lệnh DDL")
    if kind in ("TABLE", "VIEW", "MATERIALIZED VIEW", "SYNONYM"):
        wanted.add("Xem dữ liệu")
    if kind in ("PACKAGE", "PROCEDURE", "FUNCTION", "TRIGGER", "TYPE"):
        wanted.add("Sửa mã nguồn")
    if kind in ("PROCEDURE", "FUNCTION"):
        wanted.add("Chạy thử (Test)")
    assert set(shown) == wanted


def test_menu_actions_do_what_they_say(window, tree, monkeypatch):
    """Bấm thật từng mục trong menu của một hàm."""
    from PyQt6.QtCore import QPoint
    from PyQt6.QtWidgets import QTreeWidgetItem

    target, heard = DbObject("APPS", "TINH_THUE", "FUNCTION"), []
    for name in ("edit_wanted", "test_wanted", "ddl_wanted", "insert_wanted"):
        signal = getattr(window.browser, name)
        signal.disconnect()
        signal.connect(lambda *values, name=name: heard.append((name, *values)))
    item = QTreeWidgetItem(["TINH_THUE"])
    item.setData(0, browser_module._ROLE, target)
    monkeypatch.setattr(tree, "itemAt", lambda point: item)
    monkeypatch.setattr(QMenu, "exec", lambda self, *a: [action.trigger() for action in self.actions() if action.text()])
    window.browser._context_menu(QPoint(0, 0))
    assert heard == [("edit_wanted", target), ("test_wanted", target, None), ("ddl_wanted", target), ("insert_wanted", "tinh_thue")]
    assert QApplication.clipboard().text() == "tinh_thue"


def test_double_click_by_kind(window, tree):
    """Nháy đúp: thứ có mã thì mở mã, thứ có dữ liệu thì xem dữ liệu, còn lại thì xem DDL."""
    from PyQt6.QtWidgets import QTreeWidgetItem

    heard = {}
    for name in ("edit_wanted", "query_wanted", "ddl_wanted"):
        signal = getattr(window.browser, name)
        signal.disconnect()
        signal.connect(lambda target, name=name: heard.update({target.type: name}))
    window.browser.failed.connect(lambda text: heard.update({kind: "failed"}))
    for kind in dictionary.OBJECT_TYPES:
        item = QTreeWidgetItem(["X"])
        item.setData(0, browser_module._ROLE, DbObject("APPS", "X", kind))
        window.browser._activate(item)
    assert {kind for kind, name in heard.items() if name == "ddl_wanted"} == {
        "SEQUENCE", "INDEX", "DATABASE LINK", "QUEUE", "JOB", "JAVA SOURCE"}
    assert {kind for kind, name in heard.items() if name == "failed"} == {"JAVA CLASS", "JAVA RESOURCE"}
    assert {kind for kind, name in heard.items() if name == "query_wanted"} == {"TABLE", "VIEW", "MATERIALIZED VIEW", "SYNONYM"}
    assert len(heard) == len(dictionary.OBJECT_TYPES)
