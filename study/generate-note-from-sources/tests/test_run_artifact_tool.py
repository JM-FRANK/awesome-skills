from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path


sys.dont_write_bytecode = True
SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPTS = SKILL_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS))

import run_artifact_tool  # noqa: E402
from validate_run_schema_v3 import validate_run  # noqa: E402


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class RunArtifactToolTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.repo = Path(self.temporary.name).resolve()
        self.subject = self.repo / "SUBJECT"
        self.source_dir = self.subject / "sources" / "L01"
        self.run_root = self.subject / ".workflow-runs"
        self.incoming = self.subject / "incoming"
        self.source_dir.mkdir(parents=True)
        self.run_root.mkdir()
        self.incoming.mkdir()
        self.settings_path = self.subject / ".source-note-settings.json"
        self.style_path = self.subject / ".note-style.json"
        self.source_path = self.incoming / "source.txt"
        self.destination = self.source_dir / "source.txt"
        self.source_path.write_text("alpha\nbeta\n", encoding="utf-8")
        self.write_json(
            self.settings_path,
            {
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
                    "source_directory_pattern": r"^L\d{2}$",
                    "note_name_pattern": r"^SUBJECT_L\d{2}、[^、]+$",
                    "raw_note_suffix": "_generated",
                },
                "material_handling": {
                    "action": "move",
                    "preserve_filenames": True,
                    "collision_policy": "block",
                },
                "evidence_mapping": {"block_level_enabled": False},
                "cleanup": {"delete_generated_intermediates_after_success": False},
            },
        )
        self.write_json(
            self.style_path,
            {"schema_version": 1, "presentation": {}, "processing": {}},
        )
        self.run_id = "202608120900-subject-l01"
        self.run_relative = f"SUBJECT/.workflow-runs/{self.run_id}"
        self.run_dir = self.repo / self.run_relative
        self.request_path = self.repo / "request.json"
        self.write_json(
            self.request_path,
            {
                "run_id": self.run_id,
                "entry_id": "L01",
                "note_name": "SUBJECT_L01、Topic",
                "sources": [
                    {
                        "id": "source-01",
                        "from": "SUBJECT/incoming/source.txt",
                        "to": "SUBJECT/sources/L01/source.txt",
                        "role": "handout",
                    }
                ],
            },
        )

    def tearDown(self) -> None:
        self.temporary.cleanup()

    @staticmethod
    def write_json(path: Path, value: object) -> None:
        path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def invoke(self, *arguments: str) -> tuple[int, dict[str, object]]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = run_artifact_tool.main(list(arguments))
        stream = stdout.getvalue() if code == 0 else stderr.getvalue()
        return code, json.loads(stream)

    def init_run(self) -> dict[str, object]:
        code, result = self.invoke(
            "init",
            "--repo-root",
            str(self.repo),
            "--subject",
            "SUBJECT",
            "--request-file",
            str(self.request_path),
            "--started-at",
            "2026-08-11T09:00:00+09:00",
        )
        self.assertEqual(code, 0, result)
        return result

    def test_init_generates_manifest_and_planned_operation(self) -> None:
        result = self.init_run()
        self.assertEqual(result["result"], "initialized")
        self.assertTrue((self.run_dir / "generated").is_dir())
        manifest = json.loads((self.run_dir / "run-manifest.json").read_text(encoding="utf-8"))
        operation_log = json.loads((self.run_dir / "operation-log.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["settings"]["sha256"], digest(self.settings_path))
        self.assertEqual(manifest["style"]["sha256"], digest(self.style_path))
        self.assertEqual(manifest["outputs"]["raw_note"], "SUBJECT/SUBJECT_L01、Topic_generated.md")
        self.assertEqual(manifest["sources"][0]["sha256"], digest(self.source_path))
        self.assertEqual(manifest["sources"][0]["inspection_status"], "blocked")
        self.assertEqual(manifest["sources"][0]["inspection_reason"], "inspection_pending")
        operation = operation_log["material_operations"][0]
        self.assertEqual(operation["status"], "planned")
        self.assertIsNone(operation["completed_at"])
        self.assertFalse(operation["destination_existed_before"])
        self.assertFalse((self.run_dir / "source-index.json").exists())

    def test_init_blocks_output_collision_without_creating_run(self) -> None:
        (self.subject / "SUBJECT_L01、Topic.md").write_text("existing", encoding="utf-8")
        code, result = self.invoke(
            "init",
            "--repo-root",
            str(self.repo),
            "--subject",
            "SUBJECT",
            "--request-file",
            str(self.request_path),
        )
        self.assertNotEqual(code, 0)
        self.assertEqual(result["errors"][0]["code"], "OUTPUT_COLLISION")
        self.assertFalse(self.run_dir.exists())

    def test_source_already_at_destination_is_not_required(self) -> None:
        self.source_path = self.destination
        self.source_path.write_text("alpha\nbeta\n", encoding="utf-8")
        request = json.loads(self.request_path.read_text(encoding="utf-8"))
        request["sources"][0]["from"] = "SUBJECT/sources/L01/source.txt"
        self.write_json(self.request_path, request)
        self.init_run()
        operation_log = json.loads((self.run_dir / "operation-log.json").read_text(encoding="utf-8"))
        operation = operation_log["material_operations"][0]
        self.assertEqual(operation["status"], "not_required")
        self.assertEqual(operation["reason"], "already_at_destination")

    def test_end_to_end_updates_index_and_finalizes(self) -> None:
        self.init_run()
        os.replace(self.source_path, self.destination)

        code, result = self.invoke(
            "record-operation",
            "--repo-root",
            str(self.repo),
            "--run-dir",
            self.run_relative,
            "--source-id",
            "source-01",
            "--result",
            "completed",
            "--completed-at",
            "2026-08-11T09:01:00+09:00",
        )
        self.assertEqual(code, 0, result)
        code, result = self.invoke(
            "record-inspection",
            "--repo-root",
            str(self.repo),
            "--run-dir",
            self.run_relative,
            "--source-id",
            "source-01",
            "--status",
            "inspected",
        )
        self.assertEqual(code, 0, result)

        raw_note = self.subject / "SUBJECT_L01、Topic_generated.md"
        raw_note.write_text("---\nstatus: raw\n---\n# Topic\nBody\n", encoding="utf-8")
        mapping_path = self.repo / "mapping.json"
        self.write_json(
            mapping_path,
            {
                "file_mapping": {
                    "status": "mapped",
                    "evidence": [
                        {
                            "source_id": "source-01",
                            "locators": [{"kind": "line_range", "start": 1, "end": 2}],
                        }
                    ],
                    "source_gap": None,
                },
                "block_mappings": [],
                "checks": [],
            },
        )
        code, result = self.invoke(
            "build-index",
            "--repo-root",
            str(self.repo),
            "--run-dir",
            self.run_relative,
            "--mapping-file",
            str(mapping_path),
        )
        self.assertEqual(code, 0, result)
        index = json.loads((self.run_dir / "source-index.json").read_text(encoding="utf-8"))
        self.assertEqual(index["mappings"][0]["note_entity"]["hash16"], digest(raw_note)[:16])
        self.assertEqual(index["sources"][0]["inspection_status"], "inspected")

        validation_code = validate_run(self.repo, self.run_dir, finalize=True)
        report = json.loads(
            (self.run_dir / "validation-report-schema-v3.json").read_text(encoding="utf-8")
        )
        self.assertEqual(validation_code, 0, report)
        manifest = json.loads((self.run_dir / "run-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["status"], "completed")

    def test_invalid_mapping_does_not_create_index(self) -> None:
        self.init_run()
        os.replace(self.source_path, self.destination)
        self.invoke(
            "record-operation",
            "--repo-root",
            str(self.repo),
            "--run-dir",
            self.run_relative,
            "--source-id",
            "source-01",
            "--result",
            "completed",
        )
        self.invoke(
            "record-inspection",
            "--repo-root",
            str(self.repo),
            "--run-dir",
            self.run_relative,
            "--source-id",
            "source-01",
            "--status",
            "inspected",
        )
        (self.subject / "SUBJECT_L01、Topic_generated.md").write_text(
            "---\nstatus: raw\n---\n# Topic\nBody\n", encoding="utf-8"
        )
        mapping_path = self.repo / "mapping.json"
        self.write_json(
            mapping_path,
            {
                "file_mapping": {"status": "mapped", "evidence": [], "source_gap": None},
                "block_mappings": [],
                "checks": [],
            },
        )
        code, result = self.invoke(
            "build-index",
            "--repo-root",
            str(self.repo),
            "--run-dir",
            self.run_relative,
            "--mapping-file",
            str(mapping_path),
        )
        self.assertNotEqual(code, 0)
        self.assertEqual(result["errors"][0]["code"], "INVALID_SOURCE_INDEX")
        self.assertFalse((self.run_dir / "source-index.json").exists())

    def test_fail_records_structured_terminal_state(self) -> None:
        self.init_run()
        code, result = self.invoke(
            "fail",
            "--repo-root",
            str(self.repo),
            "--run-dir",
            self.run_relative,
            "--status",
            "failed",
            "--code",
            "SOURCE_READ_FAILED",
            "--message",
            "The admitted source could not be read.",
        )
        self.assertEqual(code, 0, result)
        manifest = json.loads((self.run_dir / "run-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["status"], "failed")
        self.assertEqual(manifest["failure"]["code"], "SOURCE_READ_FAILED")
        self.assertIsNone(manifest["completed_at"])


if __name__ == "__main__":
    unittest.main()
