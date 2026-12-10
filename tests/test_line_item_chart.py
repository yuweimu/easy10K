import tempfile
import unittest
from pathlib import Path

from line_item_chart import LineItemChart


class LineItemChartItemNamesTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        source_path = Path(self.temp_dir.name, "line-item-chart.txt")
        source_path.write_text(
            "\n".join((
                "11|资产|Assets",
                "1101|流动资产|Current Assets",
                "110101|货币资金|Cash and Cash Equivalents",
                "110101|现金|Cash",
                "21|负债|Liabilities",
                "31|股东权益|Shareholders' Equity",
                "0|负债和股东权益总计|Total Liabilities and Shareholders' Equity",
                "41|营业收入|Operating Revenue",
                "4101|其中：营业收入|Operating Revenue",
                "81|经营活动产生的现金流量净额|Net Cash from Operating Activities",
                "87|期末现金及现金等价物余额|Closing Cash",
            )),
            encoding="utf-8",
        )
        self.chart = LineItemChart(source_path)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_balance_sheet_names_include_canonical_names_aliases_and_totals(self):
        for title in ("balance_sheet", "合并及公司资产负债表"):
            with self.subTest(title=title):
                names = self.chart.item_names(title)

                self.assertEqual(names["货币资金"].item_id, 110101)
                self.assertEqual(names["现金"].item_id, 110101)
                self.assertEqual(names["负债和股东权益总计"].item_id, 0)
                self.assertLess(list(names).index("货币资金"), list(names).index("现金"))
                self.assertNotIn("营业收入", names)
                self.assertNotIn("经营活动产生的现金流量净额", names)

    def test_internal_and_chinese_titles_select_the_same_family(self):
        cases = (
            ("income_statement", "合并利润表", "营业收入"),
            ("cash_flow_statement", "合并现金流量表", "经营活动产生的现金流量净额"),
        )
        for internal_title, chinese_title, expected_name in cases:
            with self.subTest(internal_title=internal_title):
                self.assertEqual(
                    self.chart.item_names(internal_title),
                    self.chart.item_names(chinese_title),
                )
                self.assertIn(expected_name, self.chart.item_names(internal_title))

    def test_canonical_names_first_preserves_extraction_order(self):
        chart_order = list(self.chart.item_names("balance_sheet"))
        canonical_first = list(self.chart.item_names(
            "balance_sheet", canonical_names_first=True))

        self.assertEqual(
            chart_order,
            ["资产", "流动资产", "货币资金", "现金", "负债", "股东权益", "负债和股东权益总计"],
        )
        self.assertEqual(
            canonical_first,
            ["资产", "流动资产", "货币资金", "负债", "股东权益", "现金", "负债和股东权益总计"],
        )

    def test_unknown_statement_has_no_names(self):
        self.assertEqual(self.chart.item_names("unknown"), {})


if __name__ == "__main__":
    unittest.main()
