import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from link_figures import link_figures  # noqa: E402


class LinkFiguresTests(unittest.TestCase):
    def test_links_singular_and_grouped_references_to_exact_attachments(self) -> None:
        lines = [
            "![Figure 1](attachments/fig_01.png)",
            "**Figure 1.** First figure.",
            "![Figure 2](attachments/fig_02.jpg)",
            "**Figure 2.** Second figure.",
            "![Figure 3](attachments/fig_03.svg)",
            "**Figure 3.** Third figure.",
            "See Fig. 1 and Figures 1, 2, and 3.",
        ]

        output, linked, unresolved, ambiguous = link_figures(lines)

        self.assertEqual(
            output[-1],
            "See [[attachments/fig_01.png|Fig. 1]] and "
            "[[attachments/fig_01.png|Figures 1]], "
            "[[attachments/fig_02.jpg|2]], and [[attachments/fig_03.svg|3]].",
        )
        self.assertEqual(linked, 4)
        self.assertEqual(unresolved, set())
        self.assertEqual(ambiguous, set())
        self.assertEqual(output[1], lines[1])

    def test_parent_figure_uses_first_image_in_subfigure_block(self) -> None:
        lines = [
            "![Figure 3a](attachments/fig_03a.png)",
            "",
            "![Figure 3b](attachments/fig_03b.png)",
            "",
            "Figure 3: Results for both conditions.",
            "The comparison appears in Figure 3.",
        ]

        output, linked, unresolved, ambiguous = link_figures(lines)

        self.assertEqual(
            output[-1],
            "The comparison appears in [[attachments/fig_03a.png|Figure 3]].",
        )
        self.assertEqual(linked, 1)
        self.assertEqual(unresolved, set())
        self.assertEqual(ambiguous, set())

    def test_does_not_link_tables_captions_references_code_or_existing_links(self) -> None:
        lines = [
            "![Figure 1](attachments/fig_01.png)",
            "Figure 1: Caption.",
            "Table 1 and [[attachments/fig_01.png|Figure 1]] remain.",
            "```text",
            "Figure 1",
            "```",
            "## References",
            "1. Figure 1 in a cited work.",
        ]

        output, linked, _, _ = link_figures(lines)

        self.assertEqual(output, lines)
        self.assertEqual(linked, 0)

    def test_ambiguous_figure_number_is_reported_without_linking(self) -> None:
        lines = [
            "![Figure 1](attachments/first.png)",
            "![Figure 1](attachments/second.png)",
            "See Figure 1.",
        ]

        output, linked, unresolved, ambiguous = link_figures(lines)

        self.assertEqual(output[-1], "See Figure 1.")
        self.assertEqual(linked, 0)
        self.assertEqual(unresolved, {"1"})
        self.assertEqual(ambiguous, {"1"})


if __name__ == "__main__":
    unittest.main()
