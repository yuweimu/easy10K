import unittest
from decimal import Decimal

from statement_parsing import normalize_statement_label, parse_cell_amount, replace_raw_aliases


class ReplaceRawAliasesTests(unittest.TestCase):
    def test_replaces_only_exact_whole_labels(self):
        canonical = "归属于母公司股东的净利润"
        for source, expected in (
            ("母公司股东的净利润/(亏损)", canonical),
            ("归属母公司所有者净利润", canonical),
            (canonical, canonical),
            ("其中：归属母公司所有者净利润", "其中：归属母公司所有者净利润"),
            ("guishu母公司股东的净利润/(亏损)", "guishu母公司股东的净利润/(亏损)"),
        ):
            with self.subTest(source=source):
                self.assertEqual(replace_raw_aliases(source), expected)


class NormalizeStatementLabelTests(unittest.TestCase):
    def test_dash_prefix_is_removed_from_labels_but_not_amounts(self):
        label = "其他权益工具投资公允价值变动"
        for prefix in ("-", "－", "—", " - "):
            with self.subTest(prefix=prefix):
                self.assertEqual(normalize_statement_label(prefix + label), label)
                self.assertEqual(normalize_statement_label(prefix + label, balance_sheet=True), label)
        self.assertEqual(parse_cell_amount("-1,234.50"), Decimal("-1234.50"))

    def test_remove_parenthesized_substrings_containing_decrease(self):
        for source, expected in (
            ("净(减少)/增加", "净/增加"),
            ("净（本期减少额）/增加", "净/增加"),
            ("现金(增加或减少)净额(减少以负号列示)", "现金"),
            ("现金(注释)(本期减少)(其他)", "现金"),
        ):
            with self.subTest(source=source):
                self.assertEqual(normalize_statement_label(source), expected)

    def test_unmapped_rows_include_original_and_normalized_labels(self):
        from line_item_chart import LineItemChart
        from statement_digestion import parse_statement
        for statement in ("balance_sheet", "income_statement", "cash_flow_statement"):
            with self.subTest(statement=statement):
                original = "五、本期现金及现金等价物净(减少)/增加"
                state = parse_statement(
                    "| 项目 | 本期 | 上期 |\n| " + original + " | 123 | |",
                    LineItemChart(), statement,
                )
                self.assertEqual(state.unmapped_rows, [{
                    "line": 2, "original_label": original,
                    "label": normalize_statement_label(original, balance_sheet=statement == "balance_sheet"),
                }])

    def test_unknown_rows_are_ignored_only_before_statement_amounts(self):
        from line_item_chart import LineItemChart
        from statement_digestion import parse_statement

        markdown = "\n".join((
            "| 项目 | 本期 | 上期 |",
            "| 编制单位甲 | 未经审计 | 人民币千元 |",
            "| 未知空项甲 | - | |",
            "| 未知本期甲 | (1,234.50) | 未经审计 |",
            "| 未知正文甲 | - | |",
            "| 未知上期甲 | 未经审计 | 0 |",
        ))
        for statement in ("balance_sheet", "income_statement", "cash_flow_statement"):
            with self.subTest(statement=statement):
                state = parse_statement(markdown, LineItemChart(), statement)
                self.assertEqual([row["label"] for row in state.unmapped_rows],
                                 ["未知本期甲", "未知正文甲", "未知上期甲"])

    def test_myw(self):
        cases = (
            ("汇兑收益（损失以“－”号填列）", "汇兑损益"),
            ("汇兑（损失）／收益", "汇兑损益"),
        )
        for source, expected in cases:
            with self.subTest(source=source):
                self.assertEqual(normalize_statement_label(source), expected)

    def test_basic(self):
        cases = (
            ("筹资活动产生的现金流量净额", "筹资活动产生现金流量"),
            ("发放贷款及垫款(一年内)", "发放贷款和垫款"),
            ("发放垫款和垫款(一年内)", "发放贷款和垫款"),
            ("发放贷款及垫款(1年内)", "发放贷款和垫款"),
            ("发放贷款和垫款(1年内)", "发放贷款和垫款"),
            ("发放垫款和贷款(1年内)", "发放贷款和垫款"),

            ("其中:应付利息", "应付利息"),
            ("公允价值变动(损失)╱收益", "公允价值变动/收益"),
            ("汇兑(损失)╱ 收益 ", "汇兑/收益"),
            ("支付其他与投资活动有关的现金", "支付其他与投资活动有关现金"),
            ("购买子公司部分少数股权支付的现金净额", "取得子公司部分少数股权支付现金"),
            ("卖出回购金融资产款*", "卖出回购金融资产款"),
        )
        for source, expected in cases:
            with self.subTest(source=source):
                self.assertEqual(normalize_statement_label(source), expected)


    def test_common_statement_labels(self):
        cases = (
            ("", ""),
            (" ☆（一）1. 其中：营业收入【附注六】 ", "营业收入"),
            ("投资收益（损失以“-”号填列）", "投资收益"),
            ("基本每股收益（人民币元／股）", "基本每股收益"),
            ("取得子公司及其他营业单位所支付的现金净额", "收到子公司支付现金"),
            ("经营活动现金流入小计：", "经营活动现金流入小计"),
            ("投资收益／损失╱转回", "投资收益/损失/转回"),
        )
        for source, expected in cases:
            with self.subTest(source=source):
                self.assertEqual(normalize_statement_label(source), expected)

    def test_balance_sheet_preserves_disclosure_and_section_markers(self):
        cases = (
            ("☆（一）1. 其中：应收票据【附注】", "应收票据"),
            (" 流动资产： ", "流动资产"),
            ("负债及所有者权益（或股东权益）总计", "负债和所有者权益总计"),
            ("元／股╱份", "元/股/份"),
        )
        for source, expected in cases:
            with self.subTest(source=source):
                self.assertEqual(normalize_statement_label(source, balance_sheet=True), expected)


    def test_synonum(self):
        cases = (
            ("处置子公司及其他经营单位减少的现金净额", "处置子公司减少现金"),
            ("处置子公司所支付的现金", "处置子公司支付现金"),
            ("筹资活动(所用)/产生的现金流量净额", "筹资活动产生现金流量"),
            ("归属于母公司股东的净利润", "母公司所有者净利润"),
        )
        for source, expected in cases:
            with self.subTest(source=source):
                self.assertEqual(normalize_statement_label(source), expected)

    def test_balance_sheet_disclosure_matches_using_latest_parent(self):
        from line_item_chart import LineItemChart
        from statement_digestion import parse_statement
        chart = LineItemChart()
        state = parse_statement(
            "| 项目 | 期末余额 | 期初余额 |\n"
            "| 其他应收款 | 100 | |\n"
            "| 其中：应收利息 | 5 | |\n",
            chart, "balance_sheet",
        )
        item_id = "bs.Asset.Current.OtherReceivables.InterestReceivable"
        self.assertIn(item_id, state.amounts)
        self.assertEqual(state.original_names[item_id], "其中:应收利息")
        self.assertEqual(state.unmapped_rows, [])

    def test_matching_disclosure_prefix_does_not_bypass_ignored_rows(self):
        from pathlib import Path
        import tempfile
        from line_item_chart import LineItemChart
        from balance_sheet_item_resolver import BalanceSheetItemResolver
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "chart.txt"
            path.write_text(
                "bs.Asset.Current.CustomerDeposits|客户存款\n"
                "0|其中：客户存款\n", encoding="utf-8",
            )
            chart = LineItemChart(path)
            resolver = BalanceSheetItemResolver(chart)
            self.assertEqual(resolver.resolve("其中:客户存款").item_id, "0")
            self.assertEqual(resolver.sections.stack, ["bs"])
            self.assertEqual(resolver.resolve("客户存款").item_id,
                             "bs.Asset.Current.CustomerDeposits")

    def test_wrapped_associate_income_preserves_first_row_amount(self):
        from decimal import Decimal
        from line_item_chart import LineItemChart
        from statement_digestion import parse_statement
        for repeated_header in ("", "| 项目 | 本期 | 上期 |\n| --- | --- | --- |\n"):
            with self.subTest(repeated_header=bool(repeated_header)):
                state = parse_statement(
                    "| 项目 | 本期 | 上期 |\n"
                    "| 营业总收入 | 200,000,000 | 150,000,000 |\n"
                    "| 投资收益 | 127,904,281.28 | 99,738,765.09 |\n"
                    "| 其中：对联营企业和合营企 | -4,116,070.70 | 1,923,835.45 |\n"
                    + repeated_header +
                    "| 业的投资收益 | | |\n"
                    "| 营业利润 | 24,946,935,082.74 | 18,001,510,273.08 |\n",
                    LineItemChart(), "income_statement",
                )
                self.assertEqual(state.amounts["is.TotalRevenue.11.01"], Decimal("-4116070.70"))
                self.assertEqual(state.unmapped_rows, [])
                self.assertEqual(state.issues, [])
                self.assertIn("is.OperatingProfit", state.amounts)

if __name__ == "__main__":
    unittest.main()
