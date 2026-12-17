from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from workflow_contract import (
    ContractError,
    compose_title,
    get_title_rule,
    read_json_object,
    recognize_title,
    sha256_file,
    validate_style_document,
)


class StructuredParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        print(json.dumps({"result": "usage_error", "errors": [{"code": "CLI_USAGE_ERROR", "message": message}]}), file=sys.stderr)
        raise SystemExit(2)


def build_parser() -> argparse.ArgumentParser:
    parser = StructuredParser(description="Validate, compose, or recognize deterministic note titles.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    validate = subparsers.add_parser("validate")
    validate.add_argument("--style-file", required=True)
    compose = subparsers.add_parser("compose")
    compose.add_argument("--style-file", required=True)
    compose.add_argument("--values-json", required=True)
    recognize = subparsers.add_parser("recognize")
    recognize.add_argument("--style-file", required=True)
    recognize.add_argument("--title", required=True)
    return parser


def emit(value: dict[str, Any]) -> None:
    print(json.dumps(value, ensure_ascii=False, sort_keys=True))


def run(args: argparse.Namespace) -> int:
    path = Path(args.style_file)
    try:
        style = read_json_object(path, "INVALID_STYLE_JSON")
        digest = sha256_file(path, "STYLE_HASH_FAILED")
        style_errors = validate_style_document(style)
        if style_errors:
            emit({"result": "failed", "style_sha256": digest, "errors": style_errors})
            return 1
        rule = get_title_rule(style)
        if args.command == "validate":
            emit({"result": "passed", "style_sha256": digest, "errors": []})
            return 0
        if args.command == "compose":
            try:
                values = json.loads(args.values_json)
            except json.JSONDecodeError as exc:
                raise ContractError("INVALID_VALUES_JSON", "--values-json must be valid JSON.", detail=str(exc)) from exc
            title, normalized = compose_title(rule, values)
            emit({"result": "passed", "style_sha256": digest, "title": title, "values": normalized})
            return 0
        values = recognize_title(rule, args.title)
        emit({"result": "passed", "style_sha256": digest, "values": values})
        return 0
    except ContractError as exc:
        emit({"result": "failed", "errors": [exc.item]})
        return 1


def main() -> int:
    return run(build_parser().parse_args())


if __name__ == "__main__":
    sys.exit(main())
