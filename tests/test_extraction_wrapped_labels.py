import unittest

from extract import _combine_continuation_rows
from statement_parsing import normalize_statement_label


class ExtractionWrappedLabelTests(unittest.TestCase):
    def test_synonym_crossing_row_boundary_keeps_first_row_amounts(self):
        rows = [
            ["其中：对联营企业和合营企", "-4,116,070.70", "1,923,835.45"],
            ["业的投资收益", "", ""],
            ["营业利润", "24,946,935,082.74", "18,001,510,273.08"],
        ]
        result = _combine_continuation_rows(rows, "income_statement")
        self.assertEqual(len(result), 2)
        self.assertEqual(normalize_statement_label(result[0][0]),
                         normalize_statement_label("对联营企业和合营企业的投资收益"))
        self.assertEqual(result[0][1:], rows[0][1:])
        self.assertEqual(result[1], rows[2])

    def test_unrelated_blank_and_populated_rows_are_not_consumed(self):
        for following in (["未知披露", "", ""], ["业的投资收益", "5", "6"]):
            with self.subTest(following=following):
                rows = [["其中：对联营企业和合营企", "-4", "1"], following]
                self.assertEqual(_combine_continuation_rows(rows, "income_statement"), rows)
