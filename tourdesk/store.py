"""巡讲台本地状态存储与目录（读机、馆员、预约）。

状态全部落在仓库的 ``tour-desk/`` 目录下，使用原子写（先写临时文件再替换），
便于人读与离线核查；签名件本身的可信度由 :mod:`reviewdesk.seals` 保证，
不靠这个 JSON 存储器的保密性。
"""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
TOUR_DESK = ROOT / "tour-desk"

# 预约人可得到的两种范围。
SCOPE_PUBLIC_READ = "public-read"        # 只准阅读公开练习词条
SCOPE_FULL_OFFLINE = "full-offline"      # 一节完整的离线演示
VALID_SCOPES = (SCOPE_PUBLIC_READ, SCOPE_FULL_OFFLINE)

# 两种取材方案。
MODE_PRESTAGE = "prestage-basket"        # 课前预封演示篮（须先结束自由阅览存档）
MODE_ON_DEMAND = "named-list-on-demand"  # 开课时取具名清单（读机可继续自由阅览）
VALID_MODES = (MODE_PRESTAGE, MODE_ON_DEMAND)

# 场次生命周期。
STATUS_REQUESTED = "requested"
STATUS_STAGED = "staged"                  # 预封方案：演示篮已就位、自由阅览已结束
STATUS_POSTPONED = "postponed"            # 发行席不可达等原因改期
STATUS_COMPLETED = "completed"            # 真实跑完并签发开课联
STATUS_PLACEHOLDER = "placeholder"        # 仅占位，未实际演示（不得当成已开课）


def _atomic_write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


@dataclass
class ReaderRoom:
    """驻馆台实际看管的一台读机（一个已安装的分支包）。"""

    room_id: str
    display_name: str
    install_path: str
    branch: str
    entrypoint: str
    caller_contract: str
    # 该分支被复核台认可、可用于巡讲判断的背书 id（顺序无关，按分支固定）。
    endorsements: list[str]
    # 一次只能给一场课隔离存档：True 表示当前仍在进行自由阅览。
    free_reading_active: bool = True
    # 预封方案下，演示篮会占用唯一的隔离存档位。
    basket_staged: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ReaderRoom":
        return cls(**data)


@dataclass
class Librarian:
    """驻馆馆员及其演示权限。"""

    librarian_id: str
    display_name: str
    room_id: str
    # 该馆员有权演示的范围；公开单读与整场离线是两档不同权限。
    demo_scopes: list[str]
    active: bool = True

    def can_demo(self, scope: str) -> bool:
        return self.active and scope in self.demo_scopes

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Librarian":
        return cls(**data)


@dataclass
class Reservation:
    """一场预约（自由阅览或巡讲）。"""

    reservation_id: str
    room_id: str
    beat: int
    kind: str                 # "free-reading" | "roadshow"
    requested_scope: str      # 自由阅览记 public-read；巡讲按报名人范围
    librarian_id: str | None = None
    mode: str = MODE_ON_DEMAND
    status: str = STATUS_REQUESTED
    # 改期后的新场次（原开课联仍须可查）。
    replaced_by: str | None = None
    replaces: str | None = None
    note: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Reservation":
        return cls(**data)


class TourStore:
    """对 ``tour-desk/`` 下 JSON 状态的最小持久化封装。"""

    def __init__(self, base: Path = TOUR_DESK):
        self.base = Path(base)
        self.rooms_path = self.base / "rooms.json"
        self.librarians_path = self.base / "librarians.json"
        self.reservations_path = self.base / "reservations.json"
        self.registry_path = self.base / "issuer-registry.json"

    # ---- 读机 -------------------------------------------------------------
    def load_rooms(self) -> dict[str, ReaderRoom]:
        raw = _read_json(self.rooms_path, {"rooms": []})
        return {item["room_id"]: ReaderRoom.from_dict(item) for item in raw.get("rooms", [])}

    def save_rooms(self, rooms: dict[str, ReaderRoom]) -> None:
        _atomic_write_json(self.rooms_path, {"rooms": [room.to_dict() for room in sorted(rooms.values(), key=lambda r: r.room_id)]})

    def get_room(self, room_id: str) -> ReaderRoom:
        rooms = self.load_rooms()
        if room_id not in rooms:
            raise KeyError(f"unknown reader room: {room_id}")
        return rooms[room_id]

    # ---- 馆员 -------------------------------------------------------------
    def load_librarians(self) -> dict[str, Librarian]:
        raw = _read_json(self.librarians_path, {"librarians": []})
        return {item["librarian_id"]: Librarian.from_dict(item) for item in raw.get("librarians", [])}

    def save_librarians(self, librarians: dict[str, Librarian]) -> None:
        _atomic_write_json(
            self.librarians_path,
            {"librarians": [lib.to_dict() for lib in sorted(librarians.values(), key=lambda x: x.librarian_id)]},
        )

    def get_librarian(self, librarian_id: str) -> Librarian:
        librarians = self.load_librarians()
        if librarian_id not in librarians:
            raise KeyError(f"unknown librarian: {librarian_id}")
        return librarians[librarian_id]

    # ---- 预约 -------------------------------------------------------------
    def load_reservations(self) -> dict[str, Reservation]:
        raw = _read_json(self.reservations_path, {"reservations": []})
        return {item["reservation_id"]: Reservation.from_dict(item) for item in raw.get("reservations", [])}

    def save_reservations(self, reservations: dict[str, Reservation]) -> None:
        _atomic_write_json(
            self.reservations_path,
            {"reservations": [res.to_dict() for res in sorted(reservations.values(), key=lambda r: r.reservation_id)]},
        )

    def upsert_reservation(self, reservation: Reservation) -> None:
        reservations = self.load_reservations()
        reservations[reservation.reservation_id] = reservation
        self.save_reservations(reservations)

    def get_reservation(self, reservation_id: str) -> Reservation:
        reservations = self.load_reservations()
        if reservation_id not in reservations:
            raise KeyError(f"unknown reservation: {reservation_id}")
        return reservations[reservation_id]

    # ---- 发行席可达性登记（模拟） -----------------------------------------
    def load_issuer_schedule(self) -> dict[str, Any]:
        return _read_json(
            self.registry_path,
            {"issuer_id": "fictional-issuer", "reachable_beats": [], "unreachable_beats": []},
        )

    def save_issuer_schedule(self, schedule: dict[str, Any]) -> None:
        _atomic_write_json(self.registry_path, schedule)
