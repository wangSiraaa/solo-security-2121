"""发行席（模拟）：具名清单的在线签发、可达性节拍与就位后核查。

开课时取具名清单的方案（named-list-on-demand）依赖发行席：

- 读机可以继续给自由阅览用到最后；
- 但发行席短时联络不上时，本次巡讲必须等待/改期，不能用本地备份表扩大范围。

可达性按“拍（beat）”建模，由预约演练显式配置，避免引入真实网络与时钟不确定性。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from reviewdesk.hashing import canonical_hash
from reviewdesk.seals import seal_payload, verify_sealed_payload
from .store import TOUR_DESK

ISSUER_DIR = TOUR_DESK / "issuer"


class IssuerUnavailable(RuntimeError):
    pass


class IssuerDesk:
    def __init__(self, base: Path = TOUR_DESK):
        self.base = Path(base)
        self.schedule_path = self.base / "issuer-registry.json"
        self.issued_dir = self.base / "issuer" / "issued"

    # ---- 可达性（模拟，按拍） ---------------------------------------------
    def _schedule(self) -> dict[str, Any]:
        if not self.schedule_path.exists():
            return {"issuer_id": "fictional-issuer", "reachable_beats": [], "unreachable_beats": []}
        return json.loads(self.schedule_path.read_text(encoding="utf-8"))

    def set_schedule(self, reachable_beats: list[int], unreachable_beats: list[int]) -> None:
        self.schedule_path.parent.mkdir(parents=True, exist_ok=True)
        self.schedule_path.write_text(
            json.dumps(
                {
                    "issuer_id": "fictional-issuer",
                    "reachable_beats": sorted(reachable_beats),
                    "unreachable_beats": sorted(unreachable_beats),
                },
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )

    def is_reachable(self, beat: int) -> bool:
        schedule = self._schedule()
        if beat in schedule.get("unreachable_beats", []):
            return False
        # 默认：只要没有被显式标为不可达，且节拍在已知范围内，即视为可达。
        if beat in schedule.get("reachable_beats", []):
            return True
        return not schedule.get("unreachable_beats") or beat not in schedule["unreachable_beats"]

    # ---- 具名清单签发 -----------------------------------------------------
    def issue_named_permit(self, applicability_list: dict[str, Any], *, beat: int, permit_id: str) -> dict[str, Any]:
        if not self.is_reachable(beat):
            raise IssuerUnavailable(f"issuer unreachable at beat {beat}; roadshow must wait/reschedule")
        check = verify_sealed_payload(applicability_list)
        if not check.get("ok"):
            raise PermissionError("applicability list signature is invalid; issuer will not issue a permit")
        if not applicability_list.get("approved_word_ids"):
            raise PermissionError(
                "refuse permit: applicability list approves no word ids "
                f"({applicability_list.get('refused_word_ids')}); local backup cannot extend scope"
            )
        permit = seal_payload(
            {
                "permit_id": permit_id,
                "issued_at_beat": beat,
                "issuer_id": self._schedule().get("issuer_id", "fictional-issuer"),
                "applicability_list_id": applicability_list["applicability_list_id"],
                "applicability_list_hash": canonical_hash(
                    {k: v for k, v in applicability_list.items() if k != "signature"}
                ),
                "room_id": applicability_list["room_id"],
                "scope": applicability_list["scope"],
                "approved_word_ids": list(applicability_list["approved_word_ids"]),
                "required_local_wordlist_sha256": [w["sha256"] for w in applicability_list["required_local_wordlists"]],
                "entrypoint": applicability_list["entrypoint"],
                "entrypoint_module_sha256": applicability_list["entrypoint_module_sha256"],
                "must_recheck_after_load": True,
            }
        )
        self.issued_dir.mkdir(parents=True, exist_ok=True)
        (self.issued_dir / f"{permit_id}.json").write_text(
            json.dumps(permit, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        return permit

    @staticmethod
    def verify_permit(permit: dict[str, Any]) -> dict[str, Any]:
        return verify_sealed_payload(permit)
