from decimal import Decimal
from pathlib import Path
import tempfile
import unittest

from item_id_utils import canonical_item_id, item_id_child, item_id_parent, item_id_sort_key, stringify_item_ids
from line_item_chart import LineItemChart
from statement_digestion import parse_statement
from statement_models import Equation, ParsedStatement
from statement_validation import evaluate_equation
from statement_resolution_context import AccountingSections


class StringItemIdTests(unittest.TestCase):
    def test_custom_item_names_parse_in_all_statement_families(self):
        cases = (
            ("balance_sheet", "bs.自定义资产.长期-item", "专项资产（调整后）"),
            ("income_statement", "is.Profit before losses", "专项利润"),
            ("cash_flow_statement", "cf.Asset.特殊_现金流", "专项现金流"),
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "chart.txt"
            path.write_text("\n".join(f"{item_id}|{label}" for _, item_id, label in cases), encoding="utf-8")
            chart = LineItemChart(path)
            for statement, item_id, label in cases:
                with self.subTest(statement=statement):
                    self.assertEqual(chart.item_names(statement)[label].item_id, item_id)
                    markdown = f"| 项目 | 本期 | 上期 |\n| {label} | 12.50 | |"
                    state = parse_statement(markdown, chart, statement)
                    self.assertEqual(state.amounts, {item_id: Decimal("12.50")})
                    self.assertEqual(stringify_item_ids({"amounts": state.amounts}), {"amounts": state.amounts})

    def test_custom_id_hierarchy_and_legacy_ids(self):
        child = item_id_child("is.新项目", "Other adjustments-02")
        self.assertEqual(child, "is.新项目.Other adjustments-02")
        self.assertEqual(item_id_parent(child), "is.新项目")
        self.assertLess(item_id_sort_key("is.新项目"), item_id_sort_key(child))
        self.assertEqual(canonical_item_id("Asset.Current.01"), "bs.Asset.Current.01")

    def test_chart_accepts_named_statement_prefixed_ids(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "chart.txt"
            path.write_text(
                "is.TotalCosts.00.01|保留前导零\nbs.Asset.Current|流动资产\nbs.Asset.Current.01|货币资金\n"
                "bs.Liability.Current.ShortTermBorrowings|短期借款\nbs.Equity.ParentOwnersEquity.02.03|示例项目\n"
                "is.TotalRevenue.OperatingRevenue|营业收入\n"
            )
            chart = LineItemChart(path)
            self.assertEqual(chart.get_item_id("保留前导零"), "is.TotalCosts.00.01")
            self.assertEqual(chart.get_item_id("流动资产"), "bs.Asset.Current")
            self.assertEqual(chart.get_item_id("短期借款"), "bs.Liability.Current.ShortTermBorrowings")
            self.assertEqual(chart.get_item_id("示例项目"), "bs.Equity.ParentOwnersEquity.OtherEquity.ConvertibleBonds")
            self.assertEqual(chart.get_item_id("营业收入"), "is.TotalRevenue.OperatingRevenue")
            self.assertIsNone(chart.get("保留前导零", statement_type="balance_sheet"))
            self.assertTrue(all(isinstance(item_id, str) for item_id in chart._items_by_id))

    def test_all_statement_parsers_use_strings_and_numeric_amounts(self):
        chart = LineItemChart()
        for statement, label, expected in (
                ("balance_sheet", "货币资金", "bs.Asset.Current.01"),
                ("income_statement", "营业总收入", "is.TotalRevenue"),
                ("cash_flow_statement", "经营活动产生的现金流量净额", "cf.operating")):
            with self.subTest(statement=statement):
                state = parse_statement(f"| 项目 | 本期 | 上期 |\n| {label} | 12.50 | |", chart, statement)
                self.assertEqual(state.amounts, {expected: Decimal("12.50")})
                self.assertTrue(all(isinstance(key, str) for key in state.amounts))

    def test_hierarchy_and_equations_do_not_convert_ids_to_numbers(self):
        chart = LineItemChart()
        sections = AccountingSections(chart)
        sections.observe("bs.Asset.Current.01")
        self.assertEqual(sections.stack, ["bs", "Asset", "Current", "01"])
        state = ParsedStatement(amounts={"cf.operating": Decimal("3"), "cf.operating.Inflow": Decimal("5"), "cf.operating.Outflow": Decimal("2")})
        equation = Equation("net_cash_flow", "cf.operating", (("cf.operating.Inflow", 1), ("cf.operating.Outflow", -1)))
        check = evaluate_equation(equation, state, Decimal("0.01"), Decimal("0.00001"))
        self.assertTrue(check["passed"])
        self.assertEqual(check["item_id"], "cf.operating")
        self.assertEqual(check["terms"][1]["coefficient"], -1)

    def test_json_preserves_named_ids_and_numeric_amounts(self):
        report = {"checks": [{"item_id": 'cf.operating.Inflow', "children": ['cf.operating.Inflow.01', 'cf.operating.Inflow.02'],
                              "terms": [{"item_id": 'cf.operating.Inflow.02', "coefficient": -1, "amount": 10}],
                              "failed_item_ids": ['cf.operating.Inflow'],
                              "amounts": {'cf.operating.Inflow.01': 10}, "tolerance": 3}], "checked": 2}
        new = stringify_item_ids(report)
        self.assertEqual(new["checks"][0]["item_id"], "cf.operating.Inflow")
        self.assertEqual(new["checks"][0]["children"], ["cf.operating.Inflow.01", "cf.operating.Inflow.02"])
        self.assertEqual(new["checks"][0]["terms"], [{"item_id": "cf.operating.Inflow.02", "coefficient": -1, "amount": 10}])
        self.assertEqual(new["checks"][0]["amounts"], {"cf.operating.Inflow.01": 10})
        self.assertEqual(new["checked"], 2)
        self.assertEqual(report["checks"][0]["item_id"], 'cf.operating.Inflow')


if __name__ == "__main__":
    unittest.main()
