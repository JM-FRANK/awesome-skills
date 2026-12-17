from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from workflow_contract import (
    ContractError,
    child_descriptors,
    read_json_object,
    select_pointer,
    serialized_size,
    sha256_file,
    validate_style_document,
)


DEFAULT_MAX_BYTES = 16 * 1024


class StructuredParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        print(json.dumps({"result": "usage_error", "errors": [{"code": "CLI_USAGE_ERROR", "message": message}]}), file=sys.stderr)
        raise SystemExit(2)


def build_parser() -> argparse.ArgumentParser:
    parser = StructuredParser(description="Validate and selectively inspect .note-style.json.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    for command in ("validate", "hash"):
        child = subparsers.add_parser(command)
        child.add_argument("--style-file", required=True)
    listing = subparsers.add_parser("list")
    listing.add_argument("--style-file", required=True)
    listing.add_argument("--pointer", required=True)
    extracting = subparsers.add_parser("extract")
    extracting.add_argument("--style-file", required=True)
    extracting.add_argument("--pointer", required=True)
    extracting.add_argument("--allow-root", action="store_true")
    extracting.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_BYTES)
    return parser


def emit(value: dict[str, Any], *, stream: Any = None) -> None:
    print(
        json.dumps(value, ensure_ascii=False, sort_keys=True),
        file=sys.stdout if stream is None else stream,
    )


def load_style(path: Path) -> tuple[dict[str, Any], str]:
    style = read_json_object(path, "INVALID_STYLE_JSON")
    return style, sha256_file(path, "STYLE_HASH_FAILED")


def run(args: argparse.Namespace) -> int:
    path = Path(args.style_file)
    try:
        if args.command == "hash":
            digest = sha256_file(path, "STYLE_HASH_FAILED")
            emit({"result": "passed", "style_sha256": digest})
            return 0
        style, digest = load_style(path)
        errors = validate_style_document(style)
        if errors:
            emit({"result": "failed", "style_sha256": digest, "errors": errors})
            return 1
        if args.command == "validate":
            emit({"result": "passed", "style_sha256": digest, "errors": []})
            return 0
        selected = select_pointer(style, args.pointer, allow_root=getattr(args, "allow_root", False))
        if args.command == "list":
            emit({"result": "passed", "style_sha256": digest, "pointer": args.pointer, "children": child_descriptors(selected)})
            return 0
        if args.max_bytes < 1:
            raise ContractError("INVALID_MAX_BYTES", "--max-bytes must be a positive integer.")
        size = serialized_size(selected)
        if size > args.max_bytes:
            children = child_descriptors(selected) if isinstance(selected, dict) else []
            emit({
                "result": "failed",
                "style_sha256": digest,
                "pointer": args.pointer,
                "errors": [{"code": "SELECTION_TOO_LARGE", "message": "Selected subtree exceeds --max-bytes.", "expected": args.max_bytes, "actual": size}],
                "children": children,
            })
            return 1
        emit({"result": "passed", "style_sha256": digest, "pointer": args.pointer, "value": selected})
        return 0
    except ContractError as exc:
        emit({"result": "failed", "errors": [exc.item]})
        return 1


def main() -> int:
    return run(build_parser().parse_args())


if __name__ == "__main__":
    sys.exit(main())
