from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock
from pathlib import Path


sys.dont_write_bytecode = True
SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPTS = SKILL_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS))

import note_style_tool  # noqa: E402
import note_title_tool  # noqa: E402
from workflow_contract import (  # noqa: E402
    ContractError,
    compose_title,
    decode_json_pointer,
    derive_note_paths,
    legacy_style_decision,
    migrate_settings_v2,
    normalized_relative,
    parse_media_timestamp,
    parse_raw_frontmatter,
    pdf_page_count,
    recognize_title,
    select_pointer,
    sha256_file,
    validate_raw_suffix,
    validate_style_document,
    validate_title_rule,
)


MINIMAL_STYLE = {"schema_version": 1, "presentation": {}, "processing": {}}
TITLE_RULE = {
    "prefix": "[",
    "separator": ".+",
    "suffix": "]",
    "components": [
        {"name": "first", "pattern": r"[A-Z]+", "cardinality": "one"},
        {"name": "rest", "pattern": r"[a-z]+", "cardinality": "many", "min_items": 1},
    ],
}


class ContractTests(unittest.TestCase):
    def test_minimal_style_and_unknown_nested_values(self) -> None:
        style = {
            "schema_version": 1,
            "presentation": {"arbitrary": [1, True, None, {"x": "y"}]},
            "processing": {"anything": {"deep": 2}},
        }
        self.assertEqual(validate_style_document(style), [])
        self.assertNotIn("note_type", style)

    def test_style_required_containers_and_top_level_typo(self) -> None:
        cases = [
            ({"schema_version": 1, "processing": {}}, "MISSING_STYLE_FIELD"),
            ({"schema_version": 1, "presentation": {}}, "MISSING_STYLE_FIELD"),
            ({"schema_version": 1, "presentation": [], "processing": {}}, "INVALID_PRESENTATION"),
            ({"schema_version": 1, "presentation": {}, "processing": []}, "INVALID_PROCESSING"),
            ({**MINIMAL_STYLE, "procesing": {}}, "UNKNOWN_STYLE_FIELD"),
        ]
        for style, code in cases:
            with self.subTest(code=code):
                self.assertIn(code, {item["code"] for item in validate_style_document(style)})

    def test_json_pointer_escapes_and_errors(self) -> None:
        document = {"processing": {"a/b": {"x~y": 7}}}
        self.assertEqual(select_pointer(document, "/processing/a~1b/x~0y"), 7)
        self.assertEqual(decode_json_pointer("/presentation"), ["presentation"])
        for pointer, code in [("processing", "INVALID_JSON_POINTER"), ("/x~2", "INVALID_JSON_POINTER"), ("/missing", "POINTER_NOT_FOUND"), ("/", "ROOT_SELECTION_FORBIDDEN")]:
            with self.subTest(pointer=pointer), self.assertRaises(ContractError) as caught:
                select_pointer(document, pointer)
            self.assertEqual(caught.exception.item["code"], code)
        self.assertEqual(select_pointer(document, "/", allow_root=True), document)

    def test_raw_suffix_literal_and_rejections(self) -> None:
        self.assertEqual(validate_raw_suffix("_[v1]+"), "_[v1]+")
        for value in ("", "/raw", "\\raw", ".md", "x.MD", "x\n", "x\x00"):
            with self.subTest(value=value), self.assertRaises(ContractError):
                validate_raw_suffix(value)

    def test_note_name_fullmatch_and_literal_paths(self) -> None:
        raw, refined = derive_note_paths("SUBJECT", "chapter-01/Note", r"chapter-\d+/[A-Z][a-z]+", "_[v1]+")
        self.assertEqual(raw, "SUBJECT/chapter-01/Note_[v1]+.md")
        self.assertEqual(refined, "SUBJECT/chapter-01/Note.md")
        with self.assertRaises(ContractError) as caught:
            derive_note_paths("SUBJECT", "xNote", "Note", "_generated")
        self.assertEqual(caught.exception.item["code"], "NOTE_NAME_PATTERN_MISMATCH")

    def test_canonical_relative_path_rejections(self) -> None:
        for value in ("/abs", "C:/drive", "a/./b", "a/../b", "a//b", "a\x00b"):
            with self.subTest(value=value), self.assertRaises(ContractError):
                normalized_relative(value, "test")

    def test_fractional_media_time_is_exact(self) -> None:
        self.assertGreater(parse_media_timestamp("00:00:01.900"), parse_media_timestamp("00:00:01.100"))
        self.assertEqual(parse_media_timestamp("00:00:01,900"), 1900)
        with self.assertRaises(ContractError):
            parse_media_timestamp("00:99:00")

    def test_pdf_library_parse_error_is_caught(self) -> None:
        class FakePdfReadError(Exception):
            pass

        fake_pypdf = types.ModuleType("pypdf")
        fake_errors = types.ModuleType("pypdf.errors")
        fake_errors.PdfReadError = FakePdfReadError

        def raising_reader(_: str) -> object:
            raise FakePdfReadError("malformed")

        fake_pypdf.PdfReader = raising_reader
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "bad.pdf"
            path.write_bytes(b"bad")
            with mock.patch.dict(sys.modules, {"pypdf": fake_pypdf, "pypdf.errors": fake_errors}):
                self.assertIsNone(pdf_page_count(path))

    def test_title_rule_validation_matrix(self) -> None:
        valid = json.loads(json.dumps(TITLE_RULE))
        self.assertEqual(validate_title_rule(valid), [])
        cases = []
        duplicate = json.loads(json.dumps(valid)); duplicate["components"][1]["name"] = "first"; cases.append((duplicate, "DUPLICATE_COMPONENT_NAME"))
        bad_regex = json.loads(json.dumps(valid)); bad_regex["components"][0]["pattern"] = "["; cases.append((bad_regex, "INVALID_COMPONENT_REGEX"))
        bad_cardinality = json.loads(json.dumps(valid)); bad_cardinality["components"][0]["cardinality"] = "some"; cases.append((bad_cardinality, "INVALID_CARDINALITY"))
        two_many = json.loads(json.dumps(valid)); two_many["components"][0]["cardinality"] = "many"; two_many["components"][0]["min_items"] = 0; cases.append((two_many, "MULTIPLE_MANY_COMPONENTS"))
        many_first = json.loads(json.dumps(valid)); many_first["components"] = [many_first["components"][1], many_first["components"][0]]; cases.append((many_first, "MANY_NOT_LAST"))
        bad_min = json.loads(json.dumps(valid)); bad_min["components"][1]["min_items"] = -1; cases.append((bad_min, "INVALID_MIN_ITEMS"))
        one_min = json.loads(json.dumps(valid)); one_min["components"][0]["min_items"] = 1; cases.append((one_min, "INVALID_MIN_ITEMS"))
        empty_separator = json.loads(json.dumps(valid)); empty_separator["separator"] = ""; cases.append((empty_separator, "EMPTY_TITLE_SEPARATOR"))
        for rule, code in cases:
            with self.subTest(code=code):
                self.assertIn(code, {item["code"] for item in validate_title_rule(rule)})

    def test_title_compose_recognize_round_trip_and_literals(self) -> None:
        values = {"first": "ABC", "rest": ["one", "two"]}
        title, normalized = compose_title(TITLE_RULE, values)
        self.assertEqual(title, "[ABC.+one.+two]")
        self.assertEqual(recognize_title(TITLE_RULE, title), normalized)
        self.assertNotIn("_generated", title)

    def test_title_value_failures(self) -> None:
        cases = [
            ({"rest": ["one"]}, "TITLE_VALUE_KEYS_MISMATCH"),
            ({"first": "abc", "rest": ["one"]}, "COMPONENT_PATTERN_MISMATCH"),
            ({"first": "ABC.+BAD", "rest": ["one"]}, "SEPARATOR_IN_COMPONENT"),
            ({"first": "ABC", "rest": "one"}, "INVALID_MANY_VALUE"),
            ({"first": "ABC", "rest": []}, "TOO_FEW_COMPONENT_ITEMS"),
        ]
        for values, code in cases:
            with self.subTest(code=code), self.assertRaises(ContractError) as caught:
                compose_title(TITLE_RULE, values)
            self.assertEqual(caught.exception.item["code"], code)
        with self.assertRaises(ContractError):
            recognize_title(TITLE_RULE, "[ABC]")

    def test_sole_many_zero_items_round_trip_and_empty_ambiguity(self) -> None:
        rule = {
            "prefix": "",
            "separator": ",",
            "suffix": "",
            "components": [
                {"name": "items", "pattern": ".+", "cardinality": "many", "min_items": 0}
            ],
        }
        self.assertEqual(validate_title_rule(rule), [])
        title, normalized = compose_title(rule, {"items": []})
        self.assertEqual(title, "")
        self.assertEqual(recognize_title(rule, title), normalized)
        rule["components"][0]["pattern"] = ".*"
        self.assertIn("AMBIGUOUS_TITLE_RULE", {item["code"] for item in validate_title_rule(rule)})

    def test_frontmatter_parser_accepts_only_top_level_unique_raw(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "note.md"
            valid = "---\nstatus: raw\nmeta:\n  status: raw\n---\nbody\n"
            path.write_text(valid, encoding="utf-8")
            text, line_count = parse_raw_frontmatter(path)
            self.assertEqual(text, valid)
            self.assertEqual(line_count, 6)
            invalid = [
                "status: raw\n",
                "```\nstatus: raw\n```\n",
                "---\nmeta:\n  status: raw\n---\nbody\n",
                "---\nstatus: raw\nstatus: raw\n---\n",
                "---\nstatus: refined\n---\n",
                "---\nstatus: raw\n",
                "",
            ]
            for content in invalid:
                with self.subTest(content=content):
                    path.write_text(content, encoding="utf-8")
                    with self.assertRaises(ContractError):
                        parse_raw_frontmatter(path)
            path.write_bytes(b"\xff\xfe")
            with self.assertRaises(ContractError) as caught:
                parse_raw_frontmatter(path)
            self.assertEqual(caught.exception.item["code"], "INVALID_RAW_NOTE_ENCODING")

    def test_v2_naming_migration_and_legacy_style_decision(self) -> None:
        settings = {
            "schema_version": 2,
            "skill": "generate-note-from-sources",
            "subject_root": "SUBJECT",
            "paths": {
                "sources_root": "SUBJECT/sources",
                "notes_root": "SUBJECT",
                "run_root": "SUBJECT/.workflow-runs",
                "style_file": "SUBJECT/.note-style.md",
                "template_note": None,
            },
            "naming": {"source_directory_pattern": "^[^/]+$", "raw_note_pattern": r"^.+_generated\.md$", "refined_note_pattern": r"^.+\.md$"},
            "material_handling": {"action": "move", "destination": "SUBJECT/sources", "preserve_filenames": True},
            "cleanup": {"on_collision": "block", "allow_source_deletion": False},
        }
        migrated = migrate_settings_v2(settings)
        self.assertEqual(migrated["schema_version"], 3)
        self.assertEqual(migrated["naming"]["raw_note_suffix"], "_generated")
        self.assertFalse(migrated["evidence_mapping"]["block_level_enabled"])
        custom = json.loads(json.dumps(settings))
        custom["naming"]["raw_note_pattern"] = r"^SUBJECT_L\d{2}(?:、[^、]+)+_generated\.md$"
        custom["naming"]["refined_note_pattern"] = r"^SUBJECT_L\d{2}(?:、[^、]+)+\.md$"
        with self.assertRaises(ContractError) as caught:
            migrate_settings_v2(custom)
        self.assertEqual(caught.exception.item["code"], "CUSTOM_NAMING_REQUIRES_CONFIRMATION")
        self.assertEqual(
            caught.exception.item["proposed_note_name_pattern"],
            r"^SUBJECT_L\d{2}(?:、[^、]+)+$",
        )
        custom_migrated = migrate_settings_v2(custom, confirm_custom_naming=True)
        self.assertEqual(
            custom_migrated["naming"]["note_name_pattern"],
            r"^SUBJECT_L\d{2}(?:、[^、]+)+$",
        )
        custom["naming"]["raw_note_pattern"] = r"^raw-.+\.md$"
        with self.assertRaises(ContractError) as caught:
            migrate_settings_v2(custom, confirm_custom_naming=True)
        self.assertEqual(caught.exception.item["code"], "CUSTOM_NAMING_NOT_DECOMPOSABLE")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.assertEqual(legacy_style_decision(root), "create_minimal_after_confirmation")
            legacy = root / ".note-style.md"; legacy.write_text("legacy", encoding="utf-8")
            self.assertEqual(legacy_style_decision(root), "confirmation_required_no_write")
            current = root / ".note-style.json"; current.write_text("{}", encoding="utf-8")
            self.assertEqual(legacy_style_decision(root), "json_authoritative_legacy_preserved")
            self.assertTrue(legacy.exists())


class ToolCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.style_path = self.root / ".note-style.json"
        self.style = {
            "schema_version": 1,
            "presentation": {"title": TITLE_RULE, "secret": "presentation-secret"},
            "processing": {"selection": {"keep": True}, "a/b": {"x~y": "ok"}, "secret": "processing-secret"},
        }
        self.write_style()

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def write_style(self) -> None:
        self.style_path.write_text(json.dumps(self.style, ensure_ascii=False), encoding="utf-8")

    def call_style(self, *arguments: str) -> tuple[int, dict[str, object], str]:
        argv = [arguments[0], "--style-file", str(self.style_path), *arguments[1:]]
        namespace = note_style_tool.build_parser().parse_args(argv)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = note_style_tool.run(namespace)
        return code, json.loads(output.getvalue()), output.getvalue()

    def call_title(self, arguments: list[str]) -> tuple[int, dict[str, object], str]:
        namespace = note_title_tool.build_parser().parse_args([arguments[0], "--style-file", str(self.style_path), *arguments[1:]])
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = note_title_tool.run(namespace)
        return code, json.loads(output.getvalue()), output.getvalue()

    def test_style_validate_hash_and_no_mutation(self) -> None:
        before = self.style_path.read_bytes()
        code, result, _ = self.call_style("validate")
        self.assertEqual(code, 0)
        self.assertEqual(result["result"], "passed")
        self.assertEqual(result["style_sha256"], hashlib.sha256(before).hexdigest())
        code, hashed, _ = self.call_style("hash")
        self.assertEqual(code, 0)
        self.assertEqual(hashed["style_sha256"], sha256_file(self.style_path))
        self.assertEqual(self.style_path.read_bytes(), before)

    def test_style_list_is_shallow_and_hides_values(self) -> None:
        code, result, raw = self.call_style("list", "--pointer", "/processing")
        self.assertEqual(code, 0)
        self.assertEqual([child["key"] for child in result["children"]], ["a/b", "secret", "selection"])
        self.assertTrue(all(set(child) == {"key", "type", "serialized_bytes"} for child in result["children"]))
        self.assertNotIn("processing-secret", raw)
        self.assertNotIn('"keep"', raw)

    def test_style_extract_is_selective_and_pointer_escapes(self) -> None:
        code, result, raw = self.call_style("extract", "--pointer", "/processing/a~1b/x~0y")
        self.assertEqual(code, 0)
        self.assertEqual(result["value"], "ok")
        self.assertNotIn("presentation-secret", raw)
        self.assertNotIn("processing-secret", raw)
        self.assertIn("style_sha256", result)

    def test_style_root_and_oversize_fail_structurally(self) -> None:
        code, result, _ = self.call_style("extract", "--pointer", "/")
        self.assertEqual(code, 1)
        self.assertEqual(result["errors"][0]["code"], "ROOT_SELECTION_FORBIDDEN")
        code, result, _ = self.call_style("extract", "--pointer", "/", "--allow-root")
        self.assertEqual(code, 0)
        self.assertEqual(result["value"], self.style)
        code, result, raw = self.call_style("extract", "--pointer", "/processing", "--max-bytes", "1")
        self.assertEqual(code, 1)
        self.assertEqual(result["errors"][0]["code"], "SELECTION_TOO_LARGE")
        self.assertIn("children", result)
        self.assertNotIn("processing-secret", raw)

    def test_style_malformed_non_utf8_directory_and_pointer_errors(self) -> None:
        for content, expected in [(b"{", "INVALID_STYLE_JSON"), (b"\xff", "INVALID_STYLE_JSON"), (b'{"schema_version":1,"presentation":{},"processing":{"bad":NaN}}', "INVALID_STYLE_JSON")]:
            with self.subTest(expected=expected):
                self.style_path.write_bytes(content)
                code, result, _ = self.call_style("validate")
                self.assertEqual(code, 1)
                self.assertEqual(result["errors"][0]["code"], expected)
        self.write_style()
        code, result, _ = self.call_style("extract", "--pointer", "/missing")
        self.assertEqual(code, 1)
        self.assertEqual(result["errors"][0]["code"], "POINTER_NOT_FOUND")
        self.style_path.unlink(); self.style_path.mkdir()
        code, result, _ = self.call_style("validate")
        self.assertEqual(code, 1)
        self.assertEqual(result["errors"][0]["code"], "INVALID_STYLE_JSON")

    def test_hash_does_not_require_valid_style_json(self) -> None:
        self.style_path.write_bytes(b"not-json")
        code, result, _ = self.call_style("hash")
        self.assertEqual(code, 0)
        self.assertEqual(result["style_sha256"], hashlib.sha256(b"not-json").hexdigest())

    def test_title_tool_absent_validate_compose_recognize_and_privacy(self) -> None:
        before = self.style_path.read_bytes()
        code, result, raw = self.call_title(["validate"])
        self.assertEqual(code, 0)
        self.assertNotIn("processing-secret", raw)
        self.assertNotIn("presentation-secret", raw)
        values = json.dumps({"first": "ABC", "rest": ["one", "two"]})
        code, composed, raw = self.call_title(["compose", "--values-json", values])
        self.assertEqual(code, 0)
        self.assertEqual(composed["title"], "[ABC.+one.+two]")
        self.assertNotIn("_generated", raw)
        code, recognized, _ = self.call_title(["recognize", "--title", composed["title"]])
        self.assertEqual(code, 0)
        self.assertEqual(recognized["values"], {"first": "ABC", "rest": ["one", "two"]})
        self.assertEqual(self.style_path.read_bytes(), before)
        del self.style["presentation"]["title"]
        self.write_style()
        code, result, _ = self.call_title(["validate"])
        self.assertEqual(code, 1)
        self.assertEqual(result["errors"][0]["code"], "TITLE_RULES_NOT_CONFIGURED")

    def test_all_cli_help_commands(self) -> None:
        environment = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        for script in (
            "migrate_subject_v3.py",
            "note_style_tool.py",
            "note_title_tool.py",
            "source_view_tool.py",
            "validate_run_schema_v3.py",
        ):
            with self.subTest(script=script):
                completed = subprocess.run([sys.executable, str(SCRIPTS / script), "--help"], capture_output=True, text=True, env=environment, check=False)
                self.assertEqual(completed.returncode, 0, completed.stderr)


if __name__ == "__main__":
    unittest.main()
