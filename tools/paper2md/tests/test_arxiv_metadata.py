import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from arxiv_metadata import parse_entry  # noqa: E402


class ArxivMetadataTests(unittest.TestCase):
    def test_exact_version_becomes_extra_and_index_metadata(self) -> None:
        xml = b'''<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
          <entry><id>http://arxiv.org/abs/2502.12110v11</id><published>2025-02-17T00:00:00Z</published>
          <title>A-MEM: Agentic Memory for LLM Agents</title><summary>Abstract text.</summary>
          <author><name>Wujiang Xu</name></author><arxiv:primary_category term="cs.CL"/></entry>
        </feed>'''

        metadata = parse_entry(xml, "2502.12110v11")

        self.assertEqual(metadata["archiveID"], "arXiv:2502.12110")
        self.assertEqual(metadata["version"], 11)
        self.assertEqual(metadata["extra"]["raw"], "arXiv:2502.12110 [cs.CL]\nversion: 11")
        self.assertEqual(metadata["creators"][0]["family"], "Xu")

    def test_requested_version_must_match_response_entry(self) -> None:
        xml = b'''<feed xmlns="http://www.w3.org/2005/Atom"><entry>
          <id>http://arxiv.org/abs/2502.12110v10</id><title>A</title>
        </entry></feed>'''
        with self.assertRaisesRegex(ValueError, "returned"):
            parse_entry(xml, "2502.12110v11")


if __name__ == "__main__":
    unittest.main()
