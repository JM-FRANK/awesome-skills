from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path


sys.dont_write_bytecode = True
SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPTS = SKILL_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS))

from validate_run_schema_v3 import validate_locator, validate_run  # noqa: E402
from workflow_contract import Validation  # noqa: E402


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class RunFixture(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.repo = Path(self.temporary.name).resolve()
        self.subject = self.repo / "SUBJECT"
        self.sources_root = self.subject / "sources"
        self.source_dir = self.sources_root / "L01"
        self.run_root = self.subject / ".workflow-runs"
        self.run_id = "202608110900-subject-entry"
        self.run_dir = self.run_root / self.run_id
        self.source_dir.mkdir(parents=True)
        self.run_dir.mkdir(parents=True)
        (self.run_dir / "generated").mkdir()
        self.settings_path = self.subject / ".source-note-settings.json"
        self.style_path = self.subject / ".note-style.json"
        self.source_path = self.source_dir / "source.srt"
        self.raw_path = self.subject / "Entry_generated.md"
        self.refined_path = self.subject / "Entry.md"
        self.source_path.write_text("1\n00:00:00,000 --> 00:00:02,500\nHello\n\n", encoding="utf-8")
        self.raw_path.write_text("---\nstatus: raw\n---\n# Entry\nBody\n", encoding="utf-8")
        self.style = {"schema_version": 1, "presentation": {}, "processing": {}}
        self.settings = {
            "schema_version": 3,
            "skill": "generate-note-from-sources",
            "subject_root": "SUBJECT",
            "paths": {
                "sources_root": "SUBJECT/sources",
                "notes_root": "SUBJECT",
                "run_root": "SUBJECT/.workflow-runs",
                "style_file": "SUBJECT/.note-style.json",
                "template_note": None,
            },
            "naming": {
                "source_directory_pattern": "^[^/]+$",
                "note_name_pattern": "^.+$",
                "raw_note_suffix": "_generated",
            },
            "material_handling": {"action": "move", "preserve_filenames": True, "collision_policy": "block"},
            "evidence_mapping": {"block_level_enabled": False},
            "cleanup": {"delete_generated_intermediates_after_success": False},
        }
        self.write(self.settings_path, self.settings)
        self.write(self.style_path, self.style)
        source_record = {
            "id": "source-01",
            "path": "SUBJECT/sources/L01/source.srt",
            "sha256": digest(self.source_path),
            "role": "transcript",
            "inspection_status": "inspected",
            "inspection_reason": None,
        }
        self.manifest = {
            "schema_version": 3,
            "skill": "generate-note-from-sources",
            "run_id": self.run_id,
            "subject": "SUBJECT",
            "entry_id": "entry",
            "status": "in_progress",
            "started_at": "2026-08-11T09:00:00+09:00",
            "completed_at": None,
            "settings": {"path": "SUBJECT/.source-note-settings.json", "sha256": digest(self.settings_path)},
            "style": {"path": "SUBJECT/.note-style.json", "sha256": digest(self.style_path)},
            "sources": [source_record],
            "outputs": {"note_name": "Entry", "raw_note": "SUBJECT/Entry_generated.md", "refined_note": "SUBJECT/Entry.md"},
            "failure": None,
        }
        self.operation_log = {
            "schema_version": 3,
            "skill": "generate-note-from-sources",
            "run_id": self.run_id,
            "preflight": {
                "outputs": {
                    "raw_note": {"path": "SUBJECT/Entry_generated.md", "existed_before": False},
                    "refined_note": {"path": "SUBJECT/Entry.md", "existed_before": False},
                },
                "protected_files": [
                    {"path": "SUBJECT/.source-note-settings.json", "sha256_before": digest(self.settings_path)},
                    {"path": "SUBJECT/.note-style.json", "sha256_before": digest(self.style_path)},
                ],
            },
            "material_operations": [
                {
                    "source_id": "source-01",
                    "action": "move",
                    "from": "SUBJECT/sources/L01/source.srt",
                    "to": "SUBJECT/sources/L01/source.srt",
                    "sha256_before": digest(self.source_path),
                    "destination_existed_before": False,
                    "status": "not_required",
                    "completed_at": None,
                    "failure": None,
                    "reason": "already_at_destination",
                }
            ],
        }
        mapping = {
            "note_entity": {"path": "SUBJECT/Entry_generated.md", "head": "Entry", "hash16": digest(self.raw_path)[:16]},
            "status": "mapped",
            "evidence": [{"source_id": "source-01", "locators": [{"kind": "line_range", "start": 1, "end": 3}]}],
            "source_gap": None,
        }
        self.index = {
            "schema_version": 3,
            "skill": "generate-note-from-sources",
            "run_id": self.run_id,
            "entry_id": "entry",
            "raw_note": "SUBJECT/Entry_generated.md",
            "refined_note": "SUBJECT/Entry.md",
            "sources": [source_record],
            "mappings": [mapping],
            "block_mappings": [],
            "checks": [],
        }
        self.persist_run()

    def tearDown(self) -> None:
        self.temporary.cleanup()

    @staticmethod
    def write(path: Path, value: object) -> None:
        path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def persist_run(self) -> None:
        self.write(self.run_dir / "run-manifest.json", self.manifest)
        self.write(self.run_dir / "operation-log.json", self.operation_log)
        self.write(self.run_dir / "source-index.json", self.index)

    def refresh_settings_hash(self) -> None:
        self.write(self.settings_path, self.settings)
        value = digest(self.settings_path)
        self.manifest["settings"]["sha256"] = value
        for item in self.operation_log["preflight"]["protected_files"]:
            if item["path"].endswith(".source-note-settings.json"):
                item["sha256_before"] = value

    def refresh_style_hash(self) -> None:
        self.write(self.style_path, self.style)
        value = digest(self.style_path)
        self.manifest["style"]["sha256"] = value
        for item in self.operation_log["preflight"]["protected_files"]:
            if item["path"].endswith(".note-style.json"):
                item["sha256_before"] = value

    def run_validation(self, finalize: bool = False) -> tuple[int, set[str]]:
        self.persist_run()
        code = validate_run(self.repo, self.run_dir, finalize)
        report_path = self.run_dir / "validation-report-schema-v3.json"
        report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.exists() else {"errors": []}
        return code, {item["code"] for item in report["errors"]}

    def assert_fails_with(self, expected: str, finalize: bool = False) -> None:
        code, codes = self.run_validation(finalize)
        self.assertNotEqual(code, 0)
        self.assertIn(expected, codes)


class BaselineAndStateTests(RunFixture):
    def test_valid_file_level_run_and_finalize_idempotence(self) -> None:
        code, codes = self.run_validation()
        self.assertEqual((code, codes), (0, set()))
        code, codes = self.run_validation(finalize=True)
        self.assertEqual((code, codes), (0, set()))
        completed = json.loads((self.run_dir / "run-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(completed["status"], "completed")
        self.assertIsNotNone(completed["completed_at"])
        self.assertIsNone(completed["failure"])
        first_time = completed["completed_at"]
        self.manifest = completed
        code, codes = self.run_validation(finalize=True)
        self.assertEqual((code, codes), (0, set()))
        again = json.loads((self.run_dir / "run-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(again["completed_at"], first_time)

    def test_invalid_status_and_timestamps(self) -> None:
        cases = [
            ("status", "banana", "INVALID_RUN_STATUS"),
            ("started_at", "ordinary", "INVALID_ISO_TIMESTAMP"),
            ("started_at", "2026-02-30T10:00:00+09:00", "INVALID_ISO_TIMESTAMP"),
            ("started_at", "2026-08-11T09:00:00", "TIMEZONE_REQUIRED"),
        ]
        for field, value, expected in cases:
            with self.subTest(field=field, value=value):
                original = self.manifest[field]
                self.manifest[field] = value
                self.assert_fails_with(expected)
                self.manifest[field] = original

    def test_run_id_calendar_timestamp_is_validated(self) -> None:
        self.manifest["run_id"] = "202613400900-subject-entry"
        self.operation_log["run_id"] = self.manifest["run_id"]
        self.index["run_id"] = self.manifest["run_id"]
        self.assert_fails_with("INVALID_RUN_ID_TIME")

    def test_state_constraints(self) -> None:
        cases = [
            ({"status": "completed", "completed_at": None}, "COMPLETED_AT_REQUIRED"),
            ({"status": "in_progress", "completed_at": "2026-08-11T10:00:00+09:00"}, "COMPLETED_AT_NOT_NULL"),
            ({"status": "failed", "failure": ""}, "FAILURE_REQUIRED"),
            ({"status": "abandoned", "failure": {}}, "FAILURE_REQUIRED"),
            ({"status": "completed", "completed_at": "2026-08-11T08:00:00+09:00"}, "COMPLETED_BEFORE_STARTED"),
            ({"status": "completed", "completed_at": "bad"}, "INVALID_ISO_TIMESTAMP"),
        ]
        for changes, expected in cases:
            with self.subTest(expected=expected):
                backup = dict(self.manifest)
                self.manifest.update(changes)
                if changes["status"] in {"failed", "abandoned"} and "failure" not in changes:
                    self.manifest["failure"] = "reason"
                self.assert_fails_with(expected)
                self.manifest = backup

    def test_failed_and_abandoned_finalize_leave_manifest_unchanged(self) -> None:
        for status in ("failed", "abandoned"):
            with self.subTest(status=status):
                self.manifest["status"] = status
                self.manifest["failure"] = {"code": "STOP"}
                self.persist_run()
                before = (self.run_dir / "run-manifest.json").read_bytes()
                code = validate_run(self.repo, self.run_dir, True)
                self.assertEqual(code, 1)
                self.assertEqual((self.run_dir / "run-manifest.json").read_bytes(), before)
                report = json.loads((self.run_dir / "validation-report-schema-v3.json").read_text(encoding="utf-8"))
                self.assertIn("FINALIZE_STATE_NOT_ALLOWED", {item["code"] for item in report["errors"]})
                self.manifest["status"] = "in_progress"
                self.manifest["failure"] = None

    def test_future_started_at_cannot_finalize_and_manifest_is_unchanged(self) -> None:
        self.manifest["started_at"] = "2999-01-01T00:00:00+00:00"
        self.persist_run()
        before = (self.run_dir / "run-manifest.json").read_bytes()
        code = validate_run(self.repo, self.run_dir, True)
        self.assertEqual(code, 1)
        self.assertEqual((self.run_dir / "run-manifest.json").read_bytes(), before)
        report = json.loads((self.run_dir / "validation-report-schema-v3.json").read_text(encoding="utf-8"))
        self.assertIn("FINALIZE_BEFORE_STARTED", {item["code"] for item in report["errors"]})


class PathAndNamingTests(RunFixture):
    def test_noncanonical_settings_and_style_paths(self) -> None:
        self.manifest["settings"]["path"] = "SUBJECT/settings.json"
        self.assert_fails_with("NON_CANONICAL_SETTINGS_PATH")
        self.manifest["settings"]["path"] = "SUBJECT/.source-note-settings.json"
        self.manifest["style"]["path"] = "SUBJECT/style.json"
        self.assert_fails_with("NON_CANONICAL_STYLE_PATH")

    def test_path_dot_dotdot_empty_and_drive_rejections(self) -> None:
        values = ["SUBJECT/./source.srt", "SUBJECT/../source.srt", "SUBJECT//source.srt", "C:/source.srt"]
        for value in values:
            with self.subTest(value=value):
                original = self.manifest["sources"][0]["path"]
                self.manifest["sources"][0]["path"] = value
                self.index["sources"] = self.manifest["sources"]
                self.assert_fails_with("UNSAFE_PATH")
                self.manifest["sources"][0]["path"] = original
                self.index["sources"] = self.manifest["sources"]

    def test_wrong_run_root_and_run_id_basename(self) -> None:
        other = self.subject / "other-runs"; other.mkdir()
        self.settings["paths"]["run_root"] = "SUBJECT/other-runs"
        self.refresh_settings_hash()
        self.assert_fails_with("NON_CANONICAL_RUN_DIRECTORY")
        self.settings["paths"]["run_root"] = "SUBJECT/.workflow-runs"
        self.refresh_settings_hash()
        self.manifest["run_id"] = "202608110901-subject-other"
        self.assert_fails_with("RUN_DIR_ID_MISMATCH")

    def test_source_style_and_template_must_be_regular_files(self) -> None:
        self.manifest["sources"][0]["path"] = "SUBJECT/sources/L01"
        self.index["sources"] = self.manifest["sources"]
        self.assert_fails_with("INVALID_SOURCE_FILE")
        self.manifest["sources"][0]["path"] = "SUBJECT/sources/L01/source.srt"
        self.index["sources"] = self.manifest["sources"]
        self.style_path.unlink(); self.style_path.mkdir()
        self.assert_fails_with("INVALID_STYLE_FILE")
        self.style_path.rmdir(); self.write(self.style_path, self.style); self.refresh_style_hash()
        template_dir = self.subject / "template"; template_dir.mkdir()
        self.settings["paths"]["template_note"] = "SUBJECT/template"
        self.refresh_settings_hash()
        self.assert_fails_with("INVALID_TEMPLATE_NOTE")

    def test_missing_run_directory_is_not_created_and_has_no_report(self) -> None:
        missing = self.run_root / "202608110902-subject-missing"
        self.assertEqual(validate_run(self.repo, missing, False), 1)
        self.assertFalse(missing.exists())
        self.assertFalse((missing / "validation-report-schema-v3.json").exists())

    def test_symlink_escape_is_rejected(self) -> None:
        outside = self.repo / "outside.txt"; outside.write_text("outside", encoding="utf-8")
        link = self.subject / "escape.txt"
        try:
            link.symlink_to(outside)
        except OSError as exc:
            self.skipTest(f"symlinks unavailable: {exc}")
        self.manifest["sources"][0]["path"] = "SUBJECT/escape.txt"
        self.manifest["sources"][0]["sha256"] = digest(outside)
        self.index["sources"] = self.manifest["sources"]
        self.assert_fails_with("PATH_OUTSIDE_SUBJECT")

    def test_default_custom_literal_suffix_and_exact_outputs(self) -> None:
        code, _ = self.run_validation()
        self.assertEqual(code, 0)
        self.settings["naming"]["raw_note_suffix"] = "_[v1]+"
        self.manifest["outputs"]["raw_note"] = "SUBJECT/Entry_[v1]+.md"
        self.operation_log["preflight"]["outputs"]["raw_note"]["path"] = "SUBJECT/Entry_[v1]+.md"
        self.index["raw_note"] = "SUBJECT/Entry_[v1]+.md"
        self.index["mappings"][0]["note_entity"]["path"] = "SUBJECT/Entry_[v1]+.md"
        new_raw = self.subject / "Entry_[v1]+.md"
        self.raw_path.rename(new_raw); self.raw_path = new_raw
        self.index["mappings"][0]["note_entity"]["hash16"] = digest(new_raw)[:16]
        self.refresh_settings_hash()
        code, codes = self.run_validation()
        self.assertEqual((code, codes), (0, set()))

    def test_invalid_suffixes_and_note_name_fullmatch(self) -> None:
        for suffix in ("", "/x", "\\x", ".md"):
            with self.subTest(suffix=suffix):
                self.settings["naming"]["raw_note_suffix"] = suffix
                self.refresh_settings_hash()
                self.assert_fails_with("INVALID_RAW_SUFFIX")
        self.settings["naming"]["raw_note_suffix"] = "_generated"
        self.settings["naming"]["note_name_pattern"] = "Entry"
        self.manifest["outputs"]["note_name"] = "xEntry"
        self.refresh_settings_hash()
        self.assert_fails_with("NOTE_NAME_PATTERN_MISMATCH")

    def test_raw_refined_and_head_mismatches(self) -> None:
        mutations = [
            (lambda: self.manifest["outputs"].update(raw_note="SUBJECT/Wrong_generated.md"), "RAW_OUTPUT_MISMATCH"),
            (lambda: self.manifest["outputs"].update(refined_note="SUBJECT/Wrong.md"), "REFINED_OUTPUT_MISMATCH"),
            (lambda: self.index["mappings"][0]["note_entity"].update(head="Wrong"), "NOTE_HEAD_MISMATCH"),
        ]
        for mutate, expected in mutations:
            with self.subTest(expected=expected):
                manifest_backup = json.loads(json.dumps(self.manifest)); index_backup = json.loads(json.dumps(self.index))
                mutate(); self.assert_fails_with(expected)
                self.manifest, self.index = manifest_backup, index_backup


class OperationAndHashTests(RunFixture):
    def test_output_and_destination_preexistence(self) -> None:
        targets = [
            (self.operation_log["preflight"]["outputs"]["raw_note"], "OUTPUT_EXISTED_BEFORE"),
            (self.operation_log["preflight"]["outputs"]["refined_note"], "OUTPUT_EXISTED_BEFORE"),
            (self.operation_log["material_operations"][0], "DESTINATION_EXISTED_BEFORE"),
        ]
        for target, expected in targets:
            with self.subTest(expected=expected):
                key = "destination_existed_before" if "destination_existed_before" in target else "existed_before"
                target[key] = True; self.assert_fails_with(expected); target[key] = False

    def test_operation_status_constraints(self) -> None:
        operation = self.operation_log["material_operations"][0]
        cases = [
            ({"status": "planned", "reason": None}, "PLANNED_OPERATION"),
            ({"status": "failed", "failure": None}, "OPERATION_FAILURE_REQUIRED"),
            ({"status": "completed", "completed_at": None, "failure": None}, "OPERATION_COMPLETED_AT_REQUIRED"),
            ({"status": "not_required", "reason": ""}, "OPERATION_REASON_REQUIRED"),
        ]
        for changes, expected in cases:
            with self.subTest(expected=expected):
                backup = dict(operation); operation.update(changes)
                self.assert_fails_with(expected)
                operation.clear(); operation.update(backup)

    def test_completed_operation_and_already_at_destination_pass(self) -> None:
        code, _ = self.run_validation(); self.assertEqual(code, 0)
        operation = self.operation_log["material_operations"][0]
        operation.update({"from": "incoming/source.srt", "status": "completed", "completed_at": "2026-08-11T09:01:00+09:00", "failure": None, "reason": None})
        code, codes = self.run_validation(); self.assertEqual((code, codes), (0, set()))

    def test_completed_self_move_is_rejected(self) -> None:
        operation = self.operation_log["material_operations"][0]
        operation.update(status="completed", completed_at="2026-08-11T09:01:00+09:00", failure=None)
        self.assert_fails_with("SELF_MATERIAL_OPERATION")

    def test_move_preserves_filename_and_action_matches(self) -> None:
        operation = self.operation_log["material_operations"][0]
        operation["from"] = "incoming/other.srt"
        self.assert_fails_with("FILENAME_NOT_PRESERVED")
        operation["from"] = "incoming/source.srt"
        operation["action"] = "copy"
        self.assert_fails_with("OPERATION_ACTION_MISMATCH")

    def test_operation_destination_and_hash_match_admitted_source(self) -> None:
        operation = self.operation_log["material_operations"][0]
        operation["to"] = "SUBJECT/sources/L01/other.srt"
        self.assert_fails_with("OPERATION_DESTINATION_MISMATCH")
        operation["to"] = "SUBJECT/sources/L01/source.srt"
        operation["sha256_before"] = "0" * 64
        self.assert_fails_with("OPERATION_HASH_MISMATCH")

    def test_settings_and_style_hash_changes_fail(self) -> None:
        self.settings["cleanup"]["delete_generated_intermediates_after_success"] = True
        self.write(self.settings_path, self.settings)
        self.assert_fails_with("SETTINGS_HASH_MISMATCH")
        self.write(self.settings_path, {**self.settings, "cleanup": {"delete_generated_intermediates_after_success": False}})
        self.style["processing"]["changed"] = True
        self.write(self.style_path, self.style)
        self.assert_fails_with("STYLE_HASH_MISMATCH")

    def test_default_settings_action_is_move(self) -> None:
        self.assertEqual(self.settings["material_handling"]["action"], "move")


class MappingAndLocatorTests(RunFixture):
    def enable_blocks(self, blocks: object) -> None:
        self.settings["evidence_mapping"]["block_level_enabled"] = True
        self.index["block_mappings"] = blocks
        self.refresh_settings_hash()

    def mapped_block(self, block_id: str = "block-001", start: int = 1, end: int = 5) -> dict[str, object]:
        return {
            "block_id": block_id,
            "note_range": {"start_line": start, "end_line": end},
            "status": "mapped",
            "evidence": [{"source_id": "source-01", "locators": [{"kind": "time_range", "start": "00:00:00.100", "end": "00:00:01.900"}]}],
            "source_gap": None,
        }

    def test_block_switch_off_and_on_contract(self) -> None:
        code, _ = self.run_validation(); self.assertEqual(code, 0)
        self.index["block_mappings"] = [self.mapped_block()]
        self.assert_fails_with("BLOCK_MAPPINGS_DISABLED")
        for blocks in (None, []):
            with self.subTest(blocks=blocks):
                self.enable_blocks(blocks)
                self.assert_fails_with("BLOCK_MAPPINGS_REQUIRED")
        self.enable_blocks([self.mapped_block()])
        code, codes = self.run_validation(); self.assertEqual((code, codes), (0, set()))

    def test_block_ids_ranges_and_evidence(self) -> None:
        cases = [
            ([self.mapped_block("dup"), self.mapped_block("dup")], "DUPLICATE_BLOCK_ID"),
            ([self.mapped_block(start=5, end=1)], "REVERSED_NOTE_RANGE"),
            ([self.mapped_block(end=99)], "NOTE_RANGE_OUT_OF_RANGE"),
        ]
        for blocks, expected in cases:
            with self.subTest(expected=expected):
                self.enable_blocks(blocks); self.assert_fails_with(expected)
        gap = {"block_id": "gap", "note_range": {"start_line": 1, "end_line": 2}, "status": "source_gap", "evidence": [], "source_gap": "not available"}
        self.enable_blocks([gap])
        self.assert_fails_with("NO_BLOCK_LEVEL_EVIDENCE")
        self.enable_blocks([gap, self.mapped_block("mapped", 3, 5)])
        code, codes = self.run_validation(); self.assertEqual((code, codes), (0, set()))

    def test_file_level_mapping_is_mandatory_and_mapped(self) -> None:
        mapping = json.loads(json.dumps(self.index["mappings"][0]))
        self.index["mappings"] = []
        self.assert_fails_with("INVALID_MAPPING_COUNT")
        self.index["mappings"] = [mapping, json.loads(json.dumps(mapping))]
        self.assert_fails_with("INVALID_MAPPING_COUNT")

    def test_file_level_source_gap_cannot_complete(self) -> None:
        mapping = self.index["mappings"][0]
        mapping.update(status="source_gap", evidence=[], source_gap="gap")
        self.assert_fails_with("NO_FILE_LEVEL_EVIDENCE")

    def test_locator_kind_ranges_native_id_and_fractional_order(self) -> None:
        validation = Validation()
        validate_locator({"kind": "unknown"}, "source", self.source_path, validation)
        validate_locator({"kind": "line_range", "start": 3, "end": 2}, "source", self.source_path, validation)
        validate_locator({"kind": "line_range", "start": 0, "end": 2}, "source", self.source_path, validation)
        validate_locator({"kind": "native_id", "value": ""}, "source", self.source_path, validation)
        validate_locator({"kind": "time_range", "start": "00:00:01.900", "end": "00:00:01.100"}, "source", self.source_path, validation)
        codes = {item["code"] for item in validation.errors}
        self.assertTrue({"UNKNOWN_LOCATOR_KIND", "REVERSED_LOCATOR_RANGE", "INVALID_LOCATOR_RANGE", "INVALID_NATIVE_ID", "REVERSED_TIME_RANGE"}.issubset(codes))

    def test_locator_type_specific_reversed_ranges(self) -> None:
        cases = [
            ({"kind": "page_range", "start": 2, "end": 1}, "REVERSED_LOCATOR_RANGE"),
            ({"kind": "slide_range", "start": 2, "end": 1}, "REVERSED_LOCATOR_RANGE"),
            ({"kind": "paragraph_range", "start": 2, "end": 1}, "REVERSED_LOCATOR_RANGE"),
        ]
        for locator, expected in cases:
            with self.subTest(kind=locator["kind"]):
                validation = Validation(); validate_locator(locator, "source", self.source_path, validation)
                self.assertIn(expected, {item["code"] for item in validation.errors})

    def test_line_and_srt_upper_bounds(self) -> None:
        validation = Validation()
        validate_locator({"kind": "line_range", "start": 1, "end": 99}, "source", self.source_path, validation)
        validate_locator({"kind": "time_range", "start": "00:00:00.000", "end": "00:00:09.000"}, "source", self.source_path, validation)
        self.assertEqual(sum(item["code"] == "LOCATOR_OUT_OF_RANGE" for item in validation.errors), 2)

    def test_unreliable_pdf_boundary_warns_without_hard_range_failure(self) -> None:
        pdf = self.subject / "dummy.pdf"; pdf.write_bytes(b"not a real PDF /Type /Page /Type /Page")
        validation = Validation()
        validate_locator({"kind": "page_range", "start": 1, "end": 50}, "source", pdf, validation)
        self.assertNotIn("LOCATOR_OUT_OF_RANGE", {item["code"] for item in validation.errors})
        self.assertIn("PDF_PAGE_BOUNDARY_UNAVAILABLE", {item["code"] for item in validation.warnings})


class RobustnessTests(RunFixture):
    def test_malformed_manifest_generates_structured_report(self) -> None:
        (self.run_dir / "run-manifest.json").write_text("{", encoding="utf-8")
        code = validate_run(self.repo, self.run_dir, False)
        self.assertEqual(code, 1)
        report = json.loads((self.run_dir / "validation-report-schema-v3.json").read_text(encoding="utf-8"))
        self.assertIn("INVALID_MANIFEST", {item["code"] for item in report["errors"]})

    def test_json_path_directory_is_structured(self) -> None:
        path = self.run_dir / "source-index.json"; path.unlink(); path.mkdir()
        code = validate_run(self.repo, self.run_dir, False)
        self.assertEqual(code, 1)
        report = json.loads((self.run_dir / "validation-report-schema-v3.json").read_text(encoding="utf-8"))
        self.assertIn("INVALID_SOURCE_INDEX", {item["code"] for item in report["errors"]})

    def test_raw_frontmatter_body_and_code_status_fail(self) -> None:
        for content in ("status: raw\n", "```\nstatus: raw\n```\n"):
            with self.subTest(content=content):
                self.raw_path.write_text(content, encoding="utf-8")
                self.index["mappings"][0]["note_entity"]["hash16"] = digest(self.raw_path)[:16]
                self.assert_fails_with("RAW_FRONTMATTER_MISSING")

    def test_run_artifact_symlink_escape_is_rejected(self) -> None:
        outside = self.repo / "outside-index.json"
        self.write(outside, self.index)
        index_path = self.run_dir / "source-index.json"
        index_path.unlink()
        try:
            index_path.symlink_to(outside)
        except OSError as exc:
            self.skipTest(f"symlinks unavailable: {exc}")
        code = validate_run(self.repo, self.run_dir, False)
        self.assertEqual(code, 1)
        report = json.loads((self.run_dir / "validation-report-schema-v3.json").read_text(encoding="utf-8"))
        self.assertIn("RUN_ARTIFACT_SYMLINK", {item["code"] for item in report["errors"]})

    def test_missing_generated_directory_blocks_finalize_without_manifest_change(self) -> None:
        (self.run_dir / "generated").rmdir()
        self.persist_run()
        before = (self.run_dir / "run-manifest.json").read_bytes()
        code = validate_run(self.repo, self.run_dir, True)
        self.assertEqual(code, 1)
        self.assertEqual((self.run_dir / "run-manifest.json").read_bytes(), before)
        report = json.loads((self.run_dir / "validation-report-schema-v3.json").read_text(encoding="utf-8"))
        self.assertIn("INVALID_GENERATED_DIRECTORY", {item["code"] for item in report["errors"]})

    def test_unhashable_source_id_and_protected_path_are_structured(self) -> None:
        self.manifest["sources"][0]["id"] = []
        self.index["sources"] = self.manifest["sources"]
        self.operation_log["preflight"]["protected_files"][0]["path"] = []
        code, codes = self.run_validation()
        self.assertEqual(code, 1)
        self.assertIn("INVALID_SOURCE_ID", codes)
        self.assertIn("INVALID_PROTECTED_FILE", codes)

    def test_unhashable_operation_source_id_is_structured(self) -> None:
        self.operation_log["material_operations"][0]["source_id"] = []
        code, codes = self.run_validation()
        self.assertEqual(code, 1)
        self.assertIn("INVALID_OPERATION_SOURCE", codes)


if __name__ == "__main__":
    unittest.main()
