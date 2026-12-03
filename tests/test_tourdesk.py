"""巡讲台规则测试：许可、空场、两种取材方案、节拍改期与三个反向案例。

这些测试在临时目录里建立独立 TourStore/IssuerDesk，读机则复制 dist 下的真实
分支装包，因此既能跑真实离线子进程，又不污染 ``tour-desk/`` 演练产物。
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tourdesk.catalog import scan_bundle
from tourdesk.issuer import IssuerDesk, IssuerUnavailable
from tourdesk.prep import build_applicability_list
from tourdesk.resident import (
    GuardError,
    acquire_named_permit,
    end_free_reading,
    find_receipt_for_reservation,
    postpone,
    run_session,
    stage_basket,
)
from tourdesk.scenario import (
    BIHE_ENDORSEMENTS,
    BIHE_ROOM,
    QIANZI_ENDORSEMENTS,
    QIANZI_ROOM,
    run_all,
)
from tourdesk.store import (
    MODE_ON_DEMAND,
    MODE_PRESTAGE,
    SCOPE_FULL_OFFLINE,
    SCOPE_PUBLIC_READ,
    STATUS_COMPLETED,
    STATUS_PLACEHOLDER,
    STATUS_POSTPONED,
    STATUS_STAGED,
    Librarian,
    ReaderRoom,
    Reservation,
    TourStore,
)

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"


class TourDeskTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.store = TourStore(base=self.tmp / "tour-desk")
        self.issuer = IssuerDesk(base=self.tmp / "tour-desk")
        self.issuer.set_schedule(reachable_beats=[2, 4, 5, 6, 8], unreachable_beats=[3, 7])

        qianzi = self.tmp / "readers" / "qianzi"
        bihe = self.tmp / "readers" / "bihe"
        self._copy(DIST / "qianzi-school-1.0.0", qianzi)
        self._copy(DIST / "bihe-sealed-review-1.0.0", bihe)
        self.qianzi_path = qianzi
        self.bihe_path = bihe

        self.store.save_rooms(
            {
                QIANZI_ROOM: ReaderRoom(
                    QIANZI_ROOM, "千字读机", str(qianzi), "maint/qianzi-native",
                    "mojiao.native_legacy:resolve", "caller/legacy-wordid-v1", QIANZI_ENDORSEMENTS,
                ),
                BIHE_ROOM: ReaderRoom(
                    BIHE_ROOM, "碧荷读机", str(bihe), "maint/bihe-sealed-component",
                    "mojiao.compat_oldid:resolve", "caller/legacy-wordid-v1", BIHE_ENDORSEMENTS,
                ),
            }
        )
        self.store.save_librarians(
            {
                "LIB-A": Librarian("LIB-A", "甲", QIANZI_ROOM, [SCOPE_PUBLIC_READ, SCOPE_FULL_OFFLINE]),
                "LIB-B": Librarian("LIB-B", "新馆员乙", QIANZI_ROOM, [SCOPE_PUBLIC_READ]),
                "LIB-C": Librarian("LIB-C", "碧荷甲", BIHE_ROOM, [SCOPE_PUBLIC_READ, SCOPE_FULL_OFFLINE]),
            }
        )
        self.qianzi = scan_bundle(QIANZI_ROOM, qianzi, QIANZI_ENDORSEMENTS)
        self.bihe = scan_bundle(BIHE_ROOM, bihe, BIHE_ENDORSEMENTS)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    @staticmethod
    def _copy(source: Path, target: Path) -> None:
        import shutil

        shutil.copytree(source, target, ignore=shutil.ignore_patterns("__pycache__"))

    def reserve(self, rid: str, room: str, beat: int, scope: str, librarian: str | None, mode: str) -> Reservation:
        kind = "free-reading" if scope == SCOPE_PUBLIC_READ and librarian is None else "roadshow"
        reservation = Reservation(rid, room, beat, kind, scope, librarian, mode)
        self.store.upsert_reservation(reservation)
        return reservation


class CatalogAndApplicabilityTests(TourDeskTestBase):
    def test_endorsements_verify_against_bundle_public_key_and_cover_words(self) -> None:
        for catalog in (self.qianzi, self.bihe):
            self.assertTrue(all(v["signature_ok"] for v in catalog.endorsement_verification))
            self.assertIn("1001", catalog.endorsed_legacy_ids())
            self.assertEqual({"1001", "1002", "1003"}, catalog.endorsed_legacy_ids())

    def test_qianzi_cannot_use_mainline_endorsement(self) -> None:
        # 千字读机的背书里没有主线 END-MAIN；适用清单只能基于分支背书。
        ids = {doc.get("endorsement_id") for doc in self.qianzi.endorsements}
        self.assertEqual(ids, {"END-QIANZI-BRANCH-1396"})
        self.assertNotIn("END-MAIN-1396", ids)

    def test_public_read_scope_only_approves_public_practice_word(self) -> None:
        full = build_applicability_list(self.qianzi, list_id="A1", scope=SCOPE_FULL_OFFLINE)
        public = build_applicability_list(self.qianzi, list_id="A2", scope=SCOPE_PUBLIC_READ)
        self.assertEqual(full["approved_word_ids"], ["1001", "1002", "1003"])
        self.assertEqual(public["approved_word_ids"], ["1001"])

    def test_requesting_unavailable_word_is_refused_not_silently_dropped(self) -> None:
        application = build_applicability_list(
            self.qianzi, list_id="A3", scope=SCOPE_FULL_OFFLINE, requested_word_ids=["1001", "9999"]
        )
        self.assertEqual(application["approved_word_ids"], ["1001"])
        self.assertEqual(application["refused_word_ids"], ["9999"])


class PrestageModeTests(TourDeskTestBase):
    def test_basket_refused_while_free_reading_active_then_runs_after_ending_it(self) -> None:
        reservation = self.reserve("RSV-P", BIHE_ROOM, 2, SCOPE_FULL_OFFLINE, "LIB-C", MODE_PRESTAGE)
        application = build_applicability_list(self.bihe, list_id="AP", scope=SCOPE_FULL_OFFLINE)

        with self.assertRaises(GuardError):
            stage_basket(self.store, self.bihe, reservation, application)
        self.assertTrue(self.store.get_room(BIHE_ROOM).free_reading_active)

        end_free_reading(self.store, BIHE_ROOM)
        basket = stage_basket(self.store, self.bihe, reservation, application)
        self.assertEqual(basket["word_ids"], ["1001", "1002", "1003"])
        self.assertEqual(reservation.status, STATUS_STAGED)

        permit = self.issuer.issue_named_permit(application, beat=2, permit_id="PM-P")
        receipt = run_session(self.store, self.bihe, reservation, librarian_id="LIB-C", permit=permit)
        self.assertEqual(receipt["status"], STATUS_COMPLETED)
        self.assertEqual(receipt["presented_word_ids"], ["1001", "1002", "1003"])


class OnDemandModeAndBeatTests(TourDeskTestBase):
    def test_free_reading_survives_to_beat_3_while_roadshow_postpones_to_beat_4(self) -> None:
        # 自由阅览与巡讲都在第三拍；自由阅览不需要发行席。
        free_reading = self.reserve("RSV-FR", QIANZI_ROOM, 3, SCOPE_PUBLIC_READ, None, MODE_ON_DEMAND)
        roadshow = self.reserve("RSV-RS", QIANZI_ROOM, 3, SCOPE_FULL_OFFLINE, "LIB-A", MODE_ON_DEMAND)
        application = build_applicability_list(self.qianzi, list_id="AR", scope=SCOPE_FULL_OFFLINE)

        self.assertTrue(self.store.get_room(QIANZI_ROOM).free_reading_active)
        with self.assertRaises(IssuerUnavailable):
            acquire_named_permit(self.store, roadshow, application, self.issuer)

        postponement = postpone(self.store, roadshow, reason="issuer unreachable at beat 3", new_beat=4)
        self.assertEqual(roadshow.status, STATUS_POSTPONED)
        # 自由阅览未被打断，仍保留到第三拍。
        self.assertTrue(self.store.get_room(QIANZI_ROOM).free_reading_active)
        self.assertEqual(free_reading.status, "requested")

        rescheduled = self.store.get_reservation(postponement["rescheduled"].reservation_id)
        self.assertEqual(rescheduled.beat, 4)
        permit = acquire_named_permit(self.store, rescheduled, application, self.issuer)
        receipt = run_session(self.store, self.qianzi, rescheduled, librarian_id="LIB-A", permit=permit)
        self.assertEqual(receipt["status"], STATUS_COMPLETED)
        self.assertTrue(receipt["no_unapproved_content"])
        # 报名人凭新预约号能查到开课联；原预约号没有被冒领成已开课。
        self.assertIsNotNone(find_receipt_for_reservation(rescheduled.reservation_id))
        self.assertIsNone(find_receipt_for_reservation(roadshow.reservation_id))

    def test_overlapping_isolated_sessions_on_same_reader_are_rejected(self) -> None:
        first = self.reserve("RSV-1", QIANZI_ROOM, 4, SCOPE_FULL_OFFLINE, "LIB-A", MODE_ON_DEMAND)
        application = build_applicability_list(self.qianzi, list_id="AO", scope=SCOPE_FULL_OFFLINE)
        permit1 = acquire_named_permit(self.store, first, application, self.issuer)
        run_session(self.store, self.qianzi, first, librarian_id="LIB-A", permit=permit1)

        second = self.reserve("RSV-2", QIANZI_ROOM, 4, SCOPE_FULL_OFFLINE, "LIB-A", MODE_ON_DEMAND)
        with self.assertRaises(GuardError):
            acquire_named_permit(self.store, second, application, self.issuer)


class NegativeRuleTests(TourDeskTestBase):
    def test_missing_practice_word_cannot_sign_session(self) -> None:
        import shutil

        broken = self.tmp / "readers" / "broken"
        self._copy(self.qianzi_path, broken)
        wordlist = broken / "wordlists" / "school-promised-legacy-1.4.0.json"
        payload = json.loads(wordlist.read_text(encoding="utf-8"))
        payload["words"].pop("1002")
        wordlist.write_text(json.dumps(payload, ensure_ascii=False))
        catalog = scan_bundle(QIANZI_ROOM, broken, QIANZI_ENDORSEMENTS)

        application = build_applicability_list(
            catalog, list_id="AB", scope=SCOPE_FULL_OFFLINE, requested_word_ids=["1001", "1002", "1003"]
        )
        # 词表哈希一变，整张表失去背书覆盖，所有词号都进 refused。
        self.assertEqual(application["approved_word_ids"], [])
        self.assertEqual(set(application["refused_word_ids"]), {"1001", "1002", "1003"})
        reservation = self.reserve("RSV-MISS", QIANZI_ROOM, 5, SCOPE_FULL_OFFLINE, "LIB-A", MODE_ON_DEMAND)
        with self.assertRaises(PermissionError):
            self.issuer.issue_named_permit(application, beat=5, permit_id="PM-MISS")
        self.assertEqual(reservation.status, "requested")

    def test_public_only_grant_cannot_play_full_session(self) -> None:
        # 词表完整，但只拿到公开单读授权。
        public_application = build_applicability_list(self.qianzi, list_id="APUB", scope=SCOPE_PUBLIC_READ)
        permit = self.issuer.issue_named_permit(public_application, beat=6, permit_id="PM-PUB")

        full_reservation = self.reserve("RSV-FULL", QIANZI_ROOM, 6, SCOPE_FULL_OFFLINE, "LIB-B", MODE_ON_DEMAND)
        with self.assertRaises(GuardError):
            run_session(self.store, self.qianzi, full_reservation, librarian_id="LIB-B", permit=permit)
        self.assertEqual(self.store.get_reservation(full_reservation.reservation_id).status, STATUS_PLACEHOLDER)

        # 同一张许可只够演示公开练习词号，且不得越界到全场。
        public_reservation = self.reserve("RSV-PUBOK", QIANZI_ROOM, 6, SCOPE_PUBLIC_READ, "LIB-B", MODE_ON_DEMAND)
        receipt = run_session(self.store, self.qianzi, public_reservation, librarian_id="LIB-B", permit=permit)
        self.assertEqual(receipt["status"], STATUS_COMPLETED)
        self.assertEqual(receipt["presented_word_ids"], ["1001"])
        self.assertTrue(receipt["no_unapproved_content"])

    def test_new_librarian_redo_finds_receipt_and_placeholder_is_not_demonstrated(self) -> None:
        application = build_applicability_list(self.qianzi, list_id="AREDO", scope=SCOPE_FULL_OFFLINE)
        # 有权整场的许可，但只派给仅有公开单读权限的新馆员 -> 守卫拒绝并记占位。
        placeholder = self.reserve("RSV-PH", QIANZI_ROOM, 5, SCOPE_FULL_OFFLINE, "LIB-B", MODE_ON_DEMAND)
        permit = self.issuer.issue_named_permit(application, beat=5, permit_id="PM-PH")
        with self.assertRaises(GuardError):
            run_session(self.store, self.qianzi, placeholder, librarian_id="LIB-B", permit=permit)
        self.assertEqual(self.store.get_reservation(placeholder.reservation_id).status, STATUS_PLACEHOLDER)
        self.assertIsNone(find_receipt_for_reservation(placeholder.reservation_id))

        # 改班次：换有权限的 LIB-A 重办一场。
        redo = self.reserve("RSV-PH-REDO", QIANZI_ROOM, 6, SCOPE_FULL_OFFLINE, "LIB-A", MODE_ON_DEMAND)
        redo.replaces = placeholder.reservation_id
        self.store.upsert_reservation(redo)
        redo_permit = self.issuer.issue_named_permit(application, beat=6, permit_id="PM-REDO")
        receipt = run_session(self.store, self.qianzi, redo, librarian_id="LIB-A", permit=redo_permit)
        self.assertEqual(receipt["status"], STATUS_COMPLETED)
        self.assertEqual(receipt["presented_word_ids"], ["1001", "1002", "1003"])
        self.assertIsNotNone(find_receipt_for_reservation(redo.reservation_id))
        # 占位仍记录为 placeholder，没有被当成已演示。
        self.assertEqual(self.store.get_reservation(placeholder.reservation_id).status, STATUS_PLACEHOLDER)

    def test_tampered_entrypoint_hash_blocks_applicability_list(self) -> None:
        import shutil

        tampered = self.tmp / "readers" / "tampered"
        self._copy(self.qianzi_path, tampered)
        native = tampered / "mojiao" / "native_legacy.py"
        native.write_text(native.read_text(encoding="utf-8") + "\n# tampered\n", encoding="utf-8")
        catalog = scan_bundle(QIANZI_ROOM, tampered, QIANZI_ENDORSEMENTS)
        with self.assertRaises(PermissionError):
            build_applicability_list(catalog, list_id="ATAMPER", scope=SCOPE_FULL_OFFLINE)


class FullScenarioIntegrationTests(unittest.TestCase):
    def test_run_all_report_satisfies_every_rule(self) -> None:
        report = run_all()
        positive = report["positive"]
        self.assertEqual(positive["chosen_mode"], MODE_ON_DEMAND)
        self.assertTrue(positive["beat_4_recovery"]["completed"])
        self.assertTrue(positive["beat_4_recovery"]["no_unapproved_content"])
        self.assertEqual(positive["beat_4_recovery"]["presented_word_ids"], ["1001", "1002", "1003"])
        self.assertEqual(positive["postponement"]["reschedule_disclosed_at_beat"], 3)
        self.assertTrue(positive["free_reading_reservation"]["honored_until_beat_3"])
        # 预封方案在自由阅览未结束时必须先被拒绝。
        self.assertIn("free reading still active", positive["prestage"]["refused_while_free_reading_active"])
        # 三个反向结论。
        self.assertEqual(report["negative_missing_word"]["result"], "REFUSED")
        self.assertEqual(report["negative_public_only"]["result"], "REFUSED_FULL_SESSION")
        self.assertTrue(report["negative_redo_traceability"]["placeholder_not_treated_as_demonstrated"])
        self.assertTrue(report["ledger_chain"]["ok"])


if __name__ == "__main__":
    unittest.main()
