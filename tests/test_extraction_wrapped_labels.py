import unittest

from extract import Statement, _combine_continuation_rows


class ExtractionWrappedLabelTests(unittest.TestCase):
    def test_synonym_crossing_row_boundary_keeps_first_row_amounts(self):
        rows = [
            ["其中：对联营企业和合营企", "-4,116,070.70", "1,923,835.45"],
            ["业的投资收益", "", ""],
            ["营业利润", "24,946,935,082.74", "18,001,510,273.08"],
        ]
        result = _combine_continuation_rows(rows, "income_statement")
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0][0], "其中：对联营企业和合营企业的投资收益")
        self.assertEqual(result[0][1:], rows[0][1:])
        self.assertEqual(result[1], rows[2])

    def test_markdown_keeps_source_labels_and_joins_page_break(self):
        rows = [
            ["项目", "本期", "上期"],
            ["归属于母公司所有者权益", "244,637,811,032.18", "233,105,984,399.47"],
            ["（或股东权益）合计", "", ""],
            ["所有者权益（或股东权益）合计", "253,959,753,919.07", "242,011,315,120.60"],
        ]
        combined = _combine_continuation_rows(rows, "balance_sheet")
        markdown = Statement("合并资产负债表", rows=combined).markdown()
        self.assertEqual(len(combined), 3)
        self.assertIn("| 归属于母公司所有者权益（或股东权益）合计 | 244,637,811,032.18 | 233,105,984,399.47 |", markdown)
        self.assertIn("| 所有者权益（或股东权益）合计 | 253,959,753,919.07 | 242,011,315,120.60 |", markdown)

    def test_unrelated_blank_and_populated_rows_are_not_consumed(self):
        for following in (["未知披露", "", ""], ["业的投资收益", "5", "6"]):
            with self.subTest(following=following):
                rows = [["其中：对联营企业和合营企", "-4", "1"], following]
                self.assertEqual(_combine_continuation_rows(rows, "income_statement"), rows)
