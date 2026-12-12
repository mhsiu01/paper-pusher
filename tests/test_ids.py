"""Reference parsing and the date fallback chain."""
import unittest

from fixtures import paperpusher


class ParseReference(unittest.TestCase):
    def test_accepts_the_forms_people_paste(self):
        cases = {
            "2004.07180": "ARXIV:2004.07180",
            "arXiv:2004.07180": "ARXIV:2004.07180",
            "https://arxiv.org/abs/2005.11401v2": "ARXIV:2005.11401",
            "https://arxiv.org/pdf/2005.11401": "ARXIV:2005.11401",
            "cs/0701001": "ARXIV:cs/0701001",
            "10.1038/nature14539": "DOI:10.1038/nature14539",
            "https://doi.org/10.1038/nature14539": "DOI:10.1038/nature14539",
            "DOI:10.1/x": "DOI:10.1/x",
            "CorpusId:215768677": "CorpusId:215768677",
            "a3e4ceb42cbcd2c807d53aff90a8cb1f5ee3f031":
                "a3e4ceb42cbcd2c807d53aff90a8cb1f5ee3f031",
        }
        for raw, want in cases.items():
            self.assertEqual(paperpusher.normalise_ref(raw), want, raw)

    def test_rejects_nothing(self):
        with self.assertRaises(ValueError):
            paperpusher.normalise_ref("   ")


class ResolveDate(unittest.TestCase):
    def test_uses_the_real_date_when_there_is_one(self):
        self.assertEqual(paperpusher.resolve_date({"publicationDate": "2020-04-15"}),
                         ("2020-04-15", "day"))

    def test_falls_back_to_the_month_in_the_arxiv_id(self):
        rec = {"publicationDate": None, "externalIds": {"ArXiv": "2004.07180"},
               "year": 2020}
        self.assertEqual(paperpusher.resolve_date(rec), ("2020-04-15", "month"))

    def test_handles_the_old_style_arxiv_id(self):
        rec = {"externalIds": {"ArXiv": "math/0309136"}, "year": 2003}
        self.assertEqual(paperpusher.resolve_date(rec), ("2003-09-15", "month"))

    def test_year_only_lands_mid_year(self):
        self.assertEqual(paperpusher.resolve_date({"year": 1998}), ("1998-07-01", "year"))

    def test_nothing_usable_gives_nothing(self):
        self.assertEqual(paperpusher.resolve_date({}), (None, None))

    def test_ignores_an_impossible_month(self):
        rec = {"externalIds": {"ArXiv": "2099.00001"}, "year": 2020}
        self.assertEqual(paperpusher.resolve_date(rec), ("2020-07-01", "year"))


class OpenAlexToSemanticScholar(unittest.TestCase):
    def test_prefers_the_arxiv_id_over_an_arxiv_doi(self):
        # Semantic Scholar does not resolve 10.48550/arXiv.x as a DOI
        w = {"doi": "https://doi.org/10.48550/arXiv.2004.07180", "ids": {}}
        self.assertEqual(paperpusher.to_s2_id(w), "ARXIV:2004.07180")

    def test_uses_a_normal_doi(self):
        w = {"doi": "https://doi.org/10.1/x", "ids": {}}
        self.assertEqual(paperpusher.to_s2_id(w), "DOI:10.1/x")

    def test_uses_a_separate_arxiv_id_field(self):
        w = {"doi": "", "ids": {"arxiv": "https://arxiv.org/abs/2106.00001"}}
        self.assertEqual(paperpusher.to_s2_id(w), "ARXIV:2106.00001")

    def test_gives_up_when_there_is_no_identifier(self):
        self.assertIsNone(paperpusher.to_s2_id({"doi": "", "ids": {}}))


if __name__ == "__main__":
    unittest.main()
