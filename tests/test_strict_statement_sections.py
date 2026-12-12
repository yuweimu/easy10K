import unittest
from unittest.mock import patch

from balance_sheet_item_resolver import BalanceSheetItemResolver
from line_item_chart import LineItemChart
from statement_item_resolver import StatementItemResolver


class StrictStatementSectionsTests(unittest.TestCase):
    def setUp(self):
        self.chart = LineItemChart()

    def test_unique_balance_sheet_detail_needs_parent_section(self):
        resolver = BalanceSheetItemResolver(self.chart)
        self.assertIsNone(resolver.resolve("货币资金"))
        resolver.update_sections("流动资产")
        self.assertEqual(resolver.resolve("货币资金").item_id, "bs.Asset.Current.01")
        resolver.update_sections("非流动资产")
        self.assertIsNone(resolver.resolve("货币资金"))

    def test_income_detail_cannot_open_its_own_parent(self):
        resolver = StatementItemResolver(self.chart, "income_statement")
        self.assertIsNone(resolver.resolve_item_id("营业成本"))
        self.assertEqual(resolver.resolve_item_id("营业总成本"), "is.TotalCosts")
        self.assertEqual(resolver.resolve_item_id("营业成本"), "is.TotalCosts.01")
        resolver.resolve_item_id("营业总收入")
        self.assertIsNone(resolver.resolve_item_id("营业成本"))

    def test_nested_income_detail_needs_immediate_parent(self):
        resolver = StatementItemResolver(self.chart, "income_statement")
        resolver.resolve_item_id("营业总成本")
        self.assertIsNone(resolver.resolve_item_id("利息费用"))
        self.assertEqual(resolver.resolve_item_id("财务费用"), "is.TotalCosts.25")
        self.assertEqual(resolver.resolve_item_id("利息费用"), "is.TotalCosts.25.01")

    def test_source_override_cannot_escape_active_section(self):
        with patch.dict("statement_item_resolver.SOURCE_INCOME_ROWS", {
            "report": {"测试收入": "is.TotalRevenue.01"},
        }):
            resolver = StatementItemResolver(self.chart, "income_statement", pdf_hash="report")
            resolver.resolve_item_id("营业总成本")
            self.assertIsNone(resolver.resolve_item_id("测试收入"))
            resolver.resolve_item_id("营业总收入")
            self.assertEqual(resolver.resolve_item_id("测试收入"), "is.TotalRevenue.01")

    def test_cash_flow_detail_cannot_cross_inflow_outflow_boundary(self):
        resolver = StatementItemResolver(self.chart, "cash_flow_statement")
        resolver.sections.observe("cf.operating.Inflow")
        self.assertEqual(resolver.resolve_item_id("销售商品、提供劳务收到的现金"),
                         "cf.operating.Inflow.01")
        resolver.sections.observe("cf.operating.Outflow")
        self.assertIsNone(resolver.resolve_item_id("销售商品、提供劳务收到的现金"))

    def test_income_sibling_leaves_nested_section(self):
        resolver = StatementItemResolver(self.chart, "income_statement")
        resolver.resolve_item_id("营业总成本")
        resolver.resolve_item_id("财务费用")
        resolver.resolve_item_id("利息费用")
        self.assertEqual(resolver.resolve_item_id("营业成本"), "is.TotalCosts.01")
        self.assertNotIn("is.TotalCosts.25", resolver.sections.stack)


if __name__ == "__main__":
    unittest.main()
