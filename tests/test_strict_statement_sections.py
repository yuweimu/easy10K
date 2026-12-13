import unittest
from unittest.mock import patch

from balance_sheet_item_resolver import BalanceSheetItemResolver
from line_item_chart import LineItemChart
from statement_item_resolver import StatementItemResolver


class LatestItemSectionTests(unittest.TestCase):
    def setUp(self):
        self.chart = LineItemChart()

    def test_balance_sheet_starts_at_statement_and_tracks_leaf(self):
        resolver = BalanceSheetItemResolver(self.chart)
        self.assertEqual(resolver.sections.stack, ["bs"])
        self.assertEqual(resolver.resolve("货币资金").item_id, "bs.Asset.Current.Cash")
        self.assertEqual(resolver.sections.stack, ["bs", "Asset", "Current", "01"])
        resolver.update_sections("非流动资产")
        self.assertEqual(resolver.resolve("货币资金").item_id, "bs.Asset.Current.Cash")

    def test_unique_income_detail_can_change_branch_without_heading(self):
        resolver = StatementItemResolver(self.chart, "income_statement")
        self.assertEqual(resolver.sections.stack, ["is"])
        self.assertEqual(resolver.resolve_item_id("营业成本"), "is.TotalCosts.CostOfRevenue")
        self.assertEqual(resolver.resolve_item_id("营业总成本"), "is.TotalCosts")
        self.assertEqual(resolver.resolve_item_id("营业成本"), "is.TotalCosts.CostOfRevenue")
        resolver.resolve_item_id("营业总收入")
        self.assertEqual(resolver.resolve_item_id("营业成本"), "is.TotalCosts.CostOfRevenue")

    def test_nested_income_detail_records_full_path(self):
        resolver = StatementItemResolver(self.chart, "income_statement")
        resolver.resolve_item_id("营业总成本")
        self.assertEqual(resolver.resolve_item_id("利息费用"), "is.TotalCosts.FinancialExpenses.01")
        self.assertEqual(resolver.resolve_item_id("财务费用"), "is.TotalCosts.FinancialExpenses")
        self.assertEqual(resolver.resolve_item_id("利息费用"), "is.TotalCosts.FinancialExpenses.01")
        self.assertEqual(resolver.sections.stack, ["is", "TotalCosts", "25", "01"])

    def test_caption_repair_also_records_latest_id(self):
        with patch.dict("statement_item_resolver.SOURCE_INCOME_ROWS", {
            "report": {"测试收入": "is.TotalRevenue.OperatingRevenue"},
        }):
            resolver = StatementItemResolver(self.chart, "income_statement", pdf_hash="report")
            resolver.resolve_item_id("营业总成本")
            self.assertEqual(resolver.resolve_item_id("测试收入"), "is.TotalRevenue.OperatingRevenue")
            self.assertEqual(resolver.sections.stack, ["is", "TotalRevenue", "01"])
            resolver.resolve_item_id("营业总收入")
            self.assertEqual(resolver.resolve_item_id("测试收入"), "is.TotalRevenue.OperatingRevenue")

    def test_unique_cash_flow_detail_can_change_branch(self):
        resolver = StatementItemResolver(self.chart, "cash_flow_statement")
        resolver.sections.observe("cf.operating.Inflow")
        self.assertEqual(resolver.resolve_item_id("销售商品、提供劳务收到的现金"),
                         "cf.operating.Inflow.01")
        resolver.sections.observe("cf.operating.Outflow")
        self.assertEqual(resolver.resolve_item_id("销售商品、提供劳务收到的现金"),
                         "cf.operating.Inflow.01")
        self.assertEqual(resolver.sections.stack, ["cf", "operating", "Inflow", "01"])

    def test_income_sibling_leaves_nested_section(self):
        resolver = StatementItemResolver(self.chart, "income_statement")
        resolver.resolve_item_id("营业总成本")
        resolver.resolve_item_id("财务费用")
        resolver.resolve_item_id("利息费用")
        self.assertEqual(resolver.resolve_item_id("营业成本"), "is.TotalCosts.CostOfRevenue")
        self.assertEqual(resolver.sections.stack, ["is", "TotalCosts", "01"])

    def test_interest_matches_nearest_latest_receivables_parent(self):
        resolver = BalanceSheetItemResolver(self.chart)
        self.assertEqual(resolver.resolve("应收款项").item_id, "bs.Asset.Current.Receivables")
        self.assertEqual(resolver.sections.stack, ["bs", "Asset", "Current", "34"])
        self.assertEqual(resolver.resolve("应收利息").item_id, "bs.Asset.Current.34.01")
        self.assertEqual(resolver.sections.stack, ["bs", "Asset", "Current", "34", "01"])

    def test_direct_sibling_beats_siblings_child(self):
        resolver = BalanceSheetItemResolver(self.chart)
        resolver.resolve("流动资产")
        self.assertEqual(resolver.resolve("衍生金融资产").item_id, "bs.Asset.Current.DerivativeFinancialAssets")
        self.assertEqual(resolver.resolve("应收票据").item_id, "bs.Asset.Current.NotesReceivable")
        self.assertEqual(resolver.sections.stack, ["bs", "Asset", "Current", "17"])

    def test_active_combined_receivables_prefers_its_child_over_sibling(self):
        resolver = BalanceSheetItemResolver(self.chart)
        resolver.sections.observe("bs.Asset.Current.TradeReceivables")
        self.assertEqual(resolver.resolve("应收票据").item_id, "bs.Asset.Current.TradeReceivables.NotesReceivable")
        self.assertEqual(resolver.resolve("应收账款").item_id, "bs.Asset.Current.TradeReceivables.AccountsReceivable")

    def test_prefix_ranking_and_ties_do_not_change_context(self):
        from line_item_chart import LineItem
        from statement_resolution_context import AccountingSections
        context = AccountingSections(self.chart, "bs")
        candidates = [LineItem("应收利息", item_id) for item_id in (
            "bs.Asset.Current.34.01", "bs.Asset.NonCurrent.34.01",
            "bs.Asset.Current.35.01",
        )]
        self.assertEqual(context.scope(candidates), candidates)
        context.observe("bs.Asset.Current.Receivables")
        self.assertEqual(context.scope(candidates), candidates[:1])
        context.observe("bs.Asset.Current.35.02")
        self.assertEqual(context.scope(candidates), candidates[2:])
        context.observe(None)
        context.observe("0")
        self.assertEqual(context.stack, ["bs", "Asset", "Current", "35", "02"])

    def test_ambiguous_name_does_not_select_an_arbitrary_branch(self):
        from line_item_chart import LineItem
        with patch.object(self.chart, "get_candidates", return_value=(
            LineItem("同名", "bs.Asset.Current.34.01"),
            LineItem("同名", "bs.Asset.NonCurrent.34.01"),
        )):
            resolver = BalanceSheetItemResolver(self.chart)
            self.assertIsNone(resolver.resolve("同名"))
            self.assertIsNotNone(resolver.last_ambiguity)
            self.assertEqual(resolver.sections.stack, ["bs"])
            resolver.sections.observe("bs.Asset.NonCurrent.ConstructionMaterials")
            self.assertEqual(resolver.resolve("同名").item_id, "bs.Asset.NonCurrent.34.01")

    def test_subtotal_does_not_infer_next_section(self):
        from statement_digestion import parse_statement
        resolver = BalanceSheetItemResolver(self.chart)
        resolver.resolve("流动资产合计")
        self.assertEqual(resolver.sections.stack, ["bs", "Asset", "Current"])
        cash = StatementItemResolver(self.chart, "cash_flow_statement")
        cash.resolve_item_id("经营活动现金流入小计")
        self.assertEqual(cash.sections.stack, ["cf", "operating", "Inflow"])
        # Exercise the policy as well: it must not infer Outflow after a subtotal.
        state = parse_statement(
            "| 项目 | 本期 | 上期 |\n| 经营活动现金流入小计 | 5 | |\n"
            "| 销售商品、提供劳务收到的现金 | 5 | |",
            self.chart, "cash_flow_statement",
        )
        self.assertIn("cf.operating.Inflow.01", state.amounts)


if __name__ == "__main__":
    unittest.main()
