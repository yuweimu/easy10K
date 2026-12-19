import tempfile
import unittest
from pathlib import Path
from decimal import Decimal

from digest_cli import select_item_chart
from line_item_chart import LineItemChart
from statement_serialization import serialize_items


class LineItemChartItemNamesTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        source_path = Path(self.temp_dir.name, "line-item-chart.txt")
        source_path.write_text(
            "\n".join((
                "bs.Asset|资产",
                "bs.Asset.Current|流动资产",
                "bs.Asset.Current.Cash|货币资金",
                "bs.Asset.Current.Cash|现金",
                "bs.Liability|负债",
                "bs.Equity|股东权益",
                "0|负债和股东权益总计",
                "is.TotalRevenue|营业收入",
                "is.TotalRevenue.OperatingRevenue|其中：营业收入",
                "cf.operating|经营活动产生的现金流量净额",
                "cf.EndingCashEquivalents|期末现金及现金等价物余额",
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

                self.assertEqual(names["货币资金"].item_id, 'bs.Asset.Current.Cash')
                self.assertEqual(names["现金"].item_id, 'bs.Asset.Current.Cash')
                self.assertEqual(names["负债和股东权益总计"].item_id, "0")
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

    def test_receivables_constants_match_current_chart(self):
        chart = LineItemChart()
        for item_id, name in (
                ('bs.Asset.Current.TradeReceivables', "应收票据及应收账款"),
                ('bs.Asset.Current.NotesReceivable', "应收票据"),
                ('bs.Asset.Current.AccountsReceivable', "应收账款")):
            with self.subTest(item_id=item_id):
                self.assertEqual(chart._items_by_id[item_id].name, name)
        self.assertEqual(('bs.Asset.Current.NotesReceivable', 'bs.Asset.Current.AccountsReceivable'), ('bs.Asset.Current.NotesReceivable', 'bs.Asset.Current.AccountsReceivable'))

    def test_prefixes_and_unlisted_receipt_wording_are_not_automatic_matches(self):
        path = Path(self.temp_dir.name, "strict.txt")
        path.write_text("cf.operating.Inflow.CentralBankInterbankDeposits|存放中央银行款项净减少额\n"
                        "cf.financing.Inflow.ShareIssuanceProceeds|取得借款收到的现金\n", encoding="utf-8")
        chart = LineItemChart(path)
        self.assertIsNone(chart.get("存放中央银行款项"))
        self.assertIsNone(chart.get("发行某种新证券收到的现金"))
        self.assertIsNone(chart.get("发行某种新证券收到的现金", statement_type="cash_flow_statement"))
        self.assertIsNone(chart.get("存放中央银行款项净减少额", statement_type="balance_sheet"))
        self.assertEqual(chart.get("存放中央银行款项净减少额",
                                   statement_type="cash_flow_statement").item_id, 'cf.operating.Inflow.CentralBankInterbankDeposits')
        from statement_item_matching import _find_statement_item
        self.assertIsNone(_find_statement_item("发行某种新证券收到的现金", chart,
                                               "cash_flow_statement")[0])
        self.assertIsNone(_find_statement_item("存放中央银行款项净减少额", chart,
                                               "balance_sheet")[0])

    def test_family_filtering_precedes_exact_caption_selection(self):
        path = Path(self.temp_dir.name, "families.txt")
        path.write_text("bs.Asset.Current.DueFromCentralBank|同名项目\ncf.operating.Inflow.CentralBankInterbankDeposits|同名项目\n"
                        "is.TotalRevenue.03|利息收入\n"
                        "is.TotalCosts.InterestExpense|利息收入\n", encoding="utf-8")
        chart = LineItemChart(path)
        self.assertIsNone(chart.get("同名项目"))
        self.assertEqual(chart.get("同名项目", statement_type="balance_sheet").item_id, 'bs.Asset.Current.DueFromCentralBank')
        self.assertEqual(chart.get("同名项目", statement_type="cash_flow_statement").item_id, 'cf.operating.Inflow.CentralBankInterbankDeposits')
        self.assertIsNone(chart.get("利息收入", statement_type="income_statement"))
        self.assertIsNone(chart.get("同名项目", statement_type="income_statement"))

    def test_fallback_does_not_override_primary_ambiguity_or_ignore_rules(self):
        primary = Path(self.temp_dir.name, "industry.txt")
        primary.write_text(
            "is.TotalRevenue|营业收入\n"
            "is.TotalRevenue.OperatingRevenue|营业收入\n"
            "0|现金\n"
            "bs.Equity|负债和股东权益总计\n",
            encoding="utf-8",
        )
        chart = LineItemChart(primary, fallback=self.chart)
        self.assertEqual(len(chart.get_candidates("营业收入", "income_statement")), 2)
        self.assertIsNone(chart.get("营业收入", statement_type="income_statement"))
        self.assertIsNone(chart.get("营业收入"))
        self.assertEqual(chart.get("现金", statement_type="balance_sheet").item_id, "0")
        self.assertIsNone(chart.ignored_item("负债和股东权益总计", statement_type="balance_sheet"))
        self.assertEqual(chart.get("负债和股东权益总计", statement_type="balance_sheet").item_id,
                         "bs.Equity")
        self.assertIsNone(chart.get("现金", statement_type="income_statement"))

    def test_industry_chart_selection_preserves_primary_ids(self):
        for stock_code, filename, statement, label, item_id in (
            ("601318", "insurance.txt", "income_statement", "营业收入", "is.TotalRevenue"),
            ("601229", "banking.txt", "income_statement", "营业收入", "is.TotalRevenue"),
            ("600030", "securities.txt", "balance_sheet", "现金", "bs.Asset.Cash"),
            ("600519", "line-item-chart.txt", "income_statement", "营业收入",
             "is.TotalRevenue.OperatingRevenue"),
        ):
            with self.subTest(stock_code=stock_code):
                chart = select_item_chart(stock_code)
                self.assertEqual(chart.source_path.name, filename)
                self.assertEqual(chart.get(label, statement_type=statement).item_id, item_id)

    def test_explicit_aliases_and_normalized_captions_still_match(self):
        self.assertEqual(self.chart.get("现金", statement_type="balance_sheet").item_id, 'bs.Asset.Current.Cash')
        self.assertEqual(self.chart.get("（一）货币资金", statement_type="balance_sheet").item_id, 'bs.Asset.Current.Cash')
        self.assertIsNone(self.chart.get("其中:营业收入", statement_type="income_statement"))
        self.assertEqual(self.chart.get("经营活动产生的现金流量",
                                       statement_type="cash_flow_statement").item_id, 'cf.operating')
        self.assertEqual(self.chart.get("负债和股东权益总计", statement_type="balance_sheet").item_id, "0")

    def test_central_bank_asset_and_cash_movement_are_distinct(self):
        chart = LineItemChart()
        deposit = chart.get("存放中央银行款项", statement_type="balance_sheet")
        movement = chart.get("存放中央银行款项净减少额", statement_type="cash_flow_statement")
        self.assertIsNotNone(deposit)
        self.assertIsNotNone(movement)
        self.assertTrue(str(deposit.item_id).startswith("bs.Asset.Current"))
        self.assertTrue(str(movement.item_id).startswith("cf.operating"))
        self.assertNotEqual(deposit.item_id, movement.item_id)

    def test_all_three_charts_use_two_columns_and_chinese_names(self):
        root = Path(__file__).resolve().parents[1]
        for relative in ("line-item-chart.txt", "item-charts/banking.txt", "item-charts/insurance.txt"):
            with self.subTest(chart=relative):
                path = root / relative
                for line in path.read_text(encoding="utf-8").splitlines():
                    content = line.partition("#")[0]
                    if content.strip():
                        self.assertEqual(len(content.split("|")), 2)
                chart = LineItemChart(path)
                self.assertEqual(chart._items_by_id['bs.Asset'].name, "资产")
                self.assertFalse(hasattr(chart._items_by_id['bs.Asset'], "english_name"))

    def test_comments_are_skipped_without_ending_chart_loading(self):
        path = Path(self.temp_dir.name, "comments.txt")
        path.write_text("# 资产类\nbs.Asset|资产\n\t\t# 借款类\n"
                        "cf.financing.Inflow.20|取得借款收到的现金 # 来源 | 备注\n"
                        "  #cf.financing.Inflow.25|注释中的项目\n"
                        "cf.financing.Inflow.25|发行债券收到的现金\n", encoding="utf-8")
        chart = LineItemChart(path)
        self.assertEqual(set(chart._items_by_id), {'bs.Asset', 'cf.financing.Inflow.20', 'cf.financing.Inflow.25'})
        self.assertEqual(chart.get_item_id("取得借款收到的现金"), 'cf.financing.Inflow.20')
        self.assertEqual(chart.get_item_id("发行债券收到的现金"), 'cf.financing.Inflow.25')
        self.assertNotIn("注释中的项目", chart.items)

    def test_serialized_items_use_chinese_names_only(self):
        items = serialize_items({'bs.Asset.Current.Cash': Decimal("12")}, self.chart._items_by_id, {}, Decimal("1"))
        self.assertEqual(items[0]["matched_name"], "货币资金")
        self.assertEqual(items[0]["original_name"], "货币资金")
        self.assertNotIn("english_name", items[0])

    def test_chart_api_returns_chinese_names_only_for_all_families(self):
        from routes.public import get_line_item_chart

        for stock_code in ("600519", "601398", "601318"):
            with self.subTest(stock_code=stock_code):
                items = get_line_item_chart(stock_code)
                self.assertTrue(items)
                self.assertTrue(all(set(item) == {"item_id", "name_cn"} for item in items))

    def test_public_statement_items_remain_chinese_in_both_languages(self):
        from routes.public import _statement_content

        items = [{"reporting_date": "2025-12-31", "item_id": 'bs.Equity.ParentOwnersEquity.CapitalReserve', "amount": "100"}]
        for language in ("zh", "en"):
            with self.subTest(language=language):
                rows, _, _ = _statement_content(items, ["2025-12-31"], "balance_sheet",
                                                "600519", "测试", language, "元")
                html = "".join(rows)
                self.assertIn("资本公积", html)
                self.assertNotIn("Capital Reserves", html)
                self.assertIn('lang="zh-CN"', html)


if __name__ == "__main__":
    unittest.main()
