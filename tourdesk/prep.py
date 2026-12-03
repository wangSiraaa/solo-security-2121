"""准备席：探查真实装包后签发“适用清单”。

适用清单是一份被 Ed25519 封印的具名清单，明确回答：

- 哪台读机、哪个分支、哪个实际入口、哪张调用合同；
- 需要的本地词表（哈希级）；
- 批准的调用范围（公开单读 / 整场离线）与可演示词号集合。

词号集合取三者交集：本地装包确实存在、词表被有效背书覆盖、且在调用合同承诺范围内。
本地备份表未被背书覆盖的词号一律不得进入清单。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from reviewdesk.seals import seal_payload, verify_sealed_payload
from .catalog import BundleCatalog, entrypoint_matches_endorsement
from .store import SCOPE_FULL_OFFLINE, SCOPE_PUBLIC_READ, TOUR_DESK

APPLICABILITY_DIR = TOUR_DESK / "applicability"


def _public_practice_ids(catalog: BundleCatalog) -> list[str]:
    """公开练习词条：取被背书覆盖词表里的最小公开练习子集（1001）。

    公开单读是更弱的一档，固定只放公开练习词号；即便读机上还有别的词，
    也不因为读机本地有就纳入。
    """
    return sorted(word_id for word_id in catalog.endorsed_legacy_ids() if word_id == "1001")


def allowed_word_ids(catalog: BundleCatalog, scope: str) -> list[str]:
    if scope == SCOPE_PUBLIC_READ:
        return _public_practice_ids(catalog)
    if scope == SCOPE_FULL_OFFLINE:
        return sorted(catalog.endorsed_legacy_ids())
    raise ValueError(f"unknown scope: {scope}")


def build_applicability_list(
    catalog: BundleCatalog,
    *,
    list_id: str,
    scope: str,
    requested_word_ids: list[str] | None = None,
) -> dict[str, Any]:
    entrypoint_check = entrypoint_matches_endorsement(catalog)
    if not entrypoint_check["ok"]:
        raise PermissionError(
            f"refuse applicability list: actual entrypoint {catalog.entrypoint} is not covered by any valid endorsement"
        )

    allowed = set(allowed_word_ids(catalog, scope))
    requested = sorted(requested_word_ids) if requested_word_ids else sorted(allowed)
    approved = sorted(word_id for word_id in requested if word_id in allowed)
    refused = sorted(set(requested) - set(approved))

    payload = {
        "applicability_list_id": list_id,
        "room_id": catalog.room_id,
        "classroom_id": catalog.classroom_id,
        "branch_scope_endorsement_ids": [doc.get("endorsement_id") for doc in catalog.endorsements],
        "entrypoint": catalog.entrypoint,
        "entrypoint_module_sha256": catalog.entrypoint_module_sha256,
        "entrypoint_endorsement_check": entrypoint_check,
        "caller_contract": catalog.caller_contract,
        "network_policy": catalog.network_policy,
        "scope": scope,
        "required_local_wordlists": [
            {
                "path": w.path,
                "list_id": w.list_id,
                "version": w.version,
                "sha256": w.sha256,
                "endorsed_by": w.endorsed_by,
            }
            for w in catalog.wordlists
            if w.endorsed
        ],
        "requested_word_ids": requested,
        "approved_word_ids": approved,
        "refused_word_ids": refused,
        "local_backup_cannot_extend_scope": True,
    }
    sealed = seal_payload(payload)
    return sealed


def write_applicability_list(sealed: dict[str, Any]) -> Path:
    path = APPLICABILITY_DIR / f"{sealed['applicability_list_id']}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    import json

    path.write_text(json.dumps(sealed, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def load_applicability_list(list_id: str) -> dict[str, Any]:
    import json

    path = APPLICABILITY_DIR / f"{list_id}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def verify_applicability_list(sealed: dict[str, Any]) -> dict[str, Any]:
    return verify_sealed_payload(sealed)
