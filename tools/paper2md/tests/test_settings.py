import tomllib
import unittest
from pathlib import Path, PurePosixPath
import sys


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / ".paper2md.setting.example.toml"
sys.path.insert(0, str(ROOT / "scripts"))

from paper2md_config import load_settings  # noqa: E402


class SettingsExampleTests(unittest.TestCase):
    def test_distributed_example_is_native_and_contains_no_keys(self) -> None:
        settings = tomllib.loads(EXAMPLE.read_text(encoding="utf-8"))

        self.assertEqual(settings["runtime"]["mode"], "native")
        self.assertEqual(settings["zotero"]["transport"], "local-http")
        self.assertFalse(settings["zotero"]["write_enabled"])
        self.assertEqual(settings["zotero"]["metadata_mode"], "hybrid")
        self.assertEqual(settings["zotero"]["reference_collection"], "References")
        self.assertEqual(settings["paths"]["translation_filename"], "translation.md")
        self.assertEqual(settings["zotero"]["write_key"], "")
        self.assertNotIn("mineru", settings)
        self.assertEqual(set(settings["parser"]), {"engine", "pdf2md_root"})

    def test_papers_output_is_a_portable_vault_path(self) -> None:
        settings = tomllib.loads(EXAMPLE.read_text(encoding="utf-8"))
        output = settings["paths"]["papers_vault_path"]
        path = PurePosixPath(output)

        self.assertFalse(path.is_absolute())
        self.assertNotIn("..", path.parts)
        self.assertNotIn("\\", output)

    def test_example_loads_through_runtime_interface(self) -> None:
        settings = load_settings(EXAMPLE)

        self.assertEqual(settings.runtime.mode, "native")
        self.assertEqual(settings.paths.papers_vault_path, "10_Raw/papers")
        self.assertEqual(settings.paths.translation_filename, "translation.md")
        self.assertEqual(settings.zotero.user_id, 0)
        self.assertEqual(settings.zotero.metadata_mode, "hybrid")
        self.assertEqual(settings.zotero.reference_collection, "References")


if __name__ == "__main__":
    unittest.main()
