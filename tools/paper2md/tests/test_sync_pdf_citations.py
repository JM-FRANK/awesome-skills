import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from sync_pdf_citations import candidates, reference_metadata  # noqa: E402


class SyncPdfCitationsTests(unittest.TestCase):
    def test_doi_year_is_not_publication_year_or_arxiv_identifier(self):
        reference = 'C. Balanis, "Advanced Engineering Electromagnetics," Wiley, 2012. DOI: 10.1109/MAP.1989.6102037'
        metadata, _ = reference_metadata(reference)
        self.assertEqual(metadata['year'], '2012')
        self.assertNotIn('archiveID', metadata)
        from normalize_numeric_citations import reference_key_details
        self.assertTrue(reference_key_details(reference)[0].endswith('2012'))
        for marker in ['arXiv:2604.11792v2', 'https://arxiv.org/abs/2604.11792v2']:
            metadata, level = reference_metadata('A. Chen, "A paper title," 2026. ' + marker)
            self.assertEqual(metadata['archiveID'], 'arXiv:2604.11792v2')
            self.assertEqual(level, 'A')

    def test_full_names_unquoted_title_followed_by_year_and_url(self) -> None:
        from normalize_numeric_citations import reference_key_details
        reference = (
            "Daniel Ho, Kanishka Rao, Zhuo Xu, Eric Jang, Mohi Khansari, and Yunfei Bai. "
            "RetinaGAN: An object-aware approach to sim-to-real transfer, 2020. "
            "URL https://arxiv.org/abs/2011.03148."
        )
        metadata, level = reference_metadata(reference)
        self.assertEqual(metadata["title"], "RetinaGAN: An object-aware approach to sim-to-real transfer")
        self.assertEqual(metadata["creators"][0]["family"], "Ho")
        self.assertEqual(metadata["year"], "2020")
        self.assertEqual(metadata["archiveID"], "arXiv:2011.03148")
        self.assertEqual(level, "A")
        key, _ = reference_key_details(reference)
        self.assertTrue(key.endswith("2020"))

    def test_author_year_with_month_and_in_press_are_not_guessed_years(self) -> None:
        from normalize_numeric_citations import reference_key_details
        reference = "Tank, D.W., & Hopfield, J.J. (1987, June). Neural computation by concentrating information in time. Proceedings of the IEEE International Conference on Neural Networks. San Diego, CA."
        metadata, level = reference_metadata(reference)
        self.assertEqual(metadata['title'], 'Neural computation by concentrating information in time')
        self.assertEqual(metadata['creators'][0]['family'], 'Tank')
        self.assertEqual(metadata['year'], '1987')
        self.assertEqual(level, 'B')
        reference = "Van Gelder, T.J. (in press). Compositionality: Variations on a classical theme. Cognitive Science."
        metadata, level = reference_metadata(reference)
        self.assertEqual(metadata['title'], 'Compositionality: Variations on a classical theme')
        self.assertEqual(level, 'D')
        key, reasons = reference_key_details(reference)
        self.assertTrue(key.endswith('nd'))
        self.assertIn('missing-year', reasons)
    def test_full_name_unquoted_cvpr_references_preserve_title_and_first_author(self) -> None:
        from normalize_numeric_citations import reference_key_details
        examples = [
            ("Peter Anderson, Angel Chang, Devendra Singh Chaplot, et al. On evaluation of embodied navigation agents. arXiv preprint arXiv:1807.06757, 2018.",
             "On evaluation of embodied navigation agents", "A"),
            ("Peter Anderson, Angel Chang, and Devendra Singh Chaplot. On evaluation of embodied navigation agents. arXiv preprint arXiv:1807.06757, 2018.",
             "On evaluation of embodied navigation agents", "A"),
            ("Peter Anderson, Qi Wu, and Damien Teney. Vision-and-language navigation: Interpreting visually-grounded navigation instructions in real environments. In Proceedings of CVPR, 2018.",
             "Vision-and-language navigation: Interpreting visually-grounded navigation instructions in real environments", "B"),
        ]
        for reference, title, expected_level in examples:
            metadata, level = reference_metadata(reference)
            self.assertEqual(metadata.get("title"), title)
            self.assertEqual(metadata["creators"][0]["family"], "Anderson")
            self.assertEqual(level, expected_level)
            key, reasons = reference_key_details(reference)
            self.assertTrue(key.endswith("2018"))
            self.assertIn("unquoted-title", reasons)

    def test_proceedings_isbn_is_not_a_single_article_identifier(self) -> None:
        metadata, level = reference_metadata('A. Doe, "A conference paper," in Proceedings, 2026, ISBN 9781510829008.')
        self.assertNotIn("ISBN", metadata)
        self.assertEqual(metadata["itemType"], "journalArticle")
        self.assertEqual(level, "B")

    def test_sentence_boundary_names_with_initials_or_unlisted_venue(self) -> None:
        from normalize_numeric_citations import reference_key_details
        examples = [
            ("Jianxun Lou, Hanhe Lin, and Hantao Liu. TranSalNet: Towards perceptually relevant visual saliency prediction. Neurocomputing, 494:455–467, 2022.", "Lou", "TranSalNet: Towards perceptually relevant visual saliency prediction", "2022"),
            ("Santhosh K. Ramakrishnan, Dinesh Jayaraman, and Kristen Grauman. An exploration of embodied visual exploration. International Journal of Computer Vision, 129(5):1616–1649, 2021.", "Ramakrishnan", "An exploration of embodied visual exploration", "2021"),
            ("K Krippendorff. Content analysis: An introduction to its methodology. The Sage commtext series, 1980. (5) Show all parts in this series.", "Krippendorff", "Content analysis: An introduction to its methodology", "1980"),
            ("N. Reimers. Sentence-BERT: Sentence embeddings using Siamese BERT-networks. arXiv preprint arXiv:1908.10084, 2019.", "Reimers", "Sentence-BERT: Sentence embeddings using Siamese BERT-networks", "2019"),
        ]
        for reference, author, title, year in examples:
            metadata, _ = reference_metadata(reference)
            self.assertEqual(metadata.get("title"), title)
            self.assertEqual(metadata["creators"][0]["family"], author)
            self.assertEqual(metadata["year"], year)
            self.assertTrue(reference_key_details(reference)[0].endswith(year))

    def test_book_with_publisher_retains_explicit_isbn(self) -> None:
        metadata, level = reference_metadata('A. Doe, "A book title," MIT Press, 2026, ISBN 9781510829008.')
        self.assertEqual(metadata["ISBN"], "9781510829008")
        self.assertEqual(metadata["itemType"], "book")
        self.assertEqual(level, "A")

    def test_identifier_reference_is_level_a(self) -> None:
        metadata, level = reference_metadata(
            'A. Doe, "Exact paper title," Journal, 2026, doi:10.1234/example.'
        )

        self.assertEqual(level, "A")
        self.assertEqual(metadata["DOI"], "10.1234/example")

    def test_complete_reference_without_identifier_is_level_b(self) -> None:
        metadata, level = reference_metadata('A. Doe, "Exact paper title," Journal, 2026.')

        self.assertEqual(level, "B")
        self.assertEqual(metadata["title"], "Exact paper title")
        self.assertEqual(metadata["creators"][0]["family"], "Doe")

    def test_first_author_stops_before_and(self) -> None:
        metadata, _ = reference_metadata(
            'D. P. Kingma and M. Welling, "Auto-encoding variational Bayes," 2013, arXiv:1312.6114.'
        )

        self.assertEqual(metadata["creators"][0]["family"], "Kingma")

    def test_incomplete_reference_is_level_d(self) -> None:
        _, level = reference_metadata("Unknown web resource")

        self.assertEqual(level, "D")

    def test_elsevier_unquoted_reference_is_level_b(self) -> None:
        metadata, level = reference_metadata(
            "H. Takagi, Interactive evolutionary computation: Fusion of capabilities, Proc. IEEE 89 (2001) 1–9."
        )

        self.assertEqual(level, "B")
        self.assertEqual(metadata["title"], "Interactive evolutionary computation: Fusion of capabilities")
        self.assertEqual(metadata["creators"][0]["family"], "Takagi")

    def test_author_year_reference_is_level_b(self) -> None:
        metadata, level = reference_metadata(
            "Belton, N., Smith, J. (2020). Interactive evolutionary computation methods. "
            "Journal of Computing, 12, 34–45."
        )

        self.assertEqual(level, "B")
        self.assertEqual(metadata["title"], "Interactive evolutionary computation methods")
        self.assertEqual(metadata["creators"][0]["family"], "Belton")

    def test_author_year_without_parentheses_is_level_b(self) -> None:
        metadata, level = reference_metadata(
            "Belton, N., Smith, J. 2020. Interactive evolutionary computation methods. "
            "Journal of Computing, 12, 34–45."
        )

        self.assertEqual(level, "B")
        self.assertEqual(metadata["title"], "Interactive evolutionary computation methods")

    def test_pdf_paper_maps_numbered_reference_to_provisional_key(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            paper = Path(temporary) / "paper.md"
            paper.write_text(
                "Text [@doeExactPaperTitle2026].\n\n## References\n\n"
                '1. A. Doe, "Exact Paper Title," Journal, 2026.\n',
                encoding="utf-8",
            )

            used, records = candidates(paper)

            self.assertEqual(used, {"doeExactPaperTitle2026"})
            self.assertEqual(len(records), 1)
            self.assertTrue(records[0].provisional_used)

    def test_entry_without_identifiable_title_does_not_stop_the_batch(self) -> None:
        from normalize_numeric_citations import citation_mapping, mapping_diagnostics

        with tempfile.TemporaryDirectory() as temporary:
            paper = Path(temporary) / "paper.md"
            paper.write_text(
                "Text [@doeExactPaperTitle2026; @ref2].\n\n## References\n\n"
                '1. A. Doe, "Exact Paper Title," Journal, 2026.\n'
                "2. Semantic Kernel. https://github.com/microsoft/semantic-kernel\n",
                encoding="utf-8",
            )
            lines = paper.read_text(encoding="utf-8").splitlines()

            _, mapping = citation_mapping(lines)
            _, _, _, uncertain = mapping_diagnostics(lines)
            used, records = candidates(paper)

            self.assertEqual(mapping, {"1": "doeExactPaperTitle2026", "2": "ref2"})
            self.assertEqual(uncertain, {"2": ["unidentified-title"]})
            self.assertEqual(used, {"doeExactPaperTitle2026", "ref2"})
            self.assertEqual([(r.provisional_key, r.parse_level, r.provisional_used) for r in records],
                             [("doeExactPaperTitle2026", "B", True), ("ref2", "D", True)])

    def test_uniquely_similar_legacy_key_is_associated_with_reference(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            paper = Path(temporary) / "paper.md"
            paper.write_text(
                "Text [@stornDifferentialEvolutionSimple1997].\n\n## References\n\n"
                "1. R. Storn, Differential evolution-a simple method, Journal 1 (1997) 1–9.\n",
                encoding="utf-8",
            )

            _, records = candidates(paper)

            self.assertEqual(records[0].provisional_key, "stornDifferentialEvolutionSimple1997")
            self.assertTrue(records[0].provisional_used)


if __name__ == "__main__":
    unittest.main()
