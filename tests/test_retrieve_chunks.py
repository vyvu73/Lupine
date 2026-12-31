import unittest
from unittest import mock

from src.ingestion.park_names import PARK_DISPLAY_NAMES, detect_park_code
from src.retrieval import retrieve_chunks as retrieval


class RetrieveChunksTests(unittest.TestCase):
    def setUp(self):
        self.conn = self.patch("get_db_connection").return_value
        self.embed = self.patch("generate_embedding")
        self.embed.return_value = [0.1]
        self.query = self.patch("run_vector_query")
        self.query.side_effect = self.rows

    def patch(self, name):
        patcher = mock.patch.object(retrieval, name)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def rows(self, conn, vector, park_name, reviews, limit):
        """As many matching rows as asked for; reviews are close enough to be kept."""
        return [{"park_name": park_name, "review": reviews, "distance": 0.4} for _ in range(limit)]

    def counts(self, chunks):
        """park name -> (chunks, reviews among them)"""
        parks = dict.fromkeys(chunk["park_name"] for chunk in chunks)
        return {park: (sum(c["park_name"] == park for c in chunks),
                       sum(c["park_name"] == park and c["review"] for c in chunks)) for park in parks}

    def expected(self, codes, per_park):
        return {PARK_DISPLAY_NAMES[code]: (per_park, 1) for code in codes}

    def test_two_parks_get_five_chunks_each(self):
        chunks = retrieval.retrieve_chunks("Compare Yosemite and Death Valley", park_codes=["yose", "deva"])

        self.assertEqual(self.counts(chunks), self.expected(["yose", "deva"], 5))
        self.embed.assert_called_once_with("Compare Yosemite and Death Valley")
        self.conn.close.assert_called_once()

    def test_three_parks_get_four_chunks_each(self):
        codes = ["yose", "seki", "jotr"]
        self.assertEqual(self.counts(retrieval.retrieve_chunks("Fees?", park_codes=codes)), self.expected(codes, 4))

    def test_every_park_gets_three_chunks(self):
        codes = list(PARK_DISPLAY_NAMES)
        self.assertEqual(self.counts(retrieval.retrieve_chunks("Best park?", park_codes=codes)), self.expected(codes, 3))

    def test_one_or_no_park_searches_as_before(self):
        for codes in ([], ["yose"], ["yose", "yose"]):
            with self.subTest(codes=codes), mock.patch.object(retrieval, "search_chunks") as search:
                self.assertIs(retrieval.retrieve_chunks("Is Tioga Road open?", k=7, park_codes=codes), search.return_value)
                search.assert_called_once_with(self.conn, [0.1], "Is Tioga Road open?", k=7)

    def test_display_names_filter_to_their_own_park(self):
        for code, name in PARK_DISPLAY_NAMES.items():
            self.assertEqual(detect_park_code(name), code)


if __name__ == "__main__":
    unittest.main()
