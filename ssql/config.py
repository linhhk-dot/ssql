"""Cấu hình và danh sách kết nối. Mật khẩu không bao giờ nằm trong file này.

Hai cửa sổ ứng dụng mở cùng lúc dùng chung một file, nên mỗi lần lưu chỉ ghi những gì chính cửa sổ đó
vừa đổi; phần còn lại lấy theo file.
"""

from __future__ import annotations

import json
import uuid
from contextlib import contextmanager, suppress
from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path

from . import APP_ID, system

# Giá trị lạ (file bị sửa tay) thì lấy mục đầu. Môi trường lạ coi là PROD: hỏi kỹ hơn vẫn hơn hỏi thiếu.
_ALLOWED = {
    "mode": ("basic", "tns"), "role": ("", "SYSDBA", "SYSOPER"), "driver": ("auto", "thin", "thick"),
    "environment": ("PROD", "UAT", "DEV"), "appearance": ("light", "dark", "system"),
}
RANGES = {"port": (1, 65535), "page_size": (20, 5000), "font_size": (7, 30)}
_BROKEN = (ValueError, TypeError, AttributeError)


def config_dir() -> Path:
    return system.config_base() / APP_ID


def data_dir() -> Path:
    return system.data_base() / APP_ID


@dataclass
class Profile:
    """Một kết nối đã lưu."""

    name: str = ""
    user: str = ""
    mode: str = "basic"         # basic | tns
    host: str = ""
    port: int = 1521
    use_sid: bool = False
    target: str = ""            # service name hoặc SID
    tns_alias: str = ""
    role: str = ""              # "" | SYSDBA | SYSOPER
    driver: str = "auto"        # auto | thin | thick
    environment: str = "DEV"    # DEV | UAT | PROD
    read_only: bool = False
    save_password: bool = False
    id: str = field(default_factory=lambda: uuid.uuid4().hex)

    @property
    def title(self) -> str:
        return self.name or f"{self.user}@{self.tns_alias or self.target or self.host}"


@dataclass
class Settings:
    tns_file: str = ""
    instant_client: str = ""
    page_size: int = 200
    font_size: int = 11
    appearance: str = "light"   # light | dark | system
    auto_complete: bool = True
    separate_sessions: bool = False
    last_profile: str = ""
    profiles: list[Profile] = field(default_factory=list)
    seen = None     # nội dung ở lần đọc hoặc ghi gần nhất, để biết cửa sổ này đã đổi những gì


def instant_client(settings: Settings) -> str:
    """Thư mục người dùng chọn, hoặc bản mới nhất đặt sẵn trong thư mục của ứng dụng."""
    if settings.instant_client:
        return settings.instant_client
    libraries = data_dir().glob(f"instantclient*/{system.client_library()}")
    found = sorted((path.parent for path in libraries), key=lambda path: path.stat().st_mtime)
    return str(found[-1]) if found else ""


def _file() -> Path:
    return config_dir() / "config.json"


def _clean(cls, raw: dict):
    """Chỉ nhận các mục đúng kiểu, còn lại để mặc định."""
    result = cls()
    for item in fields(cls):
        name, value = item.name, raw.get(item.name)
        if type(value) is not type(getattr(result, name)):
            continue
        if name in _ALLOWED and value not in _ALLOWED[name]:
            value = _ALLOWED[name][0]
        elif name in RANGES:
            lowest, highest = RANGES[name]
            value = max(lowest, min(highest, value))
        setattr(result, name, value)
    return result


def _read() -> Settings:
    settings = _clean(Settings, json.loads(_file().read_text("utf-8")))
    settings.profiles = [_clean(Profile, item) for item in settings.profiles]
    return settings


def load() -> Settings:
    try:
        settings = _read()
    except FileNotFoundError:
        settings = Settings()
    except _BROKEN:
        # File hỏng: giữ lại một bản để cứu, rồi bắt đầu lại từ đầu.
        system.move(_file(), _file().with_suffix(".hong.json"))
        settings = Settings()
    settings.seen = asdict(settings)
    return settings


def refresh_profiles(settings: Settings) -> None:
    """Lấy danh sách kết nối mới nhất từ file, phòng khi cửa sổ khác vừa thêm hay sửa."""
    with suppress(OSError, *_BROKEN):
        settings.profiles[:] = _read().profiles
        if settings.seen:
            settings.seen["profiles"] = [asdict(profile) for profile in settings.profiles]


def save(settings: Settings) -> None:
    folder = config_dir()
    folder.mkdir(parents=True, exist_ok=True)
    with _one_at_a_time(folder / "config.lock"):
        merged = _merged(settings)
        system.write_file(_file(), json.dumps(asdict(merged), ensure_ascii=False, indent=2))
    settings.profiles[:] = merged.profiles
    settings.seen = asdict(settings)


def try_save(settings: Settings) -> str:
    """Như ``save`` nhưng trả về lý do thay vì ném lỗi: ổ đĩa đầy không được làm hỏng việc đang làm."""
    try:
        save(settings)
    except OSError as error:
        return f"Không lưu được cấu hình: {error.strerror or error}"
    return ""


@contextmanager
def _one_at_a_time(path: Path):
    held = system.lock(path, wait=5)    # cửa sổ kia chỉ giữ trong lúc ghi; quá lâu là nó đang treo, không chờ nữa
    try:
        yield
    finally:
        if held is not None:
            system.unlock(held)


def _merged(settings: Settings) -> Settings:
    """Bản sẽ ghi xuống: file hiện tại, cộng những gì cửa sổ này đã đổi từ lần đọc trước."""
    seen = settings.seen
    try:
        merged = _read()
    except (OSError, *_BROKEN):     # chưa có file, hoặc file hỏng
        seen = None
    if seen is None:
        return replace(settings, profiles=list(settings.profiles))
    for name, value in asdict(settings).items():
        if name != "profiles" and value != seen[name]:
            setattr(merged, name, value)
    before = {item["id"]: item for item in seen["profiles"]}
    current = {profile.id: profile for profile in merged.profiles}
    kept = []
    for profile in settings.profiles:
        if asdict(profile) != before.get(profile.id):   # thêm hoặc sửa ở cửa sổ này
            kept.append(profile)
        elif profile.id in current:                     # không thì theo file: có thể đã bị sửa hoặc xóa ở cửa sổ kia
            kept.append(current[profile.id])
    known = before.keys() | {profile.id for profile in settings.profiles}
    merged.profiles = kept + [profile for profile in merged.profiles if profile.id not in known]
    return merged


class PasswordStore:
    """Mật khẩu trong khóa hệ thống, chỉ dùng khi người dùng chọn lưu."""

    @staticmethod
    def get(profile: Profile) -> str:
        return system.password_store().get_password(APP_ID, f"{profile.id}:{profile.user}") or ""

    @staticmethod
    def set(profile: Profile, password: str) -> None:
        system.password_store().set_password(APP_ID, f"{profile.id}:{profile.user}", password)

    @staticmethod
    def delete(profile: Profile) -> None:
        from keyring.errors import PasswordDeleteError

        with suppress(PasswordDeleteError):
            system.password_store().delete_password(APP_ID, f"{profile.id}:{profile.user}")
