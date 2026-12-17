import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from normalize_references import normalize  # noqa: E402


class NormalizeReferencesTests(unittest.TestCase):
    def test_trailing_author_bio_is_not_numbered(self) -> None:
        lines = [
            "# Paper",
            "",
            "## REFERENCES",
            "",
            "[1] A. Author, “First title,” 2020.",
            "",
            "[2] B. Author, “Second title,” 2021.",
            "",
            "![Portrait](attachments/author.jpg)",
            "Author Name received the Ph.D. degree in 2019.",
        ]

        result = normalize(lines)

        self.assertIn("1. A. Author, “First title,” 2020.", result)
        self.assertIn("2. B. Author, “Second title,” 2021.", result)
        self.assertIn("Author Name received the Ph.D. degree in 2019.", result)
        self.assertNotIn("3. ![Portrait](attachments/author.jpg)", result)

    def test_arxiv_label_and_following_entry_are_merged(self) -> None:
        lines = [
            "## References",
            "",
            "- [1]",
            "Reference one.",
            "",
            "- [2]",
            "Reference two.",
        ]

        self.assertEqual(
            normalize(lines),
            ["## References", "", "1. Reference one.", "2. Reference two."],
        )

    def test_normalization_is_idempotent(self) -> None:
        lines = ["## References", "", "1. Reference one.", "2. Reference two."]

        self.assertEqual(normalize(normalize(lines)), normalize(lines))


if __name__ == "__main__":
    unittest.main()
