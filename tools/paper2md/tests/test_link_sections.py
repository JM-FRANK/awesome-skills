import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from link_sections import heading_map, link_text  # noqa: E402


class LinkSectionsTests(unittest.TestCase):
    def test_numeric_roman_range_and_appendix_links(self) -> None:
        lines = [
            "## I. INTRODUCTION",
            "## II. METHOD",
            "## IV. RESULTS",
            "### 3.3 Register and Style",
            "## APPENDIX A QUESTIONNAIRE",
        ]
        headings = heading_map(lines)

        linked = link_text(
            "See Section I, Sections II–IV, §3.3, and Appendix A.",
            headings,
        )

        self.assertEqual(
            linked,
            "See Section [[#I. INTRODUCTION|I]], Sections [[#II. METHOD|II]]–"
            "[[#IV. RESULTS|IV]], [[#3.3 Register and Style|§3.3]], and "
            "Appendix [[#APPENDIX A QUESTIONNAIRE|A]].",
        )

    def test_ambiguous_letter_subsection_is_not_linked(self) -> None:
        headings = heading_map(["### A. First", "### A. Second"])

        self.assertEqual(link_text("See Section A.", headings), "See Section A.")


if __name__ == "__main__":
    unittest.main()
