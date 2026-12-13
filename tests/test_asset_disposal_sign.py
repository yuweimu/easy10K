import unittest
from decimal import Decimal

from digest_is import accounting_equations
from statement_models import ParsedStatement
from statement_validation import evaluate_equation


class AssetDisposalSignTests(unittest.TestCase):
    def test_reported_operating_profit_resolves_both_disposal_presentations(self):
        for disposal, profit, expected_sign in (
            ("8525", "22084793", 1),
            ("8525", "22067743", -1),
            ("-8525", "22067743", 1),
        ):
            with self.subTest(disposal=disposal, profit=profit):
                amounts = {key: Decimal(value) for key, value in {
                    "is.TotalRevenue": "197795614", "is.TotalCosts": "-176388077",
                    "is.OtherIncome": "772764", "is.InvestmentIncome": "410154", "is.FairValueChangeGains": "-103703",
                    "is.CreditImpairmentLosses": "-221424", "is.AssetImpairmentLosses": "-189060",
                    "is.AssetDisposalGains": disposal, "is.OperatingProfit": profit,
                }.items()}
                state = ParsedStatement(amounts=amounts, signs={
                    "is.CreditImpairmentLosses": 1, "is.AssetImpairmentLosses": 1, "is.AssetDisposalGains": -1,
                })
                result = {"pdf_hash": "report", "issues": [], "checks": [],
                          "tolerance": {"absolute_statement_units": "0.00001",
                                        "relative": "0.00001"}}
                equation = next(eq for eq in accounting_equations(state, result)
                                if eq.name == "operating_profit")
                check = evaluate_equation(equation, state, Decimal("0.00001"), Decimal("0.00001"))
                self.assertEqual(check["coefficients"]["is.AssetDisposalGains"], expected_sign)
                self.assertTrue(check["passed"])
                self.assertEqual(check["difference"], "0")
                self.assertEqual(state.amounts["is.AssetDisposalGains"], Decimal(disposal))


if __name__ == "__main__":
    unittest.main()
