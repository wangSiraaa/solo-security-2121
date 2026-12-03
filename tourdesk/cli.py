"""巡讲台命令行：重放演练、查开课联、校验具名许可/适用清单。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .issuer import IssuerDesk
from .prep import load_applicability_list, verify_applicability_list
from .resident import find_receipt_for_reservation, load_receipt
from .scenario import run_all


def _print(value: dict) -> int:
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def cmd_demo(_args: argparse.Namespace) -> int:
    report = run_all()
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def cmd_receipt(args: argparse.Namespace) -> int:
    receipt = None
    if args.receipt_id:
        receipt = load_receipt(args.receipt_id)
    else:
        receipt = find_receipt_for_reservation(args.reservation_id)
    if receipt is None:
        print(json.dumps({"ok": False, "reason": "receipt not found"}, ensure_ascii=False))
        return 4
    return _print(receipt)


def cmd_verify_permit(args: argparse.Namespace) -> int:
    permit = json.loads(Path(args.permit).read_text(encoding="utf-8"))
    result = IssuerDesk.verify_permit(permit)
    result["permit_id"] = permit.get("permit_id")
    result["scope"] = permit.get("scope")
    result["approved_word_ids"] = permit.get("approved_word_ids")
    return _print(result)


def cmd_verify_applicability(args: argparse.Namespace) -> int:
    sealed = load_applicability_list(args.list_id)
    result = verify_applicability_list(sealed)
    result["applicability_list_id"] = sealed.get("applicability_list_id")
    result["scope"] = sealed.get("scope")
    result["approved_word_ids"] = sealed.get("approved_word_ids")
    result["refused_word_ids"] = sealed.get("refused_word_ids")
    return _print(result)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tourdesk", description="Reader-room roadshow permit console")
    sub = parser.add_subparsers(dest="command", required=True)

    demo = sub.add_parser("demo", help="Run the full roadshow/permit scenario")
    demo.set_defaults(func=cmd_demo)

    receipt = sub.add_parser("receipt", help="Query a course receipt by receipt id or reservation id")
    receipt.add_argument("--receipt-id")
    receipt.add_argument("--reservation-id")
    receipt.set_defaults(func=cmd_receipt)

    permit = sub.add_parser("verify-permit", help="Verify a sealed named permit file")
    permit.add_argument("--permit", required=True)
    permit.set_defaults(func=cmd_verify_permit)

    applicability = sub.add_parser("verify-applicability", help="Verify a sealed applicability list by id")
    applicability.add_argument("--list-id", required=True)
    applicability.set_defaults(func=cmd_verify_applicability)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
