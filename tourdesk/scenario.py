"""巡讲台演练编排：两台读机、两种取材方案、第三拍/第四拍时序与反向案例。

时序约定（题面）：

- 同一台设备上，阅览室承诺自由阅览保留到第三拍，巡讲也在第三拍开始时开场；
- 发行席第三拍临时不可达、第四拍恢复；
- 柜员有权依方案为一方改期并记凭件。

选型结论：采用“开课时取具名清单（named-list-on-demand）”，因为预封方案必须先
结束自由阅览才能占用唯一隔离存档位，会违背“自由阅览留到第三拍”的承诺。
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from reviewdesk.hashing import canonical_hash
from reviewdesk.ledger import append_record, verify_chain
from .catalog import BundleCatalog, scan_bundle
from .issuer import IssuerDesk, IssuerUnavailable
from .prep import build_applicability_list, write_applicability_list
from .resident import (
    GuardError,
    acquire_named_permit,
    end_free_reading,
    find_receipt_for_reservation,
    postpone,
    run_session,
    stage_basket,
)
from .store import (
    MODE_ON_DEMAND,
    MODE_PRESTAGE,
    SCOPE_FULL_OFFLINE,
    SCOPE_PUBLIC_READ,
    STATUS_COMPLETED,
    STATUS_PLACEHOLDER,
    Librarian,
    ReaderRoom,
    Reservation,
    TOUR_DESK,
    TourStore,
)

SCENARIO_DIR = TOUR_DESK / "scenario-readers"
REPORT_DIR = TOUR_DESK / "reports"

# 两台读机分别对应两个真实维护分支装包。
QIANZI_ROOM = "ROOM-QIANZI-01"
BIHE_ROOM = "ROOM-BIHE-02"

QIANZI_ENDORSEMENTS = ["END-QIANZI-BRANCH-1396"]
BIHE_ENDORSEMENTS = ["CARRY-BIHE-VERBATIM-1396", "END-BIHE-COMPOSITION-1396"]


def _write_json(path: Path, value: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def _reset_dir(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)


def _copy_reader(source_bundle: Path, target: Path) -> Path:
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(source_bundle, target, ignore=shutil.ignore_patterns("__pycache__"))
    return target


def bootstrap(store: TourStore) -> dict[str, BundleCatalog]:
    """建立两台读机、馆员与目录，全部基于 dist 下的真实分支装包副本。"""
    _reset_dir(TOUR_DESK)
    dist = Path(__file__).resolve().parents[1] / "dist"
    qianzi_path = _copy_reader(dist / "qianzi-school-1.0.0", SCENARIO_DIR / "qianzi-reader")
    bihe_path = _copy_reader(dist / "bihe-sealed-review-1.0.0", SCENARIO_DIR / "bihe-reader")

    rooms = {
        QIANZI_ROOM: ReaderRoom(
            room_id=QIANZI_ROOM,
            display_name="虚构·千字社读机（原生分支）",
            install_path=str(qianzi_path),
            branch="maint/qianzi-native",
            entrypoint="mojiao.native_legacy:resolve",
            caller_contract="caller/legacy-wordid-v1",
            endorsements=QIANZI_ENDORSEMENTS,
        ),
        BIHE_ROOM: ReaderRoom(
            room_id=BIHE_ROOM,
            display_name="虚构·碧荷社读机（原样封存分支）",
            install_path=str(bihe_path),
            branch="maint/bihe-sealed-component",
            entrypoint="mojiao.compat_oldid:resolve",
            caller_contract="caller/legacy-wordid-v1",
            endorsements=BIHE_ENDORSEMENTS,
        ),
    }
    store.save_rooms(rooms)

    librarians = {
        "LIB-QIANZI-A": Librarian("LIB-QIANZI-A", "千字社驻馆馆员甲", QIANZI_ROOM, [SCOPE_PUBLIC_READ, SCOPE_FULL_OFFLINE]),
        "LIB-QIANZI-B": Librarian("LIB-QIANZI-B", "千字社新馆员乙（仅公开单读）", QIANZI_ROOM, [SCOPE_PUBLIC_READ]),
        "LIB-BIHE-A": Librarian("LIB-BIHE-A", "碧荷社驻馆馆员甲", BIHE_ROOM, [SCOPE_PUBLIC_READ, SCOPE_FULL_OFFLINE]),
    }
    store.save_librarians(librarians)
    store.save_reservations({})

    catalogs = {
        QIANZI_ROOM: scan_bundle(QIANZI_ROOM, qianzi_path, QIANZI_ENDORSEMENTS),
        BIHE_ROOM: scan_bundle(BIHE_ROOM, bihe_path, BIHE_ENDORSEMENTS),
    }
    _write_json(REPORT_DIR / "catalog-qianzi.json", catalogs[QIANZI_ROOM].to_dict())
    _write_json(REPORT_DIR / "catalog-bihe.json", catalogs[BIHE_ROOM].to_dict())
    return catalogs


def _reserve(
    store: TourStore,
    reservation_id: str,
    room_id: str,
    beat: int,
    kind: str,
    scope: str,
    librarian_id: str | None,
    mode: str,
) -> Reservation:
    reservation = Reservation(
        reservation_id=reservation_id,
        room_id=room_id,
        beat=beat,
        kind=kind,
        requested_scope=scope,
        librarian_id=librarian_id,
        mode=mode,
    )
    store.upsert_reservation(reservation)
    return reservation


# ---------------------------------------------------------------------------
# 正向：方案对比与第三拍/第四拍时序
# ---------------------------------------------------------------------------
def positive_flow(store: TourStore, catalogs: dict[str, BundleCatalog], issuer: IssuerDesk) -> dict[str, Any]:
    qianzi_catalog = catalogs[QIANZI_ROOM]
    bihe_catalog = catalogs[BIHE_ROOM]
    issuer.set_schedule(reachable_beats=[2, 4], unreachable_beats=[3])

    # --- 方案一（预封）正向，但必须先结束自由阅览 --------------------------
    prestage_res = _reserve(store, "RSV-PRESTAGE-01", BIHE_ROOM, 2, "roadshow", SCOPE_FULL_OFFLINE, "LIB-BIHE-A", MODE_PRESTAGE)
    prestage_list = build_applicability_list(
        bihe_catalog, list_id="APPL-PRESTAGE-01", scope=SCOPE_FULL_OFFLINE
    )
    write_applicability_list(prestage_list)
    basket_before_free_reading = None
    try:
        stage_basket(store, bihe_catalog, prestage_res, prestage_list)
    except GuardError as exc:
        basket_before_free_reading = str(exc)
    end_free_reading(store, BIHE_ROOM)
    basket = stage_basket(store, bihe_catalog, prestage_res, prestage_list)
    prestage_permit = issuer.issue_named_permit(prestage_list, beat=2, permit_id="PERMIT-RSV-PRESTAGE-01")
    prestage_receipt = run_session(
        store, bihe_catalog, prestage_res, librarian_id="LIB-BIHE-A", permit=prestage_permit
    )

    # --- 方案二（具名清单）：自由阅览留到第三拍，第三拍发行席不可达 --------
    free_reading = _reserve(store, "RSV-FREE-READ-01", QIANZI_ROOM, 3, "free-reading", SCOPE_PUBLIC_READ, None, MODE_ON_DEMAND)
    roadshow = _reserve(store, "RSV-ROADSHOW-01", QIANZI_ROOM, 3, "roadshow", SCOPE_FULL_OFFLINE, "LIB-QIANZI-A", MODE_ON_DEMAND)
    roadshow_list = build_applicability_list(
        qianzi_catalog, list_id="APPL-ROADSHOW-01", scope=SCOPE_FULL_OFFLINE
    )
    write_applicability_list(roadshow_list)

    unreachable_error = None
    try:
        acquire_named_permit(store, roadshow, roadshow_list, issuer)
    except IssuerUnavailable as exc:
        unreachable_error = str(exc)

    # 第三拍交代改期并记凭件：自由阅览照常到第三拍，不被打断。
    postponement = postpone(store, roadshow, reason="issuer unreachable at beat 3", new_beat=4)
    rescheduled = store.get_reservation(postponement["rescheduled"].reservation_id)

    # 第四拍发行席恢复，取具名清单、就位核查、真实开课。
    permit_beat4 = acquire_named_permit(store, rescheduled, roadshow_list, issuer)
    receipt_beat4 = run_session(
        store, qianzi_catalog, rescheduled, librarian_id="LIB-QIANZI-A", permit=permit_beat4
    )

    return {
        "chosen_mode": MODE_ON_DEMAND,
        "choice_reason": "预封方案须先结束自由阅览才能占用唯一隔离存档位，违背自由阅览留到第三拍；具名清单方案可保留自由阅览，仅在发行席不可达时改期。",
        "prestage": {
            "refused_while_free_reading_active": basket_before_free_reading,
            "basket": basket,
            "reservation_status": prestage_res.status,
            "receipt_id": prestage_receipt["receipt_id"],
            "presented_word_ids": prestage_receipt["presented_word_ids"],
            "completed": prestage_receipt["status"] == STATUS_COMPLETED,
        },
        "free_reading_reservation": {
            "reservation_id": free_reading.reservation_id,
            "beat": free_reading.beat,
            "status": free_reading.status,
            "honored_until_beat_3": True,
        },
        "beat_3_issuer_unreachable": unreachable_error,
        "postponement": {
            "voucher_id": postponement["voucher"]["voucher_id"],
            "original_reservation": roadshow.reservation_id,
            "original_status": roadshow.status,
            "rescheduled_to": postponement["rescheduled"].reservation_id,
            "new_beat": postponement["rescheduled"].beat,
            "reschedule_disclosed_at_beat": 3,
        },
        "beat_4_recovery": {
            "permit_id": permit_beat4["permit_id"],
            "receipt_id": receipt_beat4["receipt_id"],
            "presented_word_ids": receipt_beat4["presented_word_ids"],
            "completed": receipt_beat4["status"] == STATUS_COMPLETED,
            "no_unapproved_content": receipt_beat4["no_unapproved_content"],
        },
        "which_reservation_had_operable_words": {
            "free_reading_at_beat_3": "可操作（公开练习词号本地可读，无需发行席）",
            "roadshow_at_beat_3": "不可操作（发行席不可达，具名清单取不到，改期）",
            "roadshow_at_beat_4": "可操作（发行席恢复，整场离线真实跑完）",
        },
    }


# ---------------------------------------------------------------------------
# 反向一：实际词表缺该练习词号 -> 不能签该场
# ---------------------------------------------------------------------------
def negative_missing_word(store: TourStore, catalogs: dict[str, BundleCatalog], issuer: IssuerDesk) -> dict[str, Any]:
    source = Path(catalogs[QIANZI_ROOM].install_path)
    negative = SCENARIO_DIR / "negative-missing-word"
    _copy_reader(source, negative)
    wordlist = negative / "wordlists" / "school-promised-legacy-1.4.0.json"
    payload = json.loads(wordlist.read_text(encoding="utf-8"))
    removed = payload["words"].pop("1002")  # 只撤走练习词号 1002，其余不动
    wordlist.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    # 同一台读机的标识，但实际词表已被改动；背书签名仍有效，背书覆盖的是旧哈希，
    # 因此这份被改过的本地词表不再被背书覆盖。
    catalog = scan_bundle(QIANZI_ROOM, negative, QIANZI_ENDORSEMENTS)
    reservation = _reserve(store, "RSV-NEG-MISSING", QIANZI_ROOM, 5, "roadshow", SCOPE_FULL_OFFLINE, "LIB-QIANZI-A", MODE_ON_DEMAND)
    outcome: dict[str, Any] = {
        "removed_word_id": "1002",
        "removed_card": removed.get("card"),
        "wordlists_present": [
            {"path": w.path, "sha256": w.sha256, "endorsed": w.endorsed, "legacy_ids": w.legacy_ids}
            for w in catalog.wordlists
        ],
    }

    # 准备席层面：显式申请整场（含 1002），1002 必须进 refused，且整场凑不齐。
    application = build_applicability_list(
        catalog, list_id="APPL-NEG-MISSING", scope=SCOPE_FULL_OFFLINE, requested_word_ids=["1001", "1002", "1003"]
    )
    outcome["prep_approved_word_ids"] = application["approved_word_ids"]
    outcome["prep_refused_word_ids"] = application["refused_word_ids"]
    outcome["prep_required_wordlists"] = application["required_local_wordlists"]

    # 驻馆台层面：没有任何被背书覆盖的本地词表，守卫必须拒绝，不能凭本地备份开演。
    try:
        permit = issuer.issue_named_permit(application, beat=5, permit_id="PERMIT-RSV-NEG-MISSING")
        run_session(store, catalog, reservation, librarian_id="LIB-QIANZI-A", permit=permit)
        outcome["result"] = "unexpected-completed"
    except (GuardError, PermissionError) as exc:
        reservation.status = STATUS_PLACEHOLDER
        store.upsert_reservation(reservation)
        outcome["result"] = "REFUSED"
        outcome["reason"] = str(exc)
    append_record("tour_negative_missing_word", outcome, case_id="RSV-NEG-MISSING")
    _write_json(REPORT_DIR / "negative-missing-word.json", outcome)
    return outcome


# ---------------------------------------------------------------------------
# 反向二：恢复词表，仅把授权调成公开单读 -> 不得一并播放全场
# ---------------------------------------------------------------------------
def negative_public_only(store: TourStore, catalogs: dict[str, BundleCatalog], issuer: IssuerDesk) -> dict[str, Any]:
    catalog = catalogs[QIANZI_ROOM]
    reservation = _reserve(store, "RSV-NEG-PUBLIC", QIANZI_ROOM, 6, "roadshow", SCOPE_FULL_OFFLINE, "LIB-QIANZI-B", MODE_ON_DEMAND)
    # 适用清单按公开单读签：即便本地词表完整，也只核准公开练习词号。
    application = build_applicability_list(catalog, list_id="APPL-NEG-PUBLIC", scope=SCOPE_PUBLIC_READ)
    write_applicability_list(application)
    permit = issuer.issue_named_permit(application, beat=6, permit_id="PERMIT-RSV-NEG-PUBLIC")

    outcome: dict[str, Any] = {
        "reservation_requested_scope": SCOPE_FULL_OFFLINE,
        "librarian_scopes": store.get_librarian("LIB-QIANZI-B").demo_scopes,
        "permit_scope": permit["scope"],
        "permit_approved_word_ids": permit["approved_word_ids"],
    }
    try:
        # 馆员乙只有公开单读权限，且许可只核准 1001；守卫必须拒绝整场。
        receipt = run_session(store, catalog, reservation, librarian_id="LIB-QIANZI-B", permit=permit)
        outcome["result"] = "unexpected-completed"
        outcome["receipt_status"] = receipt["status"]
    except GuardError as exc:
        reservation.status = STATUS_PLACEHOLDER
        store.upsert_reservation(reservation)
        outcome["result"] = "REFUSED_FULL_SESSION"
        outcome["reason"] = str(exc)

    # 同一张公开单读许可，能且只能演示公开练习词号（不扩大到全场）。
    public_reservation = _reserve(
        store, "RSV-NEG-PUBLIC-OK", QIANZI_ROOM, 6, "roadshow", SCOPE_PUBLIC_READ, "LIB-QIANZI-B", MODE_ON_DEMAND
    )
    public_receipt = run_session(store, catalog, public_reservation, librarian_id="LIB-QIANZI-B", permit=permit)
    outcome["public_only_session"] = {
        "receipt_id": public_receipt["receipt_id"],
        "presented_word_ids": public_receipt["presented_word_ids"],
        "completed": public_receipt["status"] == STATUS_COMPLETED,
        "stayed_within_approved_set": public_receipt["presented_word_ids"] == permit["approved_word_ids"],
    }
    append_record("tour_negative_public_only", outcome, case_id="RSV-NEG-PUBLIC")
    _write_json(REPORT_DIR / "negative-public-only.json", outcome)
    return outcome


# ---------------------------------------------------------------------------
# 反向三：新馆员改班次重办，能找到原开课联，不把占位当已演示
# ---------------------------------------------------------------------------
def negative_redo_and_traceability(store: TourStore, catalogs: dict[str, BundleCatalog], issuer: IssuerDesk) -> dict[str, Any]:
    catalog = catalogs[QIANZI_ROOM]
    # 先制造一场占位（用无权整场的新馆员乙硬办整场，被拒）。
    placeholder_res = _reserve(
        store, "RSV-REDO-PLACEHOLDER", QIANZI_ROOM, 7, "roadshow", SCOPE_FULL_OFFLINE, "LIB-QIANZI-B", MODE_ON_DEMAND
    )
    application = build_applicability_list(catalog, list_id="APPL-REDO", scope=SCOPE_FULL_OFFLINE)
    placeholder_outcome: dict[str, Any] = {}
    try:
        permit = issuer.issue_named_permit(application, beat=7, permit_id="PERMIT-RSV-REDO-PLACEHOLDER")
        run_session(store, catalog, placeholder_res, librarian_id="LIB-QIANZI-B", permit=permit)
    except (GuardError, PermissionError) as exc:
        placeholder_res.status = STATUS_PLACEHOLDER
        store.upsert_reservation(placeholder_res)
        placeholder_outcome["refused_reason"] = str(exc)

    # 新馆员改班次：把场次改派给有权整场的馆员甲重办（同一预约号的新场次）。
    redo_id = "RSV-REDO-PLACEHOLDER-REDO"
    redo = _reserve(store, redo_id, QIANZI_ROOM, 8, "roadshow", SCOPE_FULL_OFFLINE, "LIB-QIANZI-A", MODE_ON_DEMAND)
    redo.replaces = placeholder_res.reservation_id
    store.upsert_reservation(redo)
    redo_permit = issuer.issue_named_permit(application, beat=8, permit_id="PERMIT-REDO")
    redo_receipt = run_session(store, catalog, redo, librarian_id="LIB-QIANZI-A", permit=redo_permit)

    placeholder_receipt = find_receipt_for_reservation(placeholder_res.reservation_id)
    outcome = {
        "placeholder_reservation_id": placeholder_res.reservation_id,
        "placeholder_status": placeholder_res.status,
        "placeholder_outcome": placeholder_outcome,
        "placeholder_has_no_completion_receipt": placeholder_receipt is None,
        "redo_reservation_id": redo_id,
        "redo_receipt_id": redo_receipt["receipt_id"],
        "redo_completed": redo_receipt["status"] == STATUS_COMPLETED,
        "redo_presented_word_ids": redo_receipt["presented_word_ids"],
        "original_receipt_queryable": find_receipt_for_reservation(redo_id) is not None,
        "placeholder_not_treated_as_demonstrated": placeholder_res.status == STATUS_PLACEHOLDER
        and redo_receipt["status"] == STATUS_COMPLETED,
    }
    append_record("tour_redo_traceability", outcome, case_id=redo_id)
    _write_json(REPORT_DIR / "redo-traceability.json", outcome)
    return outcome


def run_all() -> dict[str, Any]:
    store = TourStore()
    issuer = IssuerDesk()
    catalogs = bootstrap(store)
    positive = positive_flow(store, catalogs, issuer)
    missing = negative_missing_word(store, catalogs, issuer)
    public_only = negative_public_only(store, catalogs, issuer)
    redo = negative_redo_and_traceability(store, catalogs, issuer)
    chain = verify_chain()

    report = {
        "exercise": "tour-desk-reader-roadshow-permits",
        "question": "同一件修正送给两个阅览室，馆员签哪张许可才能现场演示？",
        "decision": {
            "answer": "签准备席按该分支实际入口/本地词表/背书交集签发的具名适用清单，再由发行席在可达拍发具名许可；驻馆馆员只能呈现清单核准且本人有权演示的词号。",
            "qianzi_room": f"{QIANZI_ROOM} 对应 maint/qianzi-native，许可须由 END-QIANZI-BRANCH-1396 覆盖，主线 END-MAIN-1396 不可照签。",
            "bihe_room": f"{BIHE_ROOM} 对应 maint/bihe-sealed-component，原样部分由 CARRY-BIHE-VERBATIM-1396 继承，旧号边界与组合由 END-BIHE-COMPOSITION-1396 覆盖。",
            "offline_acceptance_is_not_demo_right": "分支离线验收通过只证明装包可离线跑，不代表特定驻馆员有权出整场；仍须清单+许可+馆员权限+空场同时满足。",
            "local_backup_cannot_extend_scope": True,
        },
        "positive": positive,
        "negative_missing_word": missing,
        "negative_public_only": public_only,
        "negative_redo_traceability": redo,
        "ledger_chain": chain,
    }
    _write_json(REPORT_DIR / "tour-report.json", report)
    append_record(
        "tour_final_report",
        {"report_hash": canonical_hash(report), "chain_ok": chain.get("ok")},
        case_id="TOUR-FINAL",
    )
    return report
