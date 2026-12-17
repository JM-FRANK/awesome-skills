from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path


sys.dont_write_bytecode = True
SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPTS = SKILL_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS))

import migrate_subject_v3  # noqa: E402
from workflow_contract import (  # noqa: E402
    ContractError,
    atomic_create_json,
    parse_raw_note_path,
    validate_style_document,
)


class MigrationToolTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.repo = Path(self.temporary.name).resolve()
        self.subject = self.repo / "SUBJECT"
        (self.subject / "sources" / "L01").mkdir(parents=True)
        (self.subject / ".workflow-runs" / "legacy-run").mkdir(parents=True)
        self.legacy = self.subject / ".note-style.md"
        self.legacy.write_text(
            "# Subject Style\n\n"
            "## Presentation\n\n- Render this way.\n\n"
            "```text\n## Not A Section\n```\n\n"
            "## Processing\n\n- Process this way.\n",
            encoding="utf-8",
        )
        (self.subject / "Entry_generated.md").write_text("raw", encoding="utf-8")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def call(self, arguments: list[str]) -> tuple[int, dict[str, object]]:
        args = migrate_subject_v3.build_parser().parse_args(arguments)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = migrate_subject_v3.run(args)
        return code, json.loads(output.getvalue())

    def common(self, command: str) -> list[str]:
        return [command, "--repo-root", str(self.repo), "--subject", "SUBJECT"]

    def mapped(self, command: str, confirm: bool = False) -> list[str]:
        arguments = [
            *self.common(command),
            "--presentation-section",
            "Presentation",
            "--processing-section",
            "Processing",
        ]
        if confirm:
            arguments.append("--confirm")
        return arguments

    def v2_settings(self) -> dict[str, object]:
        settings = migrate_subject_v3.default_settings("SUBJECT")
        settings["schema_version"] = 2
        settings["paths"]["style_file"] = "SUBJECT/.note-style.md"
        settings["naming"] = {
            "source_directory_pattern": "^[^/]+$",
            "raw_note_pattern": r"^.+_generated\.md$",
            "refined_note_pattern": r"^.+\.md$",
        }
        settings.pop("evidence_mapping")
        return settings

    def test_plan_without_mapping_is_blocked_and_read_only(self) -> None:
        before = self.legacy.read_bytes()
        code, result = self.call(self.common("plan"))
        self.assertEqual(code, 1)
        self.assertEqual(result["result"], "blocked")
        self.assertIn(
            "UNASSIGNED_LEGACY_SECTIONS",
            {item["code"] for item in result["errors"]},
        )
        self.assertEqual(
            result["style"]["detected_sections"], ["Presentation", "Processing"]
        )
        self.assertFalse((self.subject / ".note-style.json").exists())
        self.assertFalse((self.subject / ".source-note-settings.json").exists())
        self.assertEqual(self.legacy.read_bytes(), before)

    def test_ready_plan_inventories_without_renaming(self) -> None:
        code, result = self.call(self.mapped("plan"))
        self.assertEqual(code, 0)
        self.assertEqual(result["result"], "ready")
        self.assertEqual(result["settings"]["action"], "create_v3")
        self.assertEqual(
            result["style"]["action"], "create_json_from_explicit_section_map"
        )
        warnings = {item["code"] for item in result["warnings"]}
        self.assertIn("RAW_REFINED_PAIR_MISSING", warnings)
        self.assertIn("HISTORICAL_RUNS_PRESERVED", warnings)
        self.assertTrue((self.subject / "Entry_generated.md").exists())

    def test_run_inventory_uses_manifest_schema(self) -> None:
        v2_run = self.subject / ".workflow-runs" / "v2-run"
        v2_run.mkdir()
        (v2_run / "run-manifest.json").write_text(
            json.dumps({"schema_version": 2}), encoding="utf-8"
        )
        v3_run = self.subject / ".workflow-runs" / "v3-run"
        v3_run.mkdir()
        (v3_run / "run-manifest.json").write_text(
            json.dumps({"schema_version": 3}), encoding="utf-8"
        )
        unknown_run = self.subject / ".workflow-runs" / "unknown-run"
        unknown_run.mkdir()
        (unknown_run / "run-manifest.json").write_text("{}", encoding="utf-8")

        code, result = self.call(self.mapped("plan"))

        self.assertEqual(code, 0)
        inventory = result["inventory"]
        self.assertEqual(inventory["legacy_run_directories"], ["SUBJECT/.workflow-runs/legacy-run"])
        self.assertEqual(inventory["v2_run_directories"], ["SUBJECT/.workflow-runs/v2-run"])
        self.assertEqual(inventory["v3_run_directories"], ["SUBJECT/.workflow-runs/v3-run"])
        self.assertEqual(
            inventory["unknown_schema_run_directories"],
            ["SUBJECT/.workflow-runs/unknown-run"],
        )

    def test_apply_requires_confirmation(self) -> None:
        code, result = self.call(self.mapped("apply"))
        self.assertEqual(code, 1)
        self.assertEqual(result["errors"][0]["code"], "CONFIRMATION_REQUIRED")
        self.assertFalse((self.subject / ".note-style.json").exists())

    def test_apply_creates_v3_files_and_preserves_legacy(self) -> None:
        legacy_before = self.legacy.read_bytes()
        code, result = self.call(self.mapped("apply", confirm=True))
        self.assertEqual(code, 0)
        self.assertEqual(result["result"], "applied")
        settings = json.loads(
            (self.subject / ".source-note-settings.json").read_text(encoding="utf-8")
        )
        style = json.loads((self.subject / ".note-style.json").read_text(encoding="utf-8"))
        self.assertEqual(settings["schema_version"], 3)
        self.assertEqual(settings["material_handling"]["action"], "move")
        self.assertFalse(settings["evidence_mapping"]["block_level_enabled"])
        self.assertEqual(validate_style_document(style), [])
        self.assertEqual(
            list(style["presentation"]["legacy_markdown_sections"]),
            ["Presentation"],
        )
        self.assertEqual(
            list(style["processing"]["legacy_markdown_sections"]),
            ["Processing"],
        )
        self.assertIn(
            "## Not A Section",
            style["presentation"]["legacy_markdown_sections"]["Presentation"],
        )
        self.assertEqual(self.legacy.read_bytes(), legacy_before)
        self.assertTrue((self.subject / ".workflow-runs" / "legacy-run").is_dir())

    def test_duplicate_or_unknown_section_mapping_is_blocked(self) -> None:
        duplicate = [
            *self.mapped("plan"),
            "--processing-section",
            "Presentation",
        ]
        code, result = self.call(duplicate)
        self.assertEqual(code, 1)
        self.assertIn(
            "DUPLICATE_SECTION_ASSIGNMENT",
            {item["code"] for item in result["errors"]},
        )
        unknown = [
            *self.common("plan"),
            "--presentation-section",
            "Unknown",
            "--processing-section",
            "Processing",
        ]
        code, result = self.call(unknown)
        self.assertEqual(code, 1)
        self.assertIn("UNKNOWN_LEGACY_SECTION", {item["code"] for item in result["errors"]})

    def test_duplicate_legacy_heading_is_rejected(self) -> None:
        self.legacy.write_text("## Same\nA\n## Same\nB\n", encoding="utf-8")
        code, result = self.call(self.common("plan"))
        self.assertEqual(code, 1)
        self.assertEqual(result["errors"][0]["code"], "DUPLICATE_LEGACY_HEADING")

    def test_existing_style_and_settings_are_not_overwritten(self) -> None:
        code, _ = self.call(self.mapped("apply", confirm=True))
        self.assertEqual(code, 0)
        settings_before = (self.subject / ".source-note-settings.json").read_bytes()
        style_before = (self.subject / ".note-style.json").read_bytes()
        code, result = self.call(self.common("apply") + ["--confirm"])
        self.assertEqual(code, 0)
        self.assertEqual(result["created"], [])
        self.assertEqual((self.subject / ".source-note-settings.json").read_bytes(), settings_before)
        self.assertEqual((self.subject / ".note-style.json").read_bytes(), style_before)

    def test_existing_invalid_v3_settings_are_reported(self) -> None:
        code, _ = self.call(self.mapped("apply", confirm=True))
        self.assertEqual(code, 0)
        settings_path = self.subject / ".source-note-settings.json"
        settings = json.loads(settings_path.read_text(encoding="utf-8"))
        settings["material_handling"]["action"] = "guess"
        settings_path.write_text(json.dumps(settings), encoding="utf-8")
        code, result = self.call(self.common("plan"))
        self.assertEqual(code, 1)
        self.assertIn(
            "INVALID_MATERIAL_ACTION", {item["code"] for item in result["errors"]}
        )

    def test_existing_invalid_v3_settings_are_blocked_with_pending_style(self) -> None:
        settings = migrate_subject_v3.default_settings("SUBJECT")
        settings["material_handling"]["action"] = "guess"
        settings_path = self.subject / ".source-note-settings.json"
        settings_path.write_text(json.dumps(settings), encoding="utf-8")
        before = settings_path.read_bytes()

        code, result = self.call(self.mapped("plan"))

        self.assertEqual(code, 1)
        self.assertEqual(result["settings"]["action"], "blocked")
        self.assertIn(
            "INVALID_MATERIAL_ACTION", {item["code"] for item in result["errors"]}
        )
        self.assertEqual(settings_path.read_bytes(), before)
        self.assertFalse((self.subject / ".note-style.json").exists())

    def test_malformed_v2_returns_structured_error(self) -> None:
        settings = self.v2_settings()
        settings.pop("subject_root")
        settings_path = self.subject / ".source-note-settings.json"
        settings_path.write_text(json.dumps(settings), encoding="utf-8")

        code, result = self.call(self.mapped("plan"))

        self.assertEqual(code, 1)
        self.assertEqual(result["result"], "blocked")
        self.assertIn("INVALID_SETTINGS_V2", {item["code"] for item in result["errors"]})

    def test_invalid_v2_candidate_is_not_overwritten(self) -> None:
        settings = self.v2_settings()
        settings["material_handling"]["action"] = "guess"
        settings_path = self.subject / ".source-note-settings.json"
        settings_path.write_text(json.dumps(settings), encoding="utf-8")
        before = settings_path.read_bytes()

        code, result = self.call(self.mapped("apply", confirm=True))

        self.assertEqual(code, 1)
        self.assertEqual(result["settings"]["action"], "blocked")
        self.assertIn(
            "INVALID_MATERIAL_ACTION", {item["code"] for item in result["errors"]}
        )
        self.assertEqual(settings_path.read_bytes(), before)
        self.assertFalse((self.subject / ".note-style.json").exists())

    def test_legacy_hash_change_between_plan_and_apply_is_blocked(self) -> None:
        args = migrate_subject_v3.build_parser().parse_args(self.mapped("apply", confirm=True))
        plan, settings_candidate, style_candidate = migrate_subject_v3.build_plan(args)
        self.legacy.write_text(self.legacy.read_text(encoding="utf-8") + "\nchanged\n", encoding="utf-8")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = migrate_subject_v3.apply_plan(
                plan, settings_candidate, style_candidate, confirmed=True
            )
        result = json.loads(output.getvalue())
        self.assertEqual(code, 1)
        self.assertEqual(result["errors"][0]["code"], "LEGACY_STYLE_CHANGED")
        self.assertFalse((self.subject / ".note-style.json").exists())
        self.assertFalse((self.subject / ".source-note-settings.json").exists())

    def test_custom_v2_naming_is_not_guessed(self) -> None:
        settings = self.v2_settings()
        settings["naming"]["raw_note_pattern"] = r"^SUBJECT_L\d{2}(?:、[^、]+)+_generated\.md$"
        settings["naming"]["refined_note_pattern"] = r"^SUBJECT_L\d{2}(?:、[^、]+)+\.md$"
        (self.subject / ".source-note-settings.json").write_text(
            json.dumps(settings), encoding="utf-8"
        )
        code, result = self.call(self.mapped("plan"))
        self.assertEqual(code, 1)
        self.assertIn(
            "CUSTOM_NAMING_REQUIRES_CONFIRMATION",
            {item["code"] for item in result["errors"]},
        )
        code, result = self.call(
            [*self.mapped("plan"), "--confirm-custom-naming"]
        )
        self.assertEqual(code, 0)
        self.assertEqual(result["result"], "ready")
        self.assertEqual(
            result["settings"]["candidate"]["naming"]["note_name_pattern"],
            r"^SUBJECT_L\d{2}(?:、[^、]+)+$",
        )

    def test_non_decomposable_custom_v2_naming_is_blocked(self) -> None:
        settings = self.v2_settings()
        settings["naming"]["raw_note_pattern"] = "^raw-.+\\.md$"
        (self.subject / ".source-note-settings.json").write_text(
            json.dumps(settings), encoding="utf-8"
        )
        code, result = self.call(
            [*self.mapped("plan"), "--confirm-custom-naming"]
        )
        self.assertEqual(code, 1)
        self.assertIn(
            "CUSTOM_NAMING_NOT_DECOMPOSABLE",
            {item["code"] for item in result["errors"]},
        )

    def test_atomic_create_and_literal_raw_parser(self) -> None:
        path = self.subject / "created.json"
        atomic_create_json(path, {"x": 1})
        with self.assertRaises(FileExistsError):
            atomic_create_json(path, {"x": 2})
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"x": 1})
        note_name, raw, refined = parse_raw_note_path(
            "SUBJECT", "SUBJECT/A_[v1]+.md", ".+", "_[v1]+"
        )
        self.assertEqual((note_name, raw, refined), ("A", "SUBJECT/A_[v1]+.md", "SUBJECT/A.md"))


if __name__ == "__main__":
    unittest.main()
