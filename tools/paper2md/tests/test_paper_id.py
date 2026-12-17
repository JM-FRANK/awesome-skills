import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from paper_id import paper_id, short_title  # noqa: E402


class PaperIdTests(unittest.TestCase):
    def test_shorttitle_uses_five_significant_words(self) -> None:
        self.assertEqual(
            short_title("The Understanding of World Models for Future Prediction"),
            "UnderstandingWorldModelsFuturePrediction",
        )

    def test_shorttitle_uses_all_words_when_fewer_than_five_exist(self) -> None:
        self.assertEqual(short_title("World Models"), "WorldModels")

    def test_punctuation_inside_one_whitespace_word_does_not_consume_two_words(self) -> None:
        self.assertEqual(
            short_title("Hindsight is 20/20: Building Agent Memory that Reflects"),
            "Hindsight2020BuildingAgentMemory",
        )

    def test_formula_orders_title_author_and_year_without_suffix(self) -> None:
        metadata = {
            "title": "Agentic Memory Learning: Unified Long-Term Memory",
            "creators": [{"role": "author", "family": "Wang", "given": "Ada"}],
            "date": {"year": 2026},
        }
        self.assertEqual(
            paper_id(metadata),
            "AgenticMemoryLearningUnifiedLongTermwang2026",
        )

    def test_japanese_title_and_family(self) -> None:
        metadata = {"title": "外邦図・資料", "creators": [{"lastName": "渡辺"}], "date": "1998"}
        self.assertEqual(paper_id(metadata), "外邦図資料渡辺1998")

    def test_missing_required_metadata_fails(self) -> None:
        with self.assertRaisesRegex(ValueError, "publication year"):
            paper_id({"title": "A Paper", "authors": ["Alice Smith"]})


if __name__ == "__main__":
    unittest.main()
