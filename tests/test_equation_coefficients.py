from decimal import Decimal
import unittest

from digest_bs import _subtotal_equation
from digest_cf import accounting_equations as cash_equations
from digest_is import accounting_equations as income_equations
from shifted_amounts import _evaluate
from statement_models import Equation, ParsedStatement
from statement_validation import evaluate_equation


class CoefficientResolutionTests(unittest.TestCase):
    def check(self, equation, values):
        return evaluate_equation(equation, ParsedStatement(amounts=values),
                                 Decimal("0"), Decimal("0"))

    def test_operating_profit_counts_other_asset_impairment_once(self):
        top_level = "is.OtherAssetImpairmentLosses"
        cost_detail = "is.TotalCosts.OtherAssetImpairmentLosses"
        for item_id, total_costs, impairment in (
            (top_level, 30, 4), (top_level, -30, -4), (cost_detail, 34, 4),
        ):
            with self.subTest(item_id=item_id, impairment=impairment):
                values = {
                    "is.TotalRevenue": Decimal(100),
                    "is.TotalCosts": Decimal(total_costs),
                    item_id: Decimal(impairment),
                    "is.OperatingProfit": Decimal(66),
                }
                equations = income_equations(ParsedStatement(amounts=values), {"pdf_hash": "test", "issues": []})
                equation = next(equation for equation in equations if equation.name == "operating_profit")
                check = self.check(equation, values)
                self.assertTrue(check["passed"])
                self.assertNotIn(cost_detail, check["coefficients"])
                if item_id == top_level:
                    self.assertEqual(check["coefficients"][top_level], -1 if impairment > 0 else 1)
                else:
                    self.assertNotIn(top_level, check["coefficients"])

    def test_joint_changes_reconcile_without_changing_fixed_terms_or_amounts(self):
        equation = Equation("subtotal", "is.OperatingProfit", (("is.OtherIncome", 1), ("is.AssetImpairmentLosses", -1), ("is.AssetDisposalGains", -1)),
                            coefficient_options=(("is.AssetImpairmentLosses", (-1, 1)), ("is.AssetDisposalGains", (-1, 1))))
        values = {"is.OperatingProfit": Decimal(115), "is.OtherIncome": Decimal(100),
                  "is.AssetImpairmentLosses": Decimal(10), "is.AssetDisposalGains": Decimal(5)}
        original = values.copy()
        check = self.check(equation, values)
        self.assertTrue(check["passed"])
        self.assertEqual(check["coefficients"], {"is.OtherIncome": 1, "is.AssetImpairmentLosses": 1, "is.AssetDisposalGains": 1})
        self.assertEqual(values, original)
        self.assertEqual(check["coefficient_resolution"]["combinations_checked"], 4)
        self.assertTrue(_evaluate(equation, values, Decimal(0), Decimal(0)).passed)

    def test_closest_combination_still_fails_and_missing_required_terms_still_fail(self):
        equation = Equation("subtotal", "is.OperatingProfit", (("is.AssetDisposalGains", -1),), ("is.AssetDisposalGains",),
                            coefficient_options=(("is.AssetDisposalGains", (-1, 1)),))
        check = self.check(equation, {"is.OperatingProfit": Decimal(12), "is.AssetDisposalGains": Decimal(5)})
        self.assertFalse(check["passed"])
        self.assertEqual(check["difference"], "7")
        self.assertEqual(check["coefficient_resolution"]["passing_combinations"], 0)
        missing = self.check(equation, {"is.OperatingProfit": Decimal(0)})
        self.assertFalse(missing["passed"])
        self.assertEqual(missing["missing_item_ids"], ["is.AssetDisposalGains"])

    def test_multiple_reconciling_signs_preserve_preferences_and_report_ambiguity(self):
        equation = Equation("subtotal", "is.OperatingProfit", (("is.AssetImpairmentLosses", 1), ("is.AssetDisposalGains", -1)),
                            coefficient_options=(("is.AssetImpairmentLosses", (1, -1)), ("is.AssetDisposalGains", (-1, 1))))
        check = self.check(equation, {"is.OperatingProfit": Decimal(0), "is.AssetImpairmentLosses": Decimal(5), "is.AssetDisposalGains": Decimal(5)})
        self.assertTrue(check["passed"])
        self.assertEqual(check["coefficients"], {"is.AssetImpairmentLosses": 1, "is.AssetDisposalGains": -1})
        self.assertEqual(check["coefficient_resolution"]["passing_combinations"], 2)
        self.assertTrue(check["coefficient_resolution"]["ambiguous"])

    def test_cost_group_cannot_flip_individual_expenses_to_force_a_match(self):
        equation = Equation("subtotal", "is.OperatingProfit", (("is.TotalCosts.CostOfRevenue", -1), ("is.TotalCosts.InterestExpense", -1)),
                            coefficient_options=(("is.TotalCosts.CostOfRevenue", (-1, 1)),
                                                 ("is.TotalCosts.InterestExpense", (-1, 1))),
                            coefficient_groups=(("is.TotalCosts.CostOfRevenue", "is.TotalCosts.InterestExpense"),))
        check = self.check(equation, {"is.OperatingProfit": Decimal(6), "is.TotalCosts.CostOfRevenue": Decimal(10),
                                    "is.TotalCosts.InterestExpense": Decimal(4)})
        self.assertFalse(check["passed"])
        self.assertEqual(check["coefficient_resolution"]["combinations_checked"], 2)

    def test_parent_oci_uses_all_or_none_of_non_reclassifiable_detail(self):
        parent = "is.OCI.ParentOwners"
        non_reclassifiable = parent + ".NotClassify"
        benefit = non_reclassifiable + ".BenefitPlanRemeasurements"
        tax = non_reclassifiable + ".TaxEffects"
        for reported, passed, coefficient in (
            ("3119811.68", True, 0),
            ("-42704028.35", True, 1),
            ("-41880188.32", False, 1),  # Would pass if only the tax term were dropped.
        ):
            with self.subTest(reported=reported):
                state = ParsedStatement(amounts={
                    parent: Decimal(reported),
                    parent + ".WillClassify": Decimal("3119811.68"),
                    benefit: Decimal("-45000000.00"),
                    tax: Decimal("-823840.03"),
                })
                equations = income_equations(state, {"pdf_hash": "test", "issues": []})
                parent_check = next(eq for eq in equations if eq.target == parent)
                check = self.check(parent_check, state.amounts)
                self.assertEqual(check["passed"], passed)
                self.assertEqual(check["coefficients"][benefit], coefficient)
                self.assertEqual(check["coefficients"][tax], coefficient)
                child_check = next(eq for eq in equations if eq.target == non_reclassifiable)
                self.assertEqual(self.check(child_check, state.amounts)["children_sum"], "-45823840.03")

    def test_zero_terms_do_not_expand_the_search(self):
        equation = Equation("subtotal", "is.OperatingProfit", (("is.AssetDisposalGains", -1),),
                            coefficient_options=(("is.AssetDisposalGains", (-1, 1)),))
        check = self.check(equation, {"is.OperatingProfit": Decimal(0), "is.AssetDisposalGains": Decimal(0)})
        self.assertEqual(check["coefficients"]["is.AssetDisposalGains"], -1)
        self.assertEqual(check["coefficient_resolution"]["combinations_checked"], 1)

    def test_balance_sheet_treasury_stock_supports_both_presentations(self):
        equation = _subtotal_equation("bs.Equity.ParentOwnersEquity", ("bs.Equity.ParentOwnersEquity.ShareCapital", "bs.Equity.ParentOwnersEquity.TreasuryShares"))
        for treasury, sign in ((10, -1), (-10, 1)):
            with self.subTest(treasury=treasury):
                check = self.check(equation, {"bs.Equity.ParentOwnersEquity": Decimal(90),
                                             "bs.Equity.ParentOwnersEquity.ShareCapital": Decimal(100),
                                             "bs.Equity.ParentOwnersEquity.TreasuryShares": Decimal(treasury)})
                self.assertTrue(check["passed"])
                self.assertEqual(check["coefficients"]["bs.Equity.ParentOwnersEquity.TreasuryShares"], sign)

    def test_cash_flow_resolves_positive_and_negative_outflows(self):
        for parent in ("cf.operating", "cf.investing", "cf.financing"):
            for outflow in (Decimal(30), Decimal(-30)):
                for net in (Decimal(70), Decimal(130)):
                    with self.subTest(parent=parent, outflow=outflow, net=net):
                        values = {parent: net, parent + ".Inflow": Decimal(100),
                                  parent + ".Outflow": outflow}
                        equations = cash_equations(ParsedStatement(amounts=values), {"pdf_hash": "test"})
                        equation = next(eq for eq in equations if eq.name == "net_cash_flow")
                        self.assertTrue(self.check(equation, values)["passed"])

    def test_income_resolves_simultaneous_impairment_and_disposal_changes(self):
        state = ParsedStatement(amounts={"is.TotalRevenue": Decimal(100), "is.TotalCosts": Decimal(50),
                                         "is.AssetImpairmentLosses": Decimal(7), "is.AssetDisposalGains": Decimal(3), "is.OperatingProfit": Decimal(60)},
                                signs={"is.AssetImpairmentLosses": -1, "is.AssetDisposalGains": -1})
        result = {"pdf_hash": "test", "issues": [], "checks": []}
        equation = next(eq for eq in income_equations(state, result) if eq.name == "operating_profit")
        check = self.check(equation, state.amounts)
        self.assertTrue(check["passed"])
        self.assertEqual(check["coefficients"]["is.AssetImpairmentLosses"], 1)
        self.assertEqual(check["coefficients"]["is.AssetDisposalGains"], 1)


if __name__ == "__main__":
    unittest.main()
