import sys
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from inject_citations import BIBITEM, bbt_key, bracket_bare_citations, key_map  # noqa: E402
from normalize_numeric_citations import citation_mapping, reference_key, replace_citations  # noqa: E402


class CitationKeyTests(unittest.TestCase):
    def test_page_range_does_not_become_a_year(self) -> None:
        reference = (
            "John E. Greivenkamp. Field Guide to Geometrical Optics. "
            "SPIE, 2004, pp. 19–20."
        )
        self.assertTrue(reference_key(reference).endswith("2004"))

    def test_pdf_reference_generates_better_bibtex_style_key(self) -> None:
        reference = (
            "H. Takagi, “Interactive evolutionary computation for analyzing human awareness "
            "mechanisms,” Appl. Comput. Intell. Soft Comput., vol. 2012, pp. 1–8, Jun. 2012."
        )

        self.assertEqual(
            reference_key(reference),
            "takagiInteractiveEvolutionaryComputation2012",
        )

    def test_numeric_citation_cluster_becomes_one_pandoc_citation(self) -> None:
        mapping = {
            "1": "takagiInteractiveEvolutionaryComputation2012",
            "2": "schrumInteractiveEvolutionExploration2020",
        }

        self.assertEqual(
            replace_citations("Methods [1], [2].", mapping),
            "Methods [@takagiInteractiveEvolutionaryComputation2012; "
            "@schrumInteractiveEvolutionExploration2020].",
        )

    def test_final_numbered_references_can_be_read_again(self) -> None:
        lines = [
            "# Paper",
            "",
            "## References",
            "",
            "1. H. Takagi, “Interactive evolutionary computation for analyzing human awareness mechanisms,” 2012.",
        ]

        _, mapping = citation_mapping(lines)

        self.assertEqual(mapping["1"], "takagiInteractiveEvolutionaryComputation2012")

    def test_numeric_lists_inside_brackets_and_mixed_clusters(self) -> None:
        mapping = {"1": "first2020", "2": "second2021", "3": "third2022"}
        self.assertEqual(replace_citations("Methods [1, 2], [3].", mapping),
                         "Methods [@first2020; @second2021; @third2022].")
        self.assertEqual(replace_citations("Methods [1,2].", mapping),
                         "Methods [@first2020; @second2021].")
        self.assertEqual(replace_citations("See [1] and [2, 3].", mapping),
                         "See [@first2020] and [@second2021; @third2022].")
        with self.assertRaisesRegex(ValueError, "no References entry: 4"):
            replace_citations("Missing [1, 4].", mapping)

    def test_unquoted_book_title_generates_key(self) -> None:
        reference = (
            "H. Fastl and E. Zwicker, Psychoacoustics: Facts and Models, vol. 22. "
            "New York, NY, USA: Springer-Verlag, 2013."
        )

        self.assertEqual(reference_key(reference), "fastlPsychoacousticsFactsModels2013")

    def test_author_year_reference_generates_key(self) -> None:
        reference = (
            "Belton, N., Smith, J. (2020). Interactive evolutionary computation methods. "
            "Journal of Computing, vol. 12, 34–45."
        )

        self.assertEqual(reference_key(reference), "beltonInteractiveEvolutionaryComputation2020")

    def test_arxiv_identifier_is_not_used_as_year(self) -> None:
        reference = (
            "D. P. Kingma and M. Welling, “Auto-encoding variational Bayes,” "
            "2013, arXiv:1312.6114."
        )

        self.assertEqual(reference_key(reference), "kingmaAutoEncodingVariational2013")

    def test_pdf_line_break_artifact_does_not_split_short_title(self) -> None:
        reference = (
            "K. Mls, R. Cimler, J. Vašcák, and M. Puheim, “Interactive evolution-ˇ ary "
            "optimization of fuzzy cognitive maps,” Neurocomputing, vol. 232, pp. 58–68, "
            "Apr. 2017."
        )

        self.assertEqual(reference_key(reference), "mlsInteractiveEvolutionaryOptimization2017")

    def test_bare_textual_citation_is_bracketed(self) -> None:
        self.assertEqual(
            bracket_bare_citations("According to @epleySeeingHumanThree2007, this follows."),
            "According to [@epleySeeingHumanThree2007], this follows.",
        )

    def test_better_bibtex_key_may_contain_dollar_sign(self) -> None:
        self.assertEqual(
            bracket_bare_citations("See @rolfFight$15Right2015."),
            "See [@rolfFight$15Right2015].",
        )

    def test_better_bibtex_formula_matches_known_example(self) -> None:
        bbl = r"""
\bibitem{park2023generative}
Joon~Sung Park, Joseph O'Brien, Carrie~Jun Cai, et~al.
\newblock Generative agents: Interactive simulacra of human behavior.
\newblock 2023.
\end{thebibliography}
"""
        _, block = BIBITEM.search(bbl).groups()

        self.assertEqual(bbt_key(block), "parkGenerativeAgentsInteractive2023")

    def test_shorttitle_skips_default_stop_words(self) -> None:
        bbl = r"""
\bibitem{atleson}
Michael Atleson. 2023.
\newblock Chatbots, deepfakes, and voice clones.
\end{thebibliography}
"""
        _, block = BIBITEM.search(bbl).groups()

        self.assertEqual(bbt_key(block), "atlesonChatbotsDeepfakesVoice2023")

    def test_source_id_mapping_handles_ieee_ditto_author_without_guessing(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            bbl = Path(temp) / "main.bbl"
            bbl.write_text(r'''\bibitem{lockbox}
M.~Baum and J.~Kulick, ``Opening a lockbox,'' 2017.
\bibitem{baumlockbox}
------, ``Opening a lockbox,'' 2017.
\end{thebibliography}''')
            self.assertEqual(key_map(bbl, source_ids=True),
                             {"lockbox": "lockbox", "baumlockbox": "baumlockbox"})

    def test_source_id_mapping_rejects_ambiguous_or_unparseable_ids(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            bbl = Path(temp) / "main.bbl"
            for content in (r'\bibitem{same} A.\bibitem{same} B.\end{thebibliography}',
                            r'\bibitem{bad*id} A.\end{thebibliography}',
                            r'\bibitem{pointnet++} A.\end{thebibliography}'):
                bbl.write_text(content)
                with self.assertRaises(ValueError):
                    key_map(bbl, source_ids=True)

    def test_injection_changes_only_citation_span_near_display_math(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            paper = directory / "paper.md"
            oracle = directory / "oracle.md"
            bbl = directory / "paper.bbl"
            paper.write_text(
                "# Sample\n\n## Abstract\n\n"
                "$$\nx^2\n$$\n\n"
                "where the real transition dynamics are observed, Chua et al. (1) further model "
                "the uncertainty with a probabilistic transition model.\n\n"
                "$$\ny^2\n$$\n",
                encoding="utf-8",
            )
            oracle.write_text(
                "$$\\begin{equation}\nx^2\n\\end{equation}$$ where the real transition dynamics "
                "are observed, Chua et al. [@park2023generative] further model the uncertainty with "
                "a probabilistic transition model. $$\\begin{equation}\ny^2\n\\end{equation}$$\n",
                encoding="utf-8",
            )
            bbl.write_text(
                "\\begin{thebibliography}{1}\n"
                "\\bibitem{park2023generative}\n"
                "Joon~Sung Park, Joseph O'Brien, Carrie~Jun Cai, et~al.\n"
                "\\newblock Generative agents: Interactive simulacra of human behavior.\n"
                "\\newblock 2023.\n"
                "\\end{thebibliography}\n",
                encoding="utf-8",
            )

            result = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "scripts" / "inject_citations.py"),
                    str(paper),
                    str(oracle),
                    str(bbl),
                ],
                capture_output=True,
                text=True,
                check=False,
            )

            output = paper.read_text(encoding="utf-8")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("Chua et al. [@parkGenerativeAgentsInteractive2023] further model", output)
            self.assertNotIn("\\begin{equation}", output)
            self.assertEqual(output.count("$$"), 4)

    def test_injection_is_idempotent_with_multiple_citations(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            paper = directory / "paper.md"
            oracle = directory / "oracle.md"
            bbl = directory / "paper.bbl"
            expected = (
                "# Sample\n\n## Abstract\n\n"
                "Systems use [@parkGenerativeAgentsInteractive2023], while models cite "
                "[@smithExampleStudyModels2020] in text.\n"
            )
            paper.write_text(expected, encoding="utf-8")
            oracle.write_text(
                "Systems use [@park], while models cite [@smith] in text.\n",
                encoding="utf-8",
            )
            bbl.write_text(
                "\\begin{thebibliography}{2}\n"
                "\\bibitem{park}\nJoon Sung Park. 2023.\n"
                "\\newblock Generative agents: Interactive simulacra.\n"
                "\\bibitem{smith}\nJane Smith. 2020.\n"
                "\\newblock Example study of models.\n"
                "\\end{thebibliography}\n",
                encoding="utf-8",
            )

            command = [
                sys.executable,
                str(ROOT / "scripts" / "inject_citations.py"),
                str(paper),
                str(oracle),
                str(bbl),
            ]
            first = subprocess.run(command, capture_output=True, text=True, check=False)
            second = subprocess.run(command, capture_output=True, text=True, check=False)

            self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
            self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
            self.assertEqual(paper.read_text(encoding="utf-8"), expected)

if __name__ == "__main__":
    unittest.main()
