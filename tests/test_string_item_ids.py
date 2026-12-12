from decimal import Decimal
from pathlib import Path
import tempfile
import unittest

from item_ids import stringify_item_ids
from line_item_chart import LineItemChart
from statement_digestion import parse_statement
from statement_models import Equation, ParsedStatement
from statement_validation import evaluate_equation
from statement_resolution_context import AccountingSections


class StringItemIdTests(unittest.TestCase):
    def test_chart_preserves_identifier_spelling(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "chart.txt"
            path.write_text("001101|保留前导零\n1101|流动资产\n110101|货币资金\n")
            chart = LineItemChart(path)
            self.assertEqual(chart.get_item_id("保留前导零"), "001101")
            self.assertIsNone(chart.get("保留前导零", statement_type="balance_sheet"))
            self.assertTrue(all(isinstance(item_id, str) for item_id in chart._items_by_id))

    def test_all_statement_parsers_use_strings_and_numeric_amounts(self):
        chart = LineItemChart()
        for statement, label, expected in (
                ("balance_sheet", "货币资金", "110101"),
                ("income_statement", "营业总收入", "41"),
                ("cash_flow_statement", "经营活动产生的现金流量净额", "81")):
            with self.subTest(statement=statement):
                state = parse_statement(f"| 项目 | 本期 | 上期 |\n| {label} | 12.50 | |", chart, statement)
                self.assertEqual(state.amounts, {expected: Decimal("12.50")})
                self.assertTrue(all(isinstance(key, str) for key in state.amounts))

    def test_hierarchy_and_equations_do_not_convert_ids_to_numbers(self):
        chart = LineItemChart()
        sections = AccountingSections(chart)
        sections.observe("110101")
        self.assertEqual(sections.stack, ["11", "1101"])
        state = ParsedStatement(amounts={"81": Decimal("3"), "8101": Decimal("5"), "8102": Decimal("2")})
        equation = Equation("net_cash_flow", "81", (("8101", 1), ("8102", -1)))
        check = evaluate_equation(equation, state, Decimal("0.01"), Decimal("0.00001"))
        self.assertTrue(check["passed"])
        self.assertEqual(check["item_id"], "81")
        self.assertEqual(check["terms"][1]["coefficient"], -1)

    def test_historical_json_converts_only_identifier_fields(self):
        old = {"checks": [{"item_id": 81, "children": [8101, 8102],
                           "terms": [{"item_id": 8102, "coefficient": -1, "amount": 10}],
                           "failed_item_ids": [81], "tolerance": 3}], "checked": 2}
        new = stringify_item_ids(old)
        self.assertEqual(new["checks"][0]["item_id"], "81")
        self.assertEqual(new["checks"][0]["children"], ["8101", "8102"])
        self.assertEqual(new["checks"][0]["terms"], [{"item_id": "8102", "coefficient": -1, "amount": 10}])
        self.assertEqual(new["checked"], 2)
        self.assertEqual(old["checks"][0]["item_id"], 81)


if __name__ == "__main__":
    unittest.main()
