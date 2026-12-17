import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from replace_complex_tables import replace_tables  # noqa: E402


class ReplaceComplexTablesTests(unittest.TestCase):
    def test_selected_unrepresentable_table_is_replaced_after_judgment(self) -> None:
        lines = [
            "*Table III. Irregular relationships*",
            "",
            "| Group | Result |",
            "| --- | --- |",
            "| A | 1 |",
            "",
            "Following text.",
        ]

        result = replace_tables(lines, {"Table III": "attachments/table-3.jpg"})

        self.assertEqual(
            result,
            [
                "![Table III](attachments/table-3.jpg)",
                "",
                "*Table III. Irregular relationships*",
                "",
                "Following text.",
            ],
        )

    def test_unselected_markdown_table_is_preserved(self) -> None:
        lines = ["*Table I. Simple*", "", "| A | B |", "| --- | --- |", "| 1 | 2 |"]

        self.assertEqual(replace_tables(lines, {}), lines)


if __name__ == "__main__":
    unittest.main()
