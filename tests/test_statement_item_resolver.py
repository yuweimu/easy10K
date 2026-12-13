from decimal import Decimal
from pathlib import Path
import unittest
from unittest.mock import patch
from collections import defaultdict
import tempfile

from balance_sheet_item_resolver import BalanceSheetItemResolver
from line_item_chart import LineItemChart
from statement_digestion import parse_statement
from statement_item_resolver import StatementItemResolver
from statement_parsing import normalize_statement_label


class StatementItemResolverTests(unittest.TestCase):
    def setUp(self):
        self.chart = LineItemChart()

    def resolve_rows(self, chart, labels):
        resolver = StatementItemResolver(chart, "income_statement")
        return [resolver.resolve_item_id(normalize_statement_label(label)) for label in labels]

    def test_chart_preserves_all_interest_candidates_in_statement_family(self):
        self.assertEqual(
            {item.item_id for item in self.chart.get_candidates("其中：利息收入", "income_statement")},
            {'is.TotalRevenue.03', 'is.TotalRevenue.03.01', 'is.TotalCosts.FinancialExpenses.03'},
        )
        self.assertEqual(self.chart.get_candidates("利息收入", "balance_sheet"), ())

    def test_revenue_net_interest_and_financial_expense_sections(self):
        self.assertEqual(self.resolve_rows(self.chart, [
            "营业总收入", "利息收入", "利息净收入", "利息收入", "利息支出",
            "财务费用", "利息费用", "其中：利息收入", "营业利润", "利息收入",
        ]), ['is.TotalRevenue', 'is.TotalRevenue.03', 'is.TotalRevenue.03', 'is.TotalRevenue.03.01', 'is.TotalRevenue.03.03', 'is.TotalCosts.FinancialExpenses', 'is.TotalCosts.FinancialExpenses.01', 'is.TotalCosts.FinancialExpenses.03', 'is.OperatingProfit', 'is.TotalRevenue.03'])

    def test_chart_family_uses_native_interest_ids(self):
        root = Path(__file__).resolve().parents[1]
        for family, expected in (("banking", 'is.TotalRevenue.OperatingRevenue.01'), ("insurance", 'is.TotalRevenue.Premiums')):
            with self.subTest(family=family):
                chart = LineItemChart(root / "item-charts" / f"{family}.txt")
                self.assertEqual(self.resolve_rows(chart, ["利息收入"]), [expected])

    def test_impairment_matches_normalized_label_and_section(self):
        for label, suffix in (
            ("信用减值", "CreditImpairmentLosses"),
            ("资产减值", "AssetImpairmentLosses"),
        ):
            with self.subTest(label=label):
                resolver = StatementItemResolver(self.chart, "income_statement")
                resolver.resolve_item_id("营业总成本")
                self.assertEqual(resolver.resolve_item_id(label + "损益"),
                                 "is.TotalCosts." + suffix)
                resolver.resolve_item_id("公允价值变动收益")
                self.assertEqual(resolver.resolve_item_id("减：" + label + "损失"),
                                 "is." + suffix)

    def test_distinct_sections_do_not_conflict(self):
        state = parse_statement("\n".join([
            "| 项目 | 本期 | 上期 |",
            "| 营业总收入 | 3000000000 | |",
            "| 利息收入 | 2312908859.91 | |",
            "| 财务费用 | 10 | |",
            "| 利息收入 | 402102001.51 | |",
        ]), self.chart, "income_statement")
        self.assertEqual(state.amounts['is.TotalRevenue.03'], Decimal("2312908859.91"))
        self.assertEqual(state.amounts['is.TotalCosts.FinancialExpenses.03'], Decimal("402102001.51"))
        self.assertEqual(state.issues, [])

    def test_same_section_conflicts_are_not_hidden(self):
        for heading, item_id in (("营业总收入", 'is.TotalRevenue.03'), ("财务费用", 'is.TotalCosts.FinancialExpenses.03')):
            with self.subTest(heading=heading):
                state = parse_statement("\n".join([
                    "| 项目 | 本期 | 上期 |", f"| {heading} | 100 | |",
                    "| 利息收入 | 20 | |", "| 利息收入 | 30 | |",
                ]), self.chart, "income_statement")
                self.assertTrue(any(f"Conflicting amounts for item {item_id}(" in issue
                                    for issue in state.issues), state.issues)

    def test_report_override_has_precedence_over_section(self):
        with patch.dict("statement_item_resolver.SOURCE_INCOME_ROWS", {"report": {"利息收入": 'is.TotalRevenue.03.01'}}):
            resolver = StatementItemResolver(self.chart, "income_statement", pdf_hash="report")
            resolver.resolve_item_id("财务费用")
            self.assertEqual(resolver.resolve_item_id("利息收入"), 'is.TotalRevenue.03.01')

    def duplicate_groups(self):
        groups = {}
        for statement in ("balance_sheet", "income_statement", "cash_flow_statement"):
            labels = defaultdict(set)
            for alias, ids in self.chart._alias_item_ids.items():
                normalized = normalize_statement_label(alias, balance_sheet=statement == "balance_sheet")
                labels[normalized].update(item.item_id for item in self.chart.get_candidates(alias, statement))
            for label, ids in labels.items():
                if len(ids) > 1:
                    groups[statement, label] = ids
        return groups

    def test_every_duplicate_group_requires_context(self):
        groups = self.duplicate_groups()
        self.assertEqual(len(groups), 29)
        for (statement, label), ids in groups.items():
            with self.subTest(statement=statement, label=label):
                if statement == "balance_sheet":
                    resolver = BalanceSheetItemResolver(self.chart)
                    self.assertIsNone(resolver.resolve(label))
                else:
                    resolver = StatementItemResolver(self.chart, statement)
                    self.assertIsNone(resolver.resolve_item_id(label))
                self.assertIsNotNone(resolver.last_ambiguity)
                for item_id in ids:
                    self.assertIn(str(item_id), resolver.last_ambiguity)

    def test_all_duplicate_groups_have_explicit_context_policy(self):
        cases = {
            "可供出售金融资产": ("非流动资产", 'bs.Asset.NonCurrent.04'),
            "衍生金融资产": ("非流动资产", 'bs.Asset.NonCurrent.DerivativeFinancialAssets'),
            "应付债券": ("非流动负债", 'bs.Liability.NonCurrent.BondsPayable'),
            "衍生金融负债": ("非流动负债", 'bs.Liability.NonCurrent.DerivativeFinancialLiabilities'),
            "预计负债": ("非流动负债", 'bs.Liability.NonCurrent.Provisions'),
            "租赁负债": ("非流动负债", 'bs.Liability.NonCurrent.LeaseLiabilities'),
            "优先股": ("其他权益工具", 'bs.Equity.ParentOwnersEquity.OtherEquity.PreferredShares'),
            "其中:优先股": ("其他权益工具", 'bs.Equity.ParentOwnersEquity.OtherEquity.PreferredShares'),
            "永续债": ("其他权益工具", 'bs.Equity.ParentOwnersEquity.OtherEquity.PerpetualBonds'),
            "其中:永续债": ("其他权益工具", 'bs.Equity.ParentOwnersEquity.OtherEquity.PerpetualBonds'),
            "利息收入": ("财务费用", 'is.TotalCosts.FinancialExpenses.03'),
            "利息支出": ("利息净收入", 'is.TotalRevenue.03.03'),
            "手续费及佣金支出": ("手续费及佣金净收入", 'is.TotalRevenue.FeeIncome.CommissionExpenses'),
            "投资收益": ("银行投资收益", 'is.TotalRevenue.11'),
            "投资损失": ("营业总收入", 'is.InvestmentIncome'),
            "对联营公司和合营公司的投资收益": ("银行投资收益", 'is.TotalRevenue.11.01'),
            "公允价值变动损失": ("营业总收入", 'is.FairValueChangeGains'),
            "公允价值变动收益": ("银行投资收益", 'is.TotalRevenue.15'),
            "汇兑收益": ("营业总收入", 'is.ExchangeGains'),
            "资产处置损失": ("营业总收入", 'is.AssetDisposalGains'),
            "资产减值损失": ("营业总成本", 'is.TotalCosts.27'),
            "信用减值损失": ("营业总收入", 'is.CreditImpairmentLosses'),
            "以公允价值计量且其变动计入其他综合收益的金融资产公允价值变动损益": (
                self.chart._items_by_id['is.OCI.ParentOwners.NotClassify'].name, 'is.OCI.ParentOwners.NotClassify.EquityFairValueChanges'),
            "影子会计调整": (self.chart._items_by_id['is.OCI.ParentOwners.WillClassify'].name, 'is.OCI.ParentOwners.WillClassify.InsuranceFinanceChanges'),
            "其他": (self.chart._items_by_id['is.OCI.ParentOwners.NotClassify'].name, 'is.OCI.ParentOwners.NotClassify.Other'),
            "处置可供出售金融资产净减少额": (self.chart._items_by_id['cf.operating.Outflow'].name, 'cf.operating.Outflow.AvailableForSaleAssets'),
            "银行业务及证券业务拆借资金净减少额": (self.chart._items_by_id['cf.operating.Inflow'].name, 'cf.operating.Inflow.InterbankLending'),
            "发行债券收到的现金": (self.chart._items_by_id['cf.financing.Inflow.EquityContributions'].name, 'cf.financing.Inflow.01.03'),
            "发行永续债收到的现金": (self.chart._items_by_id['cf.financing.Inflow.EquityContributions'].name, 'cf.financing.Inflow.01.02'),
        }
        self.assertEqual({label for _, label in self.duplicate_groups()}, set(cases))
        for (statement, label) in self.duplicate_groups():
            heading, expected = cases[label]
            with self.subTest(statement=statement, label=label):
                if statement == "balance_sheet":
                    resolver = BalanceSheetItemResolver(self.chart)
                    resolver.update_sections(heading)
                    resolver.resolve(heading)
                    item = resolver.resolve(label)
                    actual = item.item_id if item else None
                else:
                    resolver = StatementItemResolver(self.chart, statement)
                    resolver.resolve_item_id(normalize_statement_label(heading))
                    actual = resolver.resolve_item_id(label)
                self.assertEqual(actual, expected)

    def test_ambiguity_is_reported_even_for_zero_amount(self):
        for statement, label in (("balance_sheet", "预计负债"),
                                 ("income_statement", "投资收益"),
                                 ("cash_flow_statement", "发行债券收到的现金")):
            with self.subTest(statement=statement):
                state = parse_statement(f"| 项目 | 本期 | 上期 |\n| {label} | 0 | |", self.chart, statement)
                self.assertEqual(state.amounts, {})
                self.assertTrue(any("Ambiguous item label" in issue for issue in state.issues))

    def test_nested_section_restores_parent_and_does_not_open_from_ambiguity(self):
        resolver = StatementItemResolver(self.chart, "income_statement")
        resolver.resolve_item_id("营业总收入")
        resolver.resolve_item_id("利息收入")
        self.assertEqual(resolver.sections.stack, ['is.TotalRevenue'])
        resolver.resolve_item_id("银行投资收益")
        self.assertEqual(resolver.sections.stack, ['is.TotalRevenue', 'is.TotalRevenue.11'])
        resolver.resolve_item_id("对联营公司和合营公司的投资收益")
        resolver.resolve_item_id("银行其他收益")
        self.assertEqual(resolver.sections.stack, ['is.TotalRevenue'])
        resolver.resolve_item_id("财务费用")
        self.assertEqual(resolver.sections.stack, ['is.TotalCosts', 'is.TotalCosts.FinancialExpenses'])

    def test_context_does_not_leak_between_reports(self):
        self.resolve_rows(self.chart, ["财务费用", "利息收入"])
        self.assertEqual(self.resolve_rows(self.chart, ["利息收入"]), [None])

    def test_balance_sheet_classification_and_equity_boundaries(self):
        for label, current, noncurrent in (
                ("可供出售金融资产", 'bs.Asset.Current.DueFromFinancialInstitutions', 'bs.Asset.NonCurrent.04'),
                ("衍生金融资产", 'bs.Asset.Current.PreciousMetals', 'bs.Asset.NonCurrent.DerivativeFinancialAssets'),
                ("应付债券", 'bs.Liability.Current.BondsPayable', 'bs.Liability.NonCurrent.BondsPayable'),
                ("衍生金融负债", 'bs.Liability.Current.DerivativeFinancialLiabilities', 'bs.Liability.NonCurrent.DerivativeFinancialLiabilities'),
                ("预计负债", 'bs.Liability.Current.Provisions', 'bs.Liability.NonCurrent.Provisions'),
                ("租赁负债", 'bs.Liability.Current.LeaseLiabilities', 'bs.Liability.NonCurrent.LeaseLiabilities')):
            resolver = BalanceSheetItemResolver(self.chart)
            kind = "资产" if str(current).startswith("bs.Asset") else "负债"
            for heading, expected in (("流动" + kind, current), ("非流动" + kind, noncurrent)):
                with self.subTest(label=label, heading=heading):
                    resolver.update_sections(heading)
                    self.assertEqual(resolver.resolve(label).item_id, expected)
        resolver = BalanceSheetItemResolver(self.chart)
        resolver.update_sections("非流动负债")
        resolver.resolve("应付债券")
        self.assertEqual(resolver.resolve("优先股").item_id, 'bs.Liability.NonCurrent.BondsPayable.PreferredShares')
        self.assertEqual(resolver.resolve("永续债").item_id, 'bs.Liability.NonCurrent.BondsPayable.PerpetualBonds')
        resolver.resolve("其他权益工具")
        self.assertEqual(resolver.resolve("永续债").item_id, 'bs.Equity.ParentOwnersEquity.OtherEquity.PerpetualBonds')
        resolver.resolve("资本公积")
        self.assertIsNone(resolver.resolve("永续债"))

    def test_general_and_banking_presentations_for_each_alternative(self):
        for label, banking, general in (
                ("投资收益", 'is.TotalRevenue.11', 'is.InvestmentIncome'), ("投资损失", 'is.TotalRevenue.11', 'is.InvestmentIncome'),
                ("对联营公司和合营公司的投资收益", 'is.TotalRevenue.11.01', 'is.InvestmentIncome.01'),
                ("公允价值变动收益", 'is.TotalRevenue.15', 'is.FairValueChangeGains'), ("公允价值变动损失", 'is.TotalRevenue.15', 'is.FairValueChangeGains'),
                ("汇兑收益", 'is.TotalRevenue.17', 'is.ExchangeGains'), ("资产处置损失", 'is.TotalRevenue.AssetDisposalGains', 'is.AssetDisposalGains'),
                ("信用减值损失", 'is.TotalCosts.29', 'is.CreditImpairmentLosses'), ("资产减值损失", 'is.TotalCosts.27', 'is.AssetImpairmentLosses'),
                ("手续费及佣金支出", 'is.TotalRevenue.FeeIncome.CommissionExpenses', 'is.TotalCosts.FeesAndCommissions'), ("利息支出", 'is.TotalRevenue.03.03', 'is.TotalCosts.InterestExpense')):
            for heading, expected in (("银行其他收益", banking), ("营业总收入", general)):
                with self.subTest(label=label, heading=heading):
                    self.assertEqual(self.resolve_rows(self.chart, [heading, label])[-1], expected)

    def test_both_oci_subsections_and_shadow_accounting(self):
        for parent, shadow, other, fair in (
                ('is.OCI.ParentOwners.NotClassify', 'is.OCI.ParentOwners.NotClassify.InsuranceFinanceChanges', 'is.OCI.ParentOwners.NotClassify.Other', 'is.OCI.ParentOwners.NotClassify.EquityFairValueChanges'),
                ('is.OCI.ParentOwners.WillClassify', 'is.OCI.ParentOwners.WillClassify.InsuranceFinanceChanges', 'is.OCI.ParentOwners.WillClassify.Other', 'is.OCI.ParentOwners.WillClassify.FairValueChangeFVOCI')):
            with self.subTest(parent=parent):
                ids = self.resolve_rows(self.chart, [self.chart._items_by_id[parent].name,
                    "影子会计调整", "其他",
                    "以公允价值计量且其变动计入其他综合收益的金融资产公允价值变动损益"])
                self.assertEqual(ids, [parent, shadow, other, fair])

    def test_cash_flow_inflow_outflow_and_financing_instrument(self):
        for label, inflow, outflow in (
                ("处置可供出售金融资产净减少额", 'cf.operating.Inflow.AvailableForSaleDisposals', 'cf.operating.Outflow.AvailableForSaleAssets'),
                ("银行业务及证券业务拆借资金净减少额", 'cf.operating.Inflow.InterbankLending', 'cf.operating.Outflow.BorrowedFunds')):
            resolver = StatementItemResolver(self.chart, "cash_flow_statement")
            resolver.resolve_item_id("销售商品、提供劳务收到的现金")
            with self.subTest(label=label):
                self.assertEqual(resolver.resolve_item_id(label), inflow)
                resolver.resolve_item_id("购买商品、接受劳务支付的现金")
                self.assertEqual(resolver.resolve_item_id(label), outflow)
        resolver = StatementItemResolver(self.chart, "cash_flow_statement")
        resolver.resolve_item_id(self.chart._items_by_id['cf.financing.Inflow.ShareIssuanceProceeds'].name)
        self.assertEqual(resolver.resolve_item_id("发行债券收到的现金"), 'cf.financing.Inflow.ShareIssuanceProceeds')
        self.assertEqual(resolver.resolve_item_id("发行永续债收到的现金"), 'cf.financing.Inflow.ShareIssuanceProceeds')
        resolver.observe_sections("投资活动产生的现金流量")
        self.assertIsNone(resolver.resolve_item_id("发行债券收到的现金"))

    def test_populated_cash_inflow_subtotal_starts_outflow_block(self):
        state = parse_statement("\n".join([
            "| 项目 | 本期 | 上期 |", "| 经营活动现金流入小计 | 10 | |",
            "| 处置可供出售金融资产净减少额 | 2 | |",
        ]), self.chart, "cash_flow_statement")
        self.assertEqual(state.amounts['cf.operating.Outflow.AvailableForSaleAssets'], Decimal("2"))
        self.assertEqual(state.issues, [])

    def test_cash_flow_report_override_precedes_context(self):
        with patch.dict("statement_item_resolver.SOURCE_CASH_FLOW_ROWS", {
                "report": {"发行债券收到的现金": 'cf.financing.Inflow.ShareIssuanceProceeds'}}):
            resolver = StatementItemResolver(self.chart, "cash_flow_statement", pdf_hash="report")
            resolver.resolve_item_id(self.chart._items_by_id['cf.financing.Inflow.EquityContributions'].name)
            self.assertEqual(resolver.resolve_item_id("发行债券收到的现金"), 'cf.financing.Inflow.ShareIssuanceProceeds')

    def test_explicit_business_headings_switch_presentation(self):
        self.assertEqual(self.resolve_rows(self.chart, [
            "银行业务", "投资收益", "非银行业务", "投资收益",
        ]), [None, 'is.TotalRevenue.11', None, 'is.InvestmentIncome'])

    def test_chart_file_order_does_not_choose_ambiguous_ids(self):
        root = Path(__file__).resolve().parents[1]
        definitions = []
        for line in (root / "line-item-chart.txt").read_text().splitlines():
            if line.strip() and not line.lstrip().startswith("#"):
                definitions.append(line)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "reversed.txt"
            path.write_text("\n".join(reversed(definitions)))
            chart = LineItemChart(path)
            self.assertEqual(self.resolve_rows(chart, [
                "投资收益", "银行业务", "投资收益", "非银行业务", "投资收益",
                "财务费用", "利息收入",
            ]), [None, None, 'is.TotalRevenue.11', None, 'is.InvestmentIncome', 'is.TotalCosts.FinancialExpenses', 'is.TotalCosts.FinancialExpenses.03'])


if __name__ == "__main__":
    unittest.main()
