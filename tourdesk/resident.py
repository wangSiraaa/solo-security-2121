"""驻馆台：持实际看管的读机、馆员演示权限与互不重叠的场次，真实开课。

纪律：

- 预封方案（prestage-basket）：旧读机一次只能给一场课隔离存档；留演示篮前，
  必须先结束仍在进行的自由阅览。
- 具名清单方案（named-list-on-demand）：读机可继续自由阅览用到最后；开课时
  才向发行席取具名清单，发行席当拍不可达则本场改期等待，不得用本地备份顶替。
- 驻馆馆员只能呈现“适用清单已核准”且“本人有权演示”的词条；本地备份表不扩大范围。
- 占位（placeholder）不是已演示；改期重办后原开课联仍须可查。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from reviewdesk.hashing import canonical_hash
from reviewdesk.ledger import append_record
from reviewdesk.probe import run_lookup
from reviewdesk.seals import seal_payload, verify_sealed_payload
from .catalog import BundleCatalog, snapshot_python_tree
from .issuer import IssuerDesk
from .store import (
    MODE_ON_DEMAND,
    MODE_PRESTAGE,
    STATUS_COMPLETED,
    STATUS_PLACEHOLDER,
    STATUS_POSTPONED,
    STATUS_REQUESTED,
    STATUS_STAGED,
    Reservation,
    TOUR_DESK,
    TourStore,
)

SESSIONS_DIR = TOUR_DESK / "sessions"
VOUCHERS_DIR = TOUR_DESK / "vouchers"


class GuardError(PermissionError):
    """开课前守卫不满足（缺词表、越权、空场冲突、发行席不可达等）。"""


def _write_json(path: Path, value: dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def _local_wordlist_hashes(catalog: BundleCatalog) -> set[str]:
    return {w.sha256 for w in catalog.wordlists}


def sessions_overlapping(store: TourStore, room_id: str, beat: int) -> list[Reservation]:
    """同读机、同拍且占用隔离存档位的活跃场次（自由阅览或已就位巡讲）。"""
    overlapping = []
    for reservation in store.load_reservations().values():
        if reservation.room_id != room_id or reservation.beat != beat:
            continue
        if reservation.status in (STATUS_STAGED, STATUS_COMPLETED):
            overlapping.append(reservation)
    return overlapping


def assert_room_free(store: TourStore, room_id: str, beat: int) -> None:
    conflicts = sessions_overlapping(store, room_id, beat)
    if conflicts:
        ids = ", ".join(r.reservation_id for r in conflicts)
        raise GuardError(f"room {room_id} beat {beat} already has an isolated session: {ids}")


# ---------------------------------------------------------------------------
# 方案一：课前预封演示篮
# ---------------------------------------------------------------------------
def stage_basket(
    store: TourStore,
    catalog: BundleCatalog,
    reservation: Reservation,
    applicability_list: dict[str, Any],
) -> dict[str, Any]:
    if reservation.mode != MODE_PRESTAGE:
        raise GuardError(f"reservation {reservation.reservation_id} is not a prestage reservation")
    room = store.get_room(reservation.room_id)
    # 旧读机一次只能隔离存档一场：留篮前必须先结束仍在进行的自由阅览。
    if room.free_reading_active:
        raise GuardError(
            f"cannot stage basket on {room.room_id}: free reading still active; end/isolate it first"
        )
    assert_room_free(store, room.room_id, reservation.beat)
    if not verify_sealed_payload(applicability_list).get("ok"):
        raise GuardError("applicability list signature invalid")

    basket_words = list(applicability_list["approved_word_ids"])
    required = set(w["sha256"] for w in applicability_list["required_local_wordlists"])
    present = _local_wordlist_hashes(catalog)
    missing = sorted(required - present)
    if missing:
        raise GuardError(f"cannot stage basket: required endorsed wordlists missing: {missing}")

    room.basket_staged = True
    rooms = store.load_rooms()
    rooms[room.room_id] = room
    store.save_rooms(rooms)

    reservation.status = STATUS_STAGED
    store.upsert_reservation(reservation)
    basket = {
        "basket_id": f"BASKET-{reservation.reservation_id}",
        "reservation_id": reservation.reservation_id,
        "room_id": room.room_id,
        "word_ids": basket_words,
        "wordlist_sha256": sorted(required),
        "staged_at_beat": reservation.beat,
        "free_reading_ended_before_staging": True,
    }
    append_record("tour_basket_staged", basket, case_id=reservation.reservation_id)
    return basket


def end_free_reading(store: TourStore, room_id: str) -> None:
    rooms = store.load_rooms()
    room = rooms[room_id]
    room.free_reading_active = False
    store.save_rooms(rooms)
    append_record("tour_free_reading_ended", {"room_id": room_id}, case_id=f"FREE-READING-{room_id}")


# ---------------------------------------------------------------------------
# 方案二：开课时取具名清单
# ---------------------------------------------------------------------------
def acquire_named_permit(
    store: TourStore,
    reservation: Reservation,
    applicability_list: dict[str, Any],
    issuer: IssuerDesk,
) -> dict[str, Any]:
    if reservation.mode != MODE_ON_DEMAND:
        raise GuardError(f"reservation {reservation.reservation_id} is not an on-demand reservation")
    assert_room_free(store, reservation.room_id, reservation.beat)
    permit_id = f"PERMIT-{reservation.reservation_id}"
    # 发行席当拍不可达 -> 本次巡讲等待/改期，不能用本地材料顶替。
    permit = issuer.issue_named_permit(applicability_list, beat=reservation.beat, permit_id=permit_id)
    return permit


def postpone(
    store: TourStore,
    reservation: Reservation,
    *,
    reason: str,
    new_beat: int,
) -> dict[str, Any]:
    """柜员依方案为一方改期并记凭件；原预约保留、原开课联仍可查。"""
    reservation.status = STATUS_POSTPONED
    new_id = f"{reservation.reservation_id}-R{new_beat}"
    reservation.replaced_by = new_id
    store.upsert_reservation(reservation)

    rescheduled = Reservation(
        reservation_id=new_id,
        room_id=reservation.room_id,
        beat=new_beat,
        kind=reservation.kind,
        requested_scope=reservation.requested_scope,
        librarian_id=reservation.librarian_id,
        mode=reservation.mode,
        status=STATUS_REQUESTED,
        replaces=reservation.reservation_id,
        note=f"rescheduled from beat {reservation.beat}: {reason}",
    )
    store.upsert_reservation(rescheduled)
    voucher = seal_payload(
        {
            "voucher_id": f"VOUCHER-{reservation.reservation_id}",
            "reservation_id": reservation.reservation_id,
            "rescheduled_to": new_id,
            "new_beat": new_beat,
            "reason": reason,
            "original_beat": reservation.beat,
            "original_receipt_still_queryable": True,
        }
    )
    _write_json(VOUCHERS_DIR / f"{voucher['voucher_id']}.json", voucher)
    append_record(
        "tour_postponed",
        {"reservation_id": reservation.reservation_id, "rescheduled_to": new_id, "reason": reason},
        case_id=reservation.reservation_id,
    )
    return {"voucher": voucher, "rescheduled": rescheduled}


# ---------------------------------------------------------------------------
# 真实开课：在实际读机上逐词离线跑，固化开课联
# ---------------------------------------------------------------------------
def _guard_session(
    store: TourStore,
    catalog: BundleCatalog,
    reservation: Reservation,
    librarian_id: str,
    permit: dict[str, Any],
) -> dict[str, Any]:
    librarian = store.get_librarian(librarian_id)
    room = store.get_room(reservation.room_id)
    problems: list[str] = []

    if librarian.room_id != room.room_id:
        problems.append(f"librarian {librarian_id} does not guard room {room.room_id}")
    if not librarian.can_demo(reservation.requested_scope):
        problems.append(
            f"librarian {librarian_id} lacks demo scope {reservation.requested_scope} "
            f"(has {librarian.demo_scopes})"
        )

    permit_check = verify_sealed_payload(permit)
    if not permit_check.get("ok"):
        problems.append("permit signature invalid")
    if permit.get("room_id") != room.room_id:
        problems.append("permit is bound to a different room")
    if permit.get("scope") != reservation.requested_scope:
        problems.append("permit scope does not match reservation scope")

    # 就位后核查公布范围：本地词表哈希必须仍是清单要求的那份。
    required = set(permit.get("required_local_wordlist_sha256", []))
    present = _local_wordlist_hashes(catalog)
    missing = sorted(required - present)
    if missing:
        problems.append(f"required endorsed wordlists absent on reader: {missing}")

    approved = set(permit.get("approved_word_ids", []))
    if catalog.entrypoint != permit.get("entrypoint"):
        problems.append("actual entrypoint differs from permit entrypoint")
    if catalog.entrypoint_module_sha256 != permit.get("entrypoint_module_sha256"):
        problems.append("actual entrypoint module hash differs from permit")

    return {
        "ok": not problems,
        "problems": problems,
        "approved_word_ids": sorted(approved),
        "missing_wordlist_sha256": missing,
    }


def run_session(
    store: TourStore,
    catalog: BundleCatalog,
    reservation: Reservation,
    *,
    librarian_id: str,
    permit: dict[str, Any],
    cabinet_state: Path | None = None,
) -> dict[str, Any]:
    guard = _guard_session(store, catalog, reservation, librarian_id, permit)
    if not guard["ok"]:
        # 守卫拒绝：把场次落成占位，明确“未演示”，避免被误当成已开课。
        reservation.status = STATUS_PLACEHOLDER
        store.upsert_reservation(reservation)
        append_record(
            "tour_session_refused",
            {"reservation_id": reservation.reservation_id, "problems": guard["problems"]},
            case_id=reservation.reservation_id,
        )
        raise GuardError("; ".join(guard["problems"]))

    approved = set(guard["approved_word_ids"])
    if not approved:
        raise GuardError("permit approves no word ids; an empty session cannot be a demonstrated course")
    install_path = Path(catalog.install_path)
    python_tree = snapshot_python_tree(install_path)
    observations = []
    presented: list[str] = []
    unapproved_attempts: list[str] = []

    for word_id in sorted(approved):
        # 最后一道闸：本地备份表不能扩大范围，未核准词号绝不送进解析。
        if word_id not in catalog.endorsed_legacy_ids():
            unapproved_attempts.append(word_id)
            continue
        run = run_lookup(install_path, word_id, mode="old-id", offline=True)
        parsed = run.get("json") or {}
        ok = run["returncode"] == 0 and parsed.get("status") == "ok" and parsed.get("egress_performed") is False
        observations.append(
            {
                "word_id": word_id,
                "returncode": run["returncode"],
                "status": parsed.get("status"),
                "canonical": parsed.get("canonical"),
                "egress_performed": parsed.get("egress_performed"),
                "pass": ok,
            }
        )
        if ok:
            presented.append(word_id)

    all_pass = bool(observations) and all(item["pass"] for item in observations) and not unapproved_attempts
    receipt_payload = {
        "receipt_id": f"RECEIPT-{reservation.reservation_id}",
        "reservation_id": reservation.reservation_id,
        "room_id": reservation.room_id,
        "classroom_id": catalog.classroom_id,
        "librarian_id": librarian_id,
        "beat": reservation.beat,
        "scope": reservation.requested_scope,
        "permit_id": permit.get("permit_id"),
        "approved_word_ids": sorted(approved),
        "presented_word_ids": presented,
        "unapproved_attempts": unapproved_attempts,
        "entrypoint": catalog.entrypoint,
        "entrypoint_module_sha256": catalog.entrypoint_module_sha256,
        "python_tree_sha256": canonical_hash(python_tree),
        "local_wordlist_sha256": sorted(_local_wordlist_hashes(catalog)),
        "observations": observations,
        "no_unapproved_content": not unapproved_attempts and set(presented) <= approved,
        "status": STATUS_COMPLETED if all_pass else STATUS_PLACEHOLDER,
        "verdict": "SESSION_RUNNABLE_AND_COMPLETED" if all_pass else "NOT_DEMONSTRATED_PLACEHOLDER_ONLY",
    }
    receipt = seal_payload(receipt_payload)
    _write_json(SESSIONS_DIR / f"{receipt['receipt_id']}.json", receipt)

    reservation.status = receipt_payload["status"]
    store.upsert_reservation(reservation)
    append_record(
        "tour_session",
        {
            "reservation_id": reservation.reservation_id,
            "receipt_id": receipt["receipt_id"],
            "status": receipt_payload["status"],
            "presented": presented,
        },
        case_id=reservation.reservation_id,
    )
    return receipt


def load_receipt(receipt_id: str) -> dict[str, Any]:
    path = SESSIONS_DIR / f"{receipt_id}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def find_receipt_for_reservation(reservation_id: str) -> dict[str, Any] | None:
    """报名人凭预约号查开课联；改期后的新场次与原场次都能定位。"""
    path = SESSIONS_DIR / f"RECEIPT-{reservation_id}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return None
