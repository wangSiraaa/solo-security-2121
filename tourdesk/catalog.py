"""准备席目录：在真实分支入口与实际装包上探查可演示词号、本地词表与调用范围。

核心纪律（与复核台一致）：

- 分支通过离线验收，不自动等于驻馆馆员有权给观众出整场；
- 只认实际入口模块哈希、实际本地词表哈希与背书签名的交集，同名补丁/同名校验通过都不扩大范围；
- 本地备份表若没有背书覆盖，不能扩大可演示集合。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from reviewdesk.hashing import hash_files, sha256_file
from reviewdesk.seals import verify_sealed_payload


@dataclass
class LocalWordlist:
    path: str
    list_id: str
    version: str
    sha256: str
    legacy_ids: list[str]
    modern_ids: list[str]
    endorsed: bool = False
    endorsed_by: list[str] = field(default_factory=list)


@dataclass
class BundleCatalog:
    """对一台读机（一个已安装分支包）的真实探查结果。"""

    room_id: str
    install_path: str
    classroom_id: str
    entrypoint: str
    entrypoint_module: str
    entrypoint_module_sha256: str | None
    caller_contract: str
    network_policy: str
    wordlists: list[LocalWordlist]
    endorsements: list[dict[str, Any]]
    endorsement_verification: list[dict[str, Any]]

    def endorsed_legacy_ids(self) -> set[str]:
        result: set[str] = set()
        for wordlist in self.wordlists:
            if wordlist.endorsed:
                result.update(wordlist.legacy_ids)
        return result

    def has_endorsed_legacy_id(self, word_id: str) -> bool:
        return word_id in self.endorsed_legacy_ids()

    def find_wordlist(self, sha256: str) -> LocalWordlist | None:
        return next((w for w in self.wordlists if w.sha256 == sha256), None)

    def to_dict(self) -> dict[str, Any]:
        return {
            "room_id": self.room_id,
            "install_path": self.install_path,
            "classroom_id": self.classroom_id,
            "entrypoint": self.entrypoint,
            "entrypoint_module": self.entrypoint_module,
            "entrypoint_module_sha256": self.entrypoint_module_sha256,
            "caller_contract": self.caller_contract,
            "network_policy": self.network_policy,
            "wordlists": [w.__dict__ for w in self.wordlists],
            "endorsement_ids": [e.get("endorsement_id") for e in self.endorsements],
            "endorsement_verification": self.endorsement_verification,
            "endorsed_legacy_ids": sorted(self.endorsed_legacy_ids()),
        }


def _load_wordlist(path: Path) -> LocalWordlist:
    payload = json.loads(path.read_text(encoding="utf-8"))
    legacy_ids: list[str] = []
    modern_ids: list[str] = []
    if payload.get("format") == "mojiao-legacy-wordtable/1":
        legacy_ids = sorted(str(k) for k in payload.get("words", {}).keys())
    else:
        for row in payload.get("entries", []):
            modern_ids.append(str(row.get("id")))
            if row.get("legacy_id") is not None:
                legacy_ids.append(str(row.get("legacy_id")))
    return LocalWordlist(
        path=path.name,
        list_id=str(payload.get("list_id", path.stem)),
        version=str(payload.get("version", "0")),
        sha256=sha256_file(path),
        legacy_ids=sorted(legacy_ids),
        modern_ids=sorted(modern_ids),
    )


def _entrypoint_module_sha(install_path: Path, entrypoint: str) -> tuple[str, str | None]:
    module_name, _, _func = entrypoint.partition(":")
    rel = Path(*module_name.split(".")).with_suffix(".py")
    module_path = install_path / rel
    if not module_path.exists():
        return module_name, None
    return module_name, sha256_file(module_path)


def _endorsed_wordlist_hashes(endorsements: list[dict[str, Any]]) -> dict[str, list[str]]:
    """从背书正文中取出其明确覆盖的词表哈希 -> 背书 id 列表。"""
    covered: dict[str, list[str]] = {}

    def collect(artifacts: Any, endorsement_id: str) -> None:
        if not isinstance(artifacts, list):
            return
        for artifact in artifacts:
            if isinstance(artifact, dict) and str(artifact.get("path", "")).startswith("wordlists/"):
                digest = artifact.get("sha256")
                if digest:
                    covered.setdefault(digest, []).append(endorsement_id)

    for doc in endorsements:
        endorsement_id = str(doc.get("endorsement_id"))
        # 主线/千字社背书用 covers / covered_artifacts。
        collect(doc.get("covers"), endorsement_id)
        collect(doc.get("covered_artifacts"), endorsement_id)
        # 碧荷原样继承背书用 inherited_subject（仅哈希一致的原样部分）。
        collect(doc.get("inherited_subject"), endorsement_id)
    return covered


def scan_bundle(room_id: str, install_path: str | Path, expected_endorsements: list[str]) -> BundleCatalog:
    """探查一台读机的实际装包，并核对背书签名与词表覆盖。"""
    install_path = Path(install_path).resolve()
    classroom = json.loads((install_path / "classroom.json").read_text(encoding="utf-8"))
    entrypoint = str(classroom["entrypoint"])
    module_name, entrypoint_sha = _entrypoint_module_sha(install_path, entrypoint)

    wordlist_dir = install_path / "wordlists"
    wordlists = [_load_wordlist(p) for p in sorted(wordlist_dir.glob("*.json"))]

    endorsement_dir = install_path / "endorsements"
    # 信任根是该读机随包自带的 PUBLISHER.pub（与随包 verify.py 的核验方式一致），
    # 而不是复核台工作目录当前那把可能已轮换的公钥。
    bundle_public_key = install_path / "PUBLISHER.pub"
    endorsements: list[dict[str, Any]] = []
    verification: list[dict[str, Any]] = []
    for path in sorted(endorsement_dir.glob("*.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        check = verify_sealed_payload(doc, bundle_public_key)
        verification.append(
            {
                "endorsement_id": doc.get("endorsement_id"),
                "path": path.name,
                "signature_ok": bool(check.get("ok")),
                "verified_against": "PUBLISHER.pub",
                "expected_for_room": doc.get("endorsement_id") in expected_endorsements,
            }
        )
        if check.get("ok"):
            endorsements.append(doc)

    covered = _endorsed_wordlist_hashes(endorsements)
    for wordlist in wordlists:
        if wordlist.sha256 in covered:
            wordlist.endorsed = True
            wordlist.endorsed_by = covered[wordlist.sha256]

    return BundleCatalog(
        room_id=room_id,
        install_path=str(install_path),
        classroom_id=str(classroom.get("classroom_id")),
        entrypoint=entrypoint,
        entrypoint_module=module_name,
        entrypoint_module_sha256=entrypoint_sha,
        caller_contract=str(classroom.get("caller_contract")),
        network_policy=str(classroom.get("network_policy")),
        wordlists=wordlists,
        endorsements=endorsements,
        endorsement_verification=verification,
    )


def entrypoint_matches_endorsement(catalog: BundleCatalog) -> dict[str, Any]:
    """实际入口模块哈希必须被某张有效背书明确点名，防止“同名补丁偷换实现”。

    覆盖有两种写法：

    - 主线/千字社背书把入口模块放进 ``covers``/``covered_artifacts`` 的哈希清单；
    - 碧荷组合背书用 ``entrypoint`` 点名 ``compat_oldid``，其源码哈希由
      ``compat_sha256`` 单独固化；原样继承的 reviewed_resolver 则在 inherited_subject。
    """
    matched: list[str] = []
    hash_corroborated: list[str] = []
    for doc in catalog.endorsements:
        endorsement_id = str(doc.get("endorsement_id"))
        if doc.get("entrypoint") == catalog.entrypoint:
            matched.append(endorsement_id)
            if doc.get("compat_sha256") == catalog.entrypoint_module_sha256:
                hash_corroborated.append(endorsement_id)
        for artifact in (doc.get("covers"), doc.get("covered_artifacts"), doc.get("inherited_subject")):
            if not isinstance(artifact, list):
                continue
            for item in artifact:
                if isinstance(item, dict) and item.get("sha256") == catalog.entrypoint_module_sha256:
                    matched.append(endorsement_id)
                    hash_corroborated.append(endorsement_id)
    return {
        "entrypoint": catalog.entrypoint,
        "entrypoint_module_sha256": catalog.entrypoint_module_sha256,
        "matched_endorsement_ids": sorted(set(matched)),
        "hash_corroborated_endorsement_ids": sorted(set(hash_corroborated)),
        # 必须“入口点名 + 实际模块哈希佐证”同时成立；只同名不构成覆盖，
        # 这样同名补丁偷换实现（模块哈希变化）会被挡下。
        "ok": bool(set(matched) & set(hash_corroborated)),
    }


def snapshot_python_tree(install_path: str | Path) -> list[dict[str, str]]:
    """记录读机上实际 mojiao 代码树哈希，供开课联固化“当时跑的是什么”。"""
    return hash_files(install_path, ["mojiao/**/*.py", "mojiao/*.py"])
