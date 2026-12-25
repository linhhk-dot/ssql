"""Phiên làm việc: mỗi phiên có một kết nối và một luồng nền riêng.

Giao diện gửi hàm vào ``submit``; hàm chạy trên luồng nền còn kết quả được trả
về luồng giao diện, nên câu lệnh chậm không làm đứng cửa sổ.
"""

from __future__ import annotations

import queue
import threading
from typing import Any, Callable

from PyQt6 import sip
from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from ..core.errors import is_connection_lost
from .backend import Connection, DbError

_CANCELLED = "ORA-01013: user requested cancel of current operation"


class SessionClosed(RuntimeError):
    """Việc còn xếp hàng khi phiên bị đóng hoặc bị ngắt."""

    def __init__(self) -> None:
        super().__init__("Phiên đã đóng")


class Session(QObject):
    busy_changed = pyqtSignal(bool)
    transaction_changed = pyqtSignal(bool)
    lost = pyqtSignal(str)
    _finished = pyqtSignal(object, object, object, object)

    def __init__(self, connection: Connection, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.connection = connection
        self.pending = False        # có thay đổi chưa commit
        self.alive = True
        self._waiting = 0
        self._jobs: queue.SimpleQueue = queue.SimpleQueue()
        self._finished.connect(self._deliver)
        threading.Thread(target=self._work, daemon=True, name="oracle").start()

    @property
    def busy(self) -> bool:
        return self._waiting > 0

    def submit(
        self,
        job: Callable[[Connection], Any],
        done: Callable[[Any], None] | None = None,
        failed: Callable[[Exception], None] | None = None,
        owner: QObject | None = None,
    ) -> None:
        """Chạy job(connection) trên luồng nền.

        ``owner`` là widget nhận kết quả; nếu nó đã đóng thì bỏ qua kết quả.
        """
        if not self.alive:
            if failed:
                QTimer.singleShot(0, lambda: gone(owner) or failed(SessionClosed()))
            return
        self._waiting += 1
        if self._waiting == 1:
            self.busy_changed.emit(True)
        self._jobs.put((job, done, failed, owner))

    def cancel(self) -> None:
        if self.alive:
            self._interrupt()

    def _interrupt(self) -> None:
        if self.busy:
            threading.Thread(target=self._cancel, daemon=True).start()

    def _cancel(self) -> None:
        try:
            self.connection.cancel()
        except Exception:  # câu lệnh vừa kịp xong, không còn gì để dừng
            pass

    def commit(self, done=None, failed=None, owner=None) -> None:
        self.submit(lambda connection: connection.commit(), done, failed, owner)

    def rollback(self, done=None, failed=None, owner=None) -> None:
        self.submit(lambda connection: connection.rollback(), done, failed, owner)

    def close(self) -> None:
        """Đóng kết nối. Oracle tự rollback phần chưa commit."""
        if self.alive:
            self.alive = False      # trước khi gửi lệnh dừng, không thì việc xếp hàng kế tiếp kịp chạy
            self._jobs.put(None)
            self._interrupt()

    # Từ đây xuống là phần chạy trên luồng nền.

    def _work(self) -> None:
        while (item := self._jobs.get()) is not None:
            job, done, failed, owner = item
            result = error = None
            if self.alive:
                try:
                    result = job(self.connection)
                except Exception as problem:
                    error = self.connection.convert_error(problem)
            else:
                error = SessionClosed()
            pending = self._read_pending()
            try:
                self._finished.emit((done, failed, owner), result, error, pending)
            except RuntimeError:    # ứng dụng đang thoát
                break
        try:
            self.connection.close()
        except Exception:
            pass

    def _read_pending(self) -> bool:
        try:
            return self.connection.in_transaction()
        except Exception:
            return False

    # Trở lại luồng giao diện.

    def _deliver(self, callbacks, result, error, pending) -> None:
        done, failed, owner = callbacks
        self._waiting -= 1
        if pending != self.pending:
            self.pending = pending
            self.transaction_changed.emit(pending)
        if not self._waiting:
            self.busy_changed.emit(False)
        if self.alive and error is not None and is_connection_lost(str(error)):
            self.alive = False
            self._jobs.put(None)
            self.lost.emit(str(error))
        if gone(owner):
            return
        if error is None:
            if done:
                done(result)
        elif failed:
            failed(error)


def gone(owner: QObject | None) -> bool:
    """Widget chờ kết quả đã bị xóa."""
    return owner is not None and sip.isdeleted(owner)


class Errand:
    """Một việc đọc lâu gửi cho ``SpareSession``. Luôn trả lời đúng một lần, kể cả khi bị dừng lúc còn xếp hàng."""

    def __init__(self, spare: SpareSession, job, done, failed, owner: QObject | None) -> None:
        self._spare, self._job, self._done, self._failed, self._owner = spare, job, done, failed, owner
        self._session: Session | None = None
        self._lock = threading.Lock()
        self._running = self._stopped = False
        self._answered = self._retried = False

    def start(self, session: Session) -> None:
        self._session = session
        session.submit(self._work, lambda result: self._answer(self._done, result), self._problem, self._owner)

    def stop(self) -> None:
        with self._lock:
            self._stopped, running = True, self._running
        if running:
            self._session.cancel()
        else:       # chưa tới lượt: không việc gì phải chờ các việc đứng trước
            self.fail(DbError(_CANCELLED))

    def fail(self, error: Exception) -> None:
        self._answer(self._failed, error)

    def _work(self, connection: Connection) -> Any:     # trên luồng nền
        with self._lock:
            if self._stopped:
                return None
            self._running = True
        try:
            return self._job(connection)
        finally:
            with self._lock:
                self._running = False

    def _problem(self, error: Exception) -> None:
        dead = isinstance(error, SessionClosed) or is_connection_lost(str(error))
        if dead and not self._retried and not self._stopped:
            self._retried = True
            self._spare.send(self)
        else:
            self.fail(error)

    def _answer(self, receiver, value) -> None:
        if not self._answered:
            self._answered = True
            if not gone(self._owner):
                receiver(value)


class SpareSession:
    """Phiên phụ cho những việc đọc lâu như lấy DDL, để cây đối tượng và gợi ý tên không phải chờ theo.

    Chỉ mở khi có việc đầu tiên, rồi giữ lại để lần sau khỏi đăng nhập. Phiên để không lâu có thể đã bị máy chủ ngắt,
    nên việc gặp phiên chết được chạy lại một lần trên phiên mới.
    """

    def __init__(self, open_session: Callable[[Callable, Callable], None]) -> None:
        self._open = open_session
        self._session: Session | None = None
        self._waiting: list[Errand] = []
        self._closed = False

    def run(self, job, done, failed, owner: QObject | None = None) -> Errand:
        errand = Errand(self, job, done, failed, owner)
        self.send(errand)
        return errand

    def send(self, errand: Errand) -> None:
        if self._closed:
            QTimer.singleShot(0, lambda: errand.fail(SessionClosed()))
        elif self._session and self._session.alive:
            errand.start(self._session)
        else:
            self._waiting.append(errand)
            if len(self._waiting) == 1:
                self._open(self._ready, self._refused)

    def close(self) -> None:
        self._closed = True
        if self._session:
            self._session.close()
        self._refused(SessionClosed())

    def _ready(self, session: Session) -> None:
        if self._closed:
            session.close()
            return
        self._session = session
        for errand in self._take():
            errand.start(session)

    def _refused(self, error: Exception) -> None:
        for errand in self._take():
            errand.fail(error)

    def _take(self) -> list[Errand]:
        waiting, self._waiting = self._waiting, []
        return waiting


class _Relay(QObject):
    finished = pyqtSignal(object, object)


_running: set[_Relay] = set()


def run_async(job: Callable[[], Any], done, failed, owner: QObject | None = None, unwanted=None) -> None:
    """Chạy một hàm không cần phiên (ví dụ mở kết nối) trên luồng nền.

    ``unwanted(kết quả)`` được gọi khi ``owner`` đã đóng, để dọn thứ vừa mở mà không còn ai dùng.
    """
    relay = _Relay()
    _running.add(relay)

    def deliver(result, error) -> None:
        _running.discard(relay)
        if gone(owner):
            if unwanted and error is None:
                unwanted(result)
            return
        failed(error) if error is not None else done(result)

    def work() -> None:
        result = error = None
        try:
            result = job()
        except Exception as problem:
            error = problem
        try:
            relay.finished.emit(result, error)
        except RuntimeError:
            pass

    relay.finished.connect(deliver)
    threading.Thread(target=work, daemon=True).start()
