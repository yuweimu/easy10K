from decimal import Decimal
import unittest

from balance_sheet_item_resolver import BalanceSheetItemResolver
from line_item_chart import LineItemChart
from statement_digestion import parse_statement
from statement_models import ParsedStatement
from statement_validation import check_required_items


class BalanceSheetReceivablesTests(unittest.TestCase):
    def setUp(self):
        self.chart = LineItemChart()
        self.resolver = BalanceSheetItemResolver(self.chart)

    def test_other_receivables_item_matches_chart_and_required_check(self):
        item_id, name = 'bs.Asset.Current.37', '其他应收款'
        self.assertEqual(self.chart._items_by_id[item_id].name, name)
        state = ParsedStatement(amounts={item_id: Decimal("1140133")})
        result = {"issues": [], "checks": []}
        check_required_items(result, state, "000333", (item_id,),
                             require_nonzero=True, chart=self.chart)
        self.assertEqual(result["issues"], [])
        self.assertTrue(result["checks"][0]["passed"])

    def test_required_item_errors_include_current_chart_name(self):
        for require_nonzero in (False, True):
            with self.subTest(require_nonzero=require_nonzero):
                state = ParsedStatement(amounts={'bs.Asset.Current.37': Decimal("1140133")})
                result = {"issues": [], "checks": []}
                check_required_items(result, state, "000333", ('bs.Asset.Current.ReinsuranceContractReserves',),
                                     require_nonzero=require_nonzero, chart=self.chart)
                prefix = ("Required items missing, empty, or zero: " if require_nonzero
                          else "Required items missing or blank: ")
                self.assertEqual(result["issues"], [prefix + "bs.Asset.Current.ReinsuranceContractReserves(应收分保合同准备金)"])
                self.assertEqual(result["checks"][0]["failed_item_ids"], ['bs.Asset.Current.ReinsuranceContractReserves'])

    def test_current_assets_use_standalone_receivables(self):
        self.resolver.update_sections("流动资产")
        for label, expected in (("应收票据", 'bs.Asset.Current.NotesReceivable'),
                                ("应收账款", 'bs.Asset.Current.AccountsReceivable')):
            with self.subTest(label=label):
                self.assertEqual(self.resolver.resolve(label).item_id, expected)
                self.assertIsNone(self.resolver.last_ambiguity)
        self.assertNotIn('bs.Asset.Current.TradeReceivables', self.resolver.sections.stack)

    def test_explicit_combined_parent_uses_details(self):
        self.resolver.update_sections("流动资产")
        self.resolver.resolve("应收票据及应收账款")
        for label, suffix in (("应收票据", 1), ("应收账款", 2)):
            with self.subTest(label=label):
                expected = 'bs.Asset.Current.TradeReceivables' + f"{suffix:02d}"
                self.assertEqual(self.resolver.resolve(label).item_id, expected)
                self.assertIsNone(self.resolver.last_ambiguity)

    def test_unambiguous_sibling_closes_combined_section(self):
        self.resolver.resolve("应收票据及应收账款")
        self.resolver.resolve("应收票据")
        self.resolver.resolve("预付款项")
        self.assertNotIn('bs.Asset.Current.TradeReceivables', self.resolver.sections.stack)
        self.assertEqual(self.resolver.resolve("应收票据").item_id, 'bs.Asset.Current.NotesReceivable')
        self.assertEqual(self.resolver.resolve("应收账款").item_id, 'bs.Asset.Current.AccountsReceivable')

    def test_missing_or_noncurrent_context_remains_ambiguous(self):
        for heading in (None, "非流动资产", "流动负债"):
            with self.subTest(heading=heading):
                resolver = BalanceSheetItemResolver(self.chart)
                if heading:
                    resolver.update_sections(heading)
                self.assertIsNone(resolver.resolve("应收票据"))
                self.assertIsNotNone(resolver.last_ambiguity)

    def test_parser_preserves_amounts_for_both_presentations(self):
        for combined in (False, True):
            with self.subTest(combined=combined):
                rows = ["| 项目 | 期末 | 期初 |", "| 流动资产： | | |"]
                if combined:
                    rows.append("| 应收票据及应收账款 | 50 | |")
                rows.extend(["| 应收票据 | 20 | |", "| 应收账款 | 30 | |"])
                state = parse_statement("\n".join(rows), self.chart, "balance_sheet")
                expected = ({'bs.Asset.Current.TradeReceivables': Decimal("50")} if combined else {})
                ids = (('bs.Asset.Current.TradeReceivables' + "01", 'bs.Asset.Current.TradeReceivables' + "02")
                       if combined else ('bs.Asset.Current.NotesReceivable', 'bs.Asset.Current.AccountsReceivable'))
                expected.update(zip(ids, (Decimal("20"), Decimal("30"))))
                self.assertEqual(state.amounts, expected)
                self.assertEqual(state.issues, [])
                self.assertEqual(state.unmapped_rows, [])


if __name__ == "__main__":
    unittest.main()
