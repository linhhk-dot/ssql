"""Trạng thái dùng chung: cấu hình, kết nối hiện tại và các phiên."""

from __future__ import annotations

import threading
import time
from contextlib import suppress
from dataclasses import dataclass

from PyQt6.QtCore import QObject, pyqtSignal

from .. import config
from ..core import tns
from ..db import dictionary
from ..db.backend import Backend, Connection, ConnectSpec, OracleBackend
from ..db.session import Session, SpareSession, run_async


def make_spec(profile: config.Profile, password: str, tns_file: str) -> ConnectSpec:
    if not profile.user.strip():
        raise ValueError("Chưa nhập user")
    if profile.mode == "tns":
        entries = tns.read_file(tns_file) if tns_file else []
        entry = next((e for e in entries if e.alias.upper() == profile.tns_alias.upper()), None)
        if entry is None:
            raise ValueError(f"Không có tên “{profile.tns_alias}” trong tnsnames.ora")
        descriptor = entry.descriptor
    else:
        target = {"sid" if profile.use_sid else "service": profile.target.strip()}
        if not profile.target.strip():
            raise ValueError("Chưa nhập " + ("SID" if profile.use_sid else "service name"))
        descriptor = tns.build_descriptor(profile.host.strip(), profile.port, **target)
    return ConnectSpec(profile.user.strip(), password, descriptor, profile.role, profile.driver)


class ConnectionChanged(RuntimeError):
    """Kết nối đã đổi trong lúc đang mở thêm phiên, nên phiên vừa mở thuộc về database cũ."""

    def __init__(self) -> None:
        super().__init__("Kết nối vừa thay đổi.")


def close_quietly(*connections: Connection) -> None:
    """Đóng ở luồng nền: máy chủ chậm trả lời thì giao diện không phải chờ."""
    def work() -> None:
        for connection in connections:
            with suppress(Exception):
                connection.close()

    threading.Thread(target=work, daemon=True).start()


@dataclass(frozen=True)
class Probe:
    """Kết quả của một lần kiểm tra kết nối."""

    database: str
    host: str
    user: str
    version: str
    seconds: float


class Workspace(QObject):
    connected = pyqtSignal()
    disconnected = pyqtSignal()
    lost = pyqtSignal(str)
    transaction_changed = pyqtSignal()

    def __init__(self, settings: config.Settings, backend: Backend | None = None) -> None:
        super().__init__()
        self.settings = settings
        self.backend = backend or OracleBackend(config.instant_client(settings), config.data_dir() / "oracle")
        self.profile: config.Profile | None = None
        self.main: Session | None = None    # chạy SQL, Test; giữ giao dịch của người dùng
        self.util: Session | None = None    # đọc từ điển, biên dịch: không đụng giao dịch
        self.spare: SpareSession | None = None      # đọc lâu (lấy DDL), chỉ mở khi cần
        self._spec: ConnectSpec | None = None
        self._attempt: object | None = None     # lần kết nối đang chờ máy chủ trả lời
        self._lost_reported = False

    @property
    def is_connected(self) -> bool:
        return self.main is not None and self.main.alive

    @property
    def user(self) -> str:
        return self.main.connection.username if self.main else ""

    @property
    def target(self) -> tuple[str, str] | None:
        """(user, địa chỉ) đang kết nối. Hai giá trị khác nhau là hai schema hoặc hai database khác nhau."""
        return (self.user, self._spec.descriptor) if self._spec else None

    @property
    def read_only(self) -> bool:
        return bool(self.profile and self.profile.read_only)

    def probe(self, profile, password: str, done, failed, owner=None) -> None:
        """Đăng nhập thử đúng một lần rồi ngắt ngay, không đụng tới kết nối đang dùng."""
        spec, backend = make_spec(profile, password, self.settings.tns_file), self.backend

        def job() -> Probe:
            started = time.monotonic()
            connection = backend.connect(spec)
            seconds = time.monotonic() - started
            try:
                database, host = dictionary.whereabouts(connection)
            except Exception as error:
                raise connection.convert_error(error) from error
            finally:
                with suppress(Exception):
                    connection.close()
            return Probe(database, host, connection.username, connection.version, seconds)

        run_async(job, done, failed, owner)

    def connect(self, profile, password: str, done, failed, owner=None) -> None:
        spec = make_spec(profile, password, self.settings.tns_file)
        backend = self.backend
        self._attempt = attempt = object()

        def job():
            first = backend.connect(spec)
            try:
                return first, backend.connect(spec)
            except Exception:
                with suppress(Exception):
                    first.close()
                raise

        def ready(pair) -> None:
            if attempt is not self._attempt:    # người dùng đã thôi
                close_quietly(*pair)
                return
            self.disconnect()
            self.profile, self._spec = profile, spec
            self._lost_reported = False
            self.main, self.util = (self._watch(Session(connection, self)) for connection in pair)
            self.spare = SpareSession(lambda done, failed: self.open_session(done, failed, watched=False))
            self.main.transaction_changed.connect(lambda _: self.transaction_changed.emit())
            self.connected.emit()
            done()

        def refused(error: Exception) -> None:
            if attempt is self._attempt:
                failed(error)

        run_async(job, ready, refused, owner, lambda pair: close_quietly(*pair))

    def cancel_connect(self) -> None:
        """Bỏ lần kết nối đang chờ; máy chủ trả lời sau đó thì đóng ngay kết nối vừa mở."""
        self._attempt = None

    def reconnect(self, done, failed) -> None:
        if self.profile and self._spec:
            self.connect(self.profile, self._spec.password, done, failed)

    def open_session(self, done, failed, owner=None, watched: bool = True) -> None:
        """Mở thêm một phiên riêng cho một cửa sổ. ``watched``: phiên này mất là báo mất kết nối.

        Kết nối đổi trước khi phiên mở xong thì ``failed`` nhận ConnectionChanged, không bao giờ
        giao ra một phiên của database cũ.
        """
        backend, spec = self.backend, self._spec

        def ready(connection) -> None:
            if spec is not self._spec:
                close_quietly(connection)
                failed(ConnectionChanged())
                return
            session = Session(connection, self)
            done(self._watch(session) if watched else session)

        run_async(lambda: backend.connect(spec), ready, failed, owner, close_quietly)

    def _watch(self, session: Session) -> Session:
        session.lost.connect(lambda message: self._session_lost(session, message))
        return session

    def _session_lost(self, session: Session, message: str) -> None:
        if session is self.util and self.is_connected:
            # Phiên phụ không giữ dữ liệu gì, nối lại mà không làm phiền giao dịch đang có.
            def ready(fresh: Session) -> None:
                self.util = fresh

            def failed(error: Exception) -> None:
                if not isinstance(error, ConnectionChanged):
                    self._report_lost(str(error))

            self.open_session(ready, failed)
        else:
            self._report_lost(message)

    def _report_lost(self, message: str) -> None:
        if not self._lost_reported:
            self._lost_reported = True
            self.lost.emit(message)

    def disconnect(self) -> None:
        had_connection = self.main is not None
        for session in (self.main, self.util, self.spare):
            if session:
                session.close()
        self.main = self.util = self.spare = None
        self._spec = None
        if had_connection:
            self.disconnected.emit()
