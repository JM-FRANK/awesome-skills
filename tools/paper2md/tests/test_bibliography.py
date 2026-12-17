import json
import shutil
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import bibliography
import sync_zotero_citations

IEEE = r"""\begin{thebibliography}{10}
\bibitem{pelka2018roco}
O.~Pelka, S.~Koitka, J.~R{\"u}ckert, F.~Nensa, and C.~M. Friedrich, ``Radiology objects in context (roco): A multimodal image dataset,'' in \emph{Intravascular Imaging}, 2018, pp. 180--189.

\bibitem{doe2020linked}
A.~Doe, ``A linked paper,'' \emph{J. Test}, 2020. \url{https://doi.org/10.1000/xyz.123}
\end{thebibliography}
"""

PLAINNAT = r"""\begin{thebibliography}{2}
\bibitem[Vaswani et~al.(2017)Vaswani, Shazeer, and Polosukhin]{vaswani2017attention}
Ashish Vaswani, Noam Shazeer, and Illia Polosukhin.
\newblock Attention is all you need.
\newblock In \emph{Advances in Neural Information Processing Systems}, 2017.

\bibitem[Kingma \& Ba(2014)Kingma and Ba]{kingma2014adam}
Kingma, D.~P. and Ba, J.
\newblock Adam: A method for stochastic optimization.
\newblock \emph{arXiv preprint arXiv:1412.6980}, 2014.
\end{thebibliography}
"""

ACM = r"""\begin{thebibliography}{1}
\bibitem[Lee(2021)]{lee2021tagged}
\bibfield{author}{\bibinfo{person}{Sam Lee}.} \bibinfo{year}{2021}\natexlab{}.
\newblock \showarticletitle{\bibinfo{title}{Tagged {F}ields in a Reference}}.
\newblock \bibinfo{journal}{\emph{Proc. Test}} (\bibinfo{year}{2021}).
\newblock \showeprint[arxiv]{2101.00001}
\end{thebibliography}
"""

BIBLATEX = r"""% $ biblatex auxiliary file $
% $ biblatex bbl format version 3.3 $
\refsection{0}
  \datalist[entry]{nty/global//global/global}
    \entry{mueller2019exact}{article}{}{}
      \name{author}{2}{}{%
        {{hash=aa}{%
           family={M{\"u}ller},
           familyi={M\bibinitperiod},
           given={Anna},
           giveni={A\bibinitperiod}}}%
        {{hash=bb}{%
           family={Ben Abacha},
           familyi={B\bibinitperiod},
           given={Asma},
           giveni={A\bibinitperiod}}}%
      }
      \strng{namehash}{cc}
      \field{journaltitle}{Journal of Exact Parsing}
      \field{title}{Fields Read Without {G}uessing}
      \field{year}{2019}
      \verb{doi}
      \verb 10.1000/exact.1
      \endverb
    \endentry
    \entry{roe2022preprint}{online}{}{}
      \name{author}{1}{}{%
        {{hash=dd}{%
           family={Roe},
           familyi={R\bibinitperiod},
           given={Bo},
           giveni={B\bibinitperiod}}}%
      }
      \field{eprinttype}{arxiv}
      \field{title}{A Preprint}
      \field{year}{2022}
      \verb{eprint}
      \verb 2201.01234
      \endverb
    \endentry
  \enddatalist
\endrefsection
"""


class BibliographyTests(unittest.TestCase):
    def load(self, text, name="main.bbl"):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / name
            path.write_text(text)
            return {item["id"]: item for item in bibliography.load(path, "pandoc")}

    def test_formatted_entries_become_registry_requests_not_trusted_records(self):
        items = self.load(IEEE)
        roco = items["pelka2018roco"]["_entry"]
        self.assertEqual(roco["resolution"], "pdf")
        self.assertEqual(roco["metadata"]["title"], "Radiology objects in context (roco): A multimodal image dataset")
        self.assertEqual((roco["metadata"]["creators"][0]["family"], roco["metadata"]["year"], roco["parse_level"]),
                         ("Pelka", "2018", "B"))
        self.assertIn("Ruckert", items["pelka2018roco"]["_reference"])
        linked = items["doe2020linked"]["_entry"]
        self.assertEqual((linked["metadata"]["DOI"], linked["parse_level"]), ("10.1000/xyz.123", "A"))

    def test_unquoted_styles_take_the_title_from_the_second_block(self):
        items = self.load(PLAINNAT)
        attention = items["vaswani2017attention"]["_entry"]["metadata"]
        self.assertEqual((attention["title"], attention["creators"][0]["family"], attention["year"]),
                         ("Attention is all you need", "Vaswani", "2017"))
        adam = items["kingma2014adam"]["_entry"]
        self.assertEqual(adam["metadata"]["title"], "Adam: A method for stochastic optimization")
        self.assertEqual(adam["metadata"]["creators"][0]["family"], "Kingma")
        self.assertEqual((adam["metadata"]["archiveID"], adam["parse_level"]), ("arXiv:1412.6980", "A"))

    def test_field_markers_are_read_before_tex_is_stripped(self):
        entry = self.load(ACM)["lee2021tagged"]["_entry"]
        self.assertEqual(entry["metadata"]["title"], "Tagged Fields in a Reference")
        self.assertEqual((entry["metadata"]["year"], entry["metadata"]["archiveID"], entry["parse_level"]),
                         ("2021", "arXiv:2101.00001", "A"))

    def test_biblatex_fields_are_read_exactly_as_trusted_records(self):
        items = self.load(BIBLATEX)
        exact = items["mueller2019exact"]
        self.assertNotIn("_entry", exact)
        self.assertEqual(exact["title"], "Fields Read Without Guessing")
        self.assertEqual(exact["author"], [{"family": "Muller", "given": "Anna"}, {"family": "Ben Abacha", "given": "Asma"}])
        self.assertEqual((exact["type"], exact["DOI"], exact["container-title"], exact["issued"]["date-parts"][0][0]),
                         ("article-journal", "10.1000/exact.1", "Journal of Exact Parsing", 2019))
        metadata = sync_zotero_citations.csl_metadata(items["roe2022preprint"])
        self.assertEqual((metadata["itemType"], metadata["archiveID"]), ("preprint", "arXiv:2201.01234"))

    def test_duplicate_source_ids_and_empty_files_are_refused(self):
        with self.assertRaisesRegex(ValueError, "duplicate source IDs"):
            self.load(IEEE.replace("doe2020linked", "pelka2018roco"))
        with self.assertRaisesRegex(ValueError, "no bibliography entries"):
            self.load("\\begin{thebibliography}{0}\\end{thebibliography}")

    @unittest.skipUnless(shutil.which("pandoc"), "pandoc is unavailable")
    def test_bib_is_converted_with_bibtex_keys_as_source_ids(self):
        items = self.load("@article{roe2023second, title={Second Paper}, author={Roe, Bo}, journal={J. Y}, year={2023}, doi={10.1000/xyz}}\n",
                          "refs.bib")
        self.assertEqual(items["roe2023second"]["DOI"], "10.1000/xyz")
        self.assertNotIn("_entry", items["roe2023second"])

    def test_sync_sends_formatted_entries_to_registry_resolution_and_names_the_unresolved(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "bundle").mkdir()
            paper = root / "bundle/paper.md"
            paper.write_text('# T\n\nText [@pelka2018roco; @doe2020linked].\n\n## References\n\n'
                             '1. O. Pelka et al., "Radiology objects in context (roco): A multimodal image dataset," 2018.\n'
                             '2. A. Doe, "A linked paper," J. Test, 2020.\n')
            bbl = root / "main.bbl"
            bbl.write_text(IEEE)
            sent = {}

            def resolve(settings, entries, **options):
                sent["entries"] = entries
                return {"keys": {"doe2020linked": "doeLinkedPaper2020"}, "unresolved": {"pelka2018roco": "C"},
                        "existing": 0, "created": 0, "enriched": 0}

            arguments = ["sync", str(paper), str(bbl), "--settings", str(ROOT / ".paper2md.setting.example.toml")]
            with patch.object(sys, "argv", arguments), patch.object(sync_zotero_citations, "resolve_entries", side_effect=resolve), \
                 patch.object(sync_zotero_citations, "write_review_report"), patch("builtins.print") as printed:
                sync_zotero_citations.main()
            self.assertEqual({entry["id"]: (entry["resolution"], entry["parse_level"]) for entry in sent["entries"]},
                             {"pelka2018roco": ("pdf", "B"), "doe2020linked": ("pdf", "A")})
            output = "\n".join(str(call.args[0]) for call in printed.call_args_list)
            self.assertIn("MISSING pelka2018roco: C: O. Pelka", output)
            self.assertIn("[@pelka2018roco; @doe2020linked]", paper.read_text())


if __name__ == "__main__":
    unittest.main()
