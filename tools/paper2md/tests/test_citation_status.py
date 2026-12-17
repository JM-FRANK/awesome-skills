import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from citation_status import citation_status_error, record_citation_status, status_path


REFERENCES = '\n\n## References\n\n1. Doe. A reference. 2024.\n'


class CitationStatusTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.paper = Path(self.temp.name) / 'bundle' / 'paper.md'
        self.paper.parent.mkdir()
        self.result = {'keys': {'s1': 'realBBT2024'}, 'unresolved': {'s2': 'C'}}
        record_citation_status(self.paper, {'ref001': 's1', 'ref024': 's2'}, self.result)

    def test_partial_sync_cannot_pass_publication_even_if_caller_ignores_exit_two(self):
        text = 'See [@realBBT2024; @ref024].' + REFERENCES
        self.assertIn('unresolved provisional', citation_status_error(self.paper, text, require=True))

    def test_known_non_numbered_provisional_is_also_rejected(self):
        record_citation_status(self.paper, {'doeGuessedKey2024': 's2'}, self.result)
        self.assertIn('unresolved provisional', citation_status_error(
            self.paper, 'See [@doeGuessedKey2024].' + REFERENCES, require=True))

    def test_missing_provenance_blocks_new_publication(self):
        status_path(self.paper).unlink()
        text = 'See [@ref024].' + REFERENCES
        self.assertIn('missing citation-status', citation_status_error(self.paper, text, require=True))
        # Existing retrieved publications are not treated as new manuscripts.
        self.assertIsNone(citation_status_error(self.paper, text))

    def test_real_bbt_key_that_looks_like_source_id_is_valid(self):
        status_path(self.paper).unlink()
        record_citation_status(self.paper, {'source': 's1'}, {'keys': {'s1': 'ref024'}, 'unresolved': {}})
        self.assertIsNone(citation_status_error(self.paper, 'See [@ref024].' + REFERENCES, require=True))

    def test_plain_text_is_not_a_workaround_for_unresolved_status(self):
        text = 'See [@realBBT2024]; (Radford et al., 2019).' + REFERENCES
        self.assertIn('unresolved provisional', citation_status_error(self.paper, text, require=True))

    def test_verbatim_and_reference_markers_are_not_validated_as_body_keys(self):
        status_path(self.paper).unlink()
        record_citation_status(self.paper, {'source': 's1'}, {'keys': {'s1': 'realBBT2024'}, 'unresolved': {}})
        text = 'See [@realBBT2024]. Inline `[@ref024]`.\n~~~text\n[@ref024]\n~~~\n' + REFERENCES.replace('Doe.', '[@ref024] Doe.')
        self.assertIsNone(citation_status_error(self.paper, text, require=True))

    def test_provisional_and_authoritative_collision_stops(self):
        with self.assertRaisesRegex(ValueError, 'collision'):
            record_citation_status(self.paper, {'other': 's3'}, {'keys': {'s3': 'ref024'}, 'unresolved': {}})

    def test_resumed_resolution_and_supplement_preserve_all_authoritative_keys(self):
        record_citation_status(self.paper, {'ref024': 's2'}, {'keys': {'s2': 'newBBT2024'}, 'unresolved': {}})
        self.assertIsNone(citation_status_error(self.paper, 'See [@realBBT2024; @newBBT2024].' + REFERENCES, require=True))
        self.assertIn('lack authoritative', citation_status_error(self.paper, 'See [@madeUp2024].' + REFERENCES, require=True))

    def test_resolved_citation_cannot_silently_disappear_into_plain_text(self):
        record_citation_status(self.paper, {'ref024': 's2'}, {'keys': {'s2': 'radfordLanguage2019'}, 'unresolved': {}})
        self.assertIn('missing from body', citation_status_error(self.paper,
            'See [@realBBT2024]; (Radford et al., 2019).' + REFERENCES, require=True))


if __name__ == '__main__':
    unittest.main()
