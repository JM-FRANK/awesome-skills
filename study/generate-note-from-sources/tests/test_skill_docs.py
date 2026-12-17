from __future__ import annotations

import re
import stat
import subprocess
import sys
import unittest
from pathlib import Path


sys.dont_write_bytecode = True
SKILL_DIR = Path(__file__).resolve().parents[1]


class SkillDocumentationTests(unittest.TestCase):
    def test_skill_line_count_and_progressive_disclosure(self) -> None:
        text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
        self.assertLessEqual(len(text.splitlines()), 160)
        self.assertNotIn('"schema_version": 1', text)
        self.assertNotIn('"block_mappings"', text)

    def test_skill_has_no_domain_processing_defaults(self) -> None:
        text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8").lower()
        forbidden = (
            "write a distilled note",
            "not a chronological transcript",
            "organize evidence into coherent knowledge blocks",
            "read the nearest refined note completely",
            "default meeting",
            "default teaching",
            "default movie",
        )
        for phrase in forbidden:
            with self.subTest(phrase=phrase):
                self.assertNotIn(phrase, text)

    def test_relative_markdown_links_resolve(self) -> None:
        for path in [SKILL_DIR / "SKILL.md", SKILL_DIR / "TOOLING.md", *(SKILL_DIR / "references").glob("*.md")]:
            text = path.read_text(encoding="utf-8")
            for target in re.findall(r"\[[^]]+\]\(([^)]+\.md)\)", text):
                with self.subTest(path=path.name, target=target):
                    self.assertTrue((path.parent / target).resolve().is_file())

    def test_references_declare_when_to_read(self) -> None:
        for path in (SKILL_DIR / "references").glob("*.md"):
            opening = "\n".join(path.read_text(encoding="utf-8").splitlines()[:5]).lower()
            with self.subTest(path=path.name):
                self.assertIn("read this file", opening)

    def test_v2_validator_is_preserved(self) -> None:
        self.assertTrue((SKILL_DIR / "scripts" / "validate_run_schema_v2.py").is_file())

    def test_source_view_tool_has_direct_executable_entry(self) -> None:
        script = SKILL_DIR / "scripts" / "source_view_tool.py"
        self.assertTrue(script.stat().st_mode & stat.S_IXUSR)
        completed = subprocess.run(
            [str(script), "doctor"],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)

    def test_source_view_elevation_is_narrowly_documented(self) -> None:
        skill = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
        reference = (SKILL_DIR / "references" / "source-views.md").read_text(encoding="utf-8")
        self.assertIn("prepare-run --repo-root <absolute-repo-root>", skill)
        self.assertIn('"prepare-run", "--repo-root"', reference)
        self.assertIn("Never request approval for generic `python3`", reference)


if __name__ == "__main__":
    unittest.main()
