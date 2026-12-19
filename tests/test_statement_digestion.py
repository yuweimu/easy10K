from contextlib import redirect_stderr, redirect_stdout
from decimal import Decimal
import io
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

import digest_is as income
import digest_cf as cash
from digest_bs import normalize_statement_label
from digest_cli import _print_failed_statement_markdown, _print_result, run_digest_cli, select_item_chart
from item_id_utils import item_id_child, item_id_sort_key
from line_item_chart import LineItemChart
from statement_digestion import parse_statement
from statement_serialization import serialize_statement_items


class StatementDigestionTests(unittest.TestCase):
    def setUp(self):
        self.chart = LineItemChart()
        self.income = {'is.TotalRevenue': "1000", 'is.TotalRevenue.OperatingRevenue': "900", 'is.TotalRevenue.03': "100", 'is.TotalCosts': "600", 'is.TotalCosts.CostOfRevenue': "500",
                       'is.TotalCosts.17': "50", 'is.TotalCosts.AdministrativeExpenses': "30", 'is.TotalCosts.FinancialExpenses': "20", 'is.TotalCosts.FinancialExpenses.01': "5", 'is.TotalCosts.FinancialExpenses.03': "3",
                       'is.OtherIncome': "10", 'is.InvestmentIncome': "5", 'is.FairValueChangeGains': "-2", 'is.CreditImpairmentLosses': "-3", 'is.OperatingProfit': "410", 'is.NonOperatingIncome': "2", 'is.NonOperatingExpenses': "12",
                       'is.TotalProfit': "400", 'is.IncomeTaxExpense': "100", 'is.NetProfit': "300", 'is.NetProfit.Continuity.ContinuingOperations': "300", 'is.NetProfit.Continuity.DiscontinuedOperations': "0",
                       'is.NetProfit.Ownership.ParentOwners': "280", 'is.NetProfit.Ownership.MinorityInterests': "20", 'is.OCI': "7", 'is.OCI.ParentOwners': "6", 'is.OCI.ParentOwners.NotClassify': "4",
                       'is.OCI.ParentOwners.NotClassify.BenefitPlanRemeasurements': "4", 'is.OCI.ParentOwners.WillClassify': "2", 'is.OCI.ParentOwners.WillClassify.ForeignCurrencyTranslation': "2", 'is.OCI.MinorityInterests': "1", 'is.TCI': "307",
                       'is.TCI.ParentOwners': "286", 'is.TCI.MinorityInterests': "21", 'is.EPS.Basic': "0.1256", 'is.EPS.Diluted': "0.1201"}
        self.cash = {'cf.operating.Inflow.01': "100", 'cf.operating.Inflow.ReverseRepos': "50", 'cf.operating.Inflow': "150", 'cf.operating.Outflow.PurchasesAndServices': "40", 'cf.operating.Outflow.19': "20",
                     'cf.operating.Outflow': "60", 'cf.operating': "90", 'cf.investing.Inflow.InvestmentRecoveries': "10", 'cf.investing.Inflow': "10", 'cf.investing.Outflow.InvestmentPayments': "20", 'cf.investing.Outflow': "20",
                     'cf.investing': "-10", 'cf.financing.Inflow.EquityContributions': "30", 'cf.financing.Inflow.EquityContributions.SubsidiaryMinority': "10", 'cf.financing.Inflow': "30", 'cf.financing.Outflow.03': "50",
                     'cf.financing.Outflow.03.01': "15", 'cf.financing.Outflow': "50", 'cf.financing': "-20", 'cf.84': "1", 'cf.CashEquivalentsNetIncrease': "61", 'cf.BeginingCashEquivalents': "100", 'cf.EndingCashEquivalents': "161"}

    def row(self, statement, values, *, notes=False, unit="元", labels=None):
        labels = labels or {}
        lines = [f"单位：{unit}", "| 项目 | 附注 | 本期 | 上期 |" if notes else "| 项目 | 本期 | 上期 |",
                 "| --- | --- | --- | --- |" if notes else "| --- | --- | --- |"]
        for item_id, amount in values.items():
            name = self.chart._items_by_id[item_id].name
            if item_id in ('is.InvestmentIncome', 'is.FairValueChangeGains', 'is.CreditImpairmentLosses', 'is.AssetImpairmentLosses'):
                name += "（损失以“-”号填列）"
            name = labels.get(item_id, name)
            cells = [name] + (["六、1"] if notes else []) + [amount, "99999"]
            lines.append("| " + " | ".join(cells) + " |")
        return {"pdf_hash": "a" * 32, "stock_code": "600519", "reporting_date": "2025-09-30",
                "pdf_creation_date": "created", statement: "\n".join(lines)}

    def check(self, module, statement, values, **kwargs):
        with redirect_stdout(io.StringIO()):
            return module.check_report(self.row(statement, values, **kwargs), self.chart)

    def test_shenhua_interim_separate_deposit_flows_reconcile(self):
        markdown = """单位：人民币百万元
| 项目 | 附注 | 本期 | 上期 |
| --- | --- | --- | --- |
| 收到已到期于金融机构的定期存款 | | 12,610 | 17,406 |
| 收回于金融机构的限制用途资金的净额 | | 1,880 | - |
| 存放于金融机构的定期存款 | | (7,883) | (26,235) |
| 存放于金融机构的限制用途资金的净额 | | - | (2,784) |
"""
        state = parse_statement(
            markdown, self.chart, "cash_flow_statement",
            pdf_hash="3973ff210ca6ac009b3df710f5b89afd",
        )
        self.assertEqual(state.issues, [])
        self.assertEqual(state.unmapped_rows, [])
        self.assertEqual(state.amounts['cf.investing.Inflow.09'], Decimal("14490"))
        self.assertEqual(state.amounts['cf.investing.Outflow.DepositsAndOtherPayments'], Decimal("-7883"))
        # A different source must not acquire this report-specific alias.
        other = parse_statement(markdown, self.chart, "cash_flow_statement", pdf_hash="other")
        self.assertNotEqual(other.amounts.get('cf.investing.Inflow.09'), Decimal("14490"))

    def test_income_all_equations_and_duplicate_interest_context(self):
        for notes in (False, True):
            result = self.check(income, "income_statement", self.income, notes=notes,
                                labels={'is.TotalRevenue.OperatingRevenue': "其中：营业收入", 'is.TotalCosts.FinancialExpenses.01': "其中：利息费用", 'is.TotalCosts.FinancialExpenses.03': "利息收入"})
            self.assertTrue(result["passed"], result["issues"])
            self.assertEqual(result["unmapped_rows"], [])
            items = {item["item_id"]: item for item in result["items"]}
            self.assertEqual(items['is.TotalRevenue.03']["statement_amount"], "100")
            self.assertEqual(items['is.TotalCosts.FinancialExpenses.03']["statement_amount"], "3")
            self.assertFalse(any(check.get("item_id") in ('is.TotalCosts.FinancialExpenses', 'is.InvestmentIncome', 'is.EPS') for check in result["checks"]))
            self.assertTrue(all(check["passed"] for check in result["checks"]))

    def test_leading_financial_asset_marker_is_ignored(self):
        for label in ("☆交易性金融资产", "☆其他债权投资", "☆债权投资", "☆其他非流动金融资产"):
            with self.subTest(label=label):
                self.assertEqual(normalize_statement_label(label), label[1:])

    def test_eps_labels_with_slash_variants_map_to_per_share_items(self):
        for slash in ("/", "／", "╱"):
            with self.subTest(slash=slash):
                markdown = "\n".join((
                    "| 项目 | 附注 | 本期 | 上期 |",
                    "| --- | --- | --- | --- |",
                    f"| （一）基本每股收益（元{slash}股） | | 0.68 | 0.50 |",
                    f"| （二）稀释每股收益（元{slash}股） | | 0.64 | 0.48 |",
                ))
                state = parse_statement(markdown, self.chart, "income_statement")
                self.assertEqual(state.amounts['is.EPS.Basic'], Decimal("0.68"))
                self.assertEqual(state.amounts['is.EPS.Diluted'], Decimal("0.64"))
                self.assertEqual(state.unmapped_rows, [])

    def test_other_comprehensive_income_legacy_labels_are_mapped(self):
        markdown = "\n".join((
            "| 项目 | 本期 | 上期 |",
            "| --- | --- | --- |",
            "| （一）以后不能重分类进损益的 其他综合收益 | 1 |  |",
            "| 2.权益法下在被投资单位不 能重分类进损益的其他综合收益中 享有的份额 | 2 |  |",
        ))
        state = parse_statement(markdown, self.chart, "income_statement")
        self.assertEqual(state.amounts['is.OCI.ParentOwners.NotClassify'], Decimal("1"))
        self.assertEqual(state.amounts['is.OCI.ParentOwners.NotClassify.EquityMethodIncome'], Decimal("2"))
        self.assertEqual(state.unmapped_rows, [])

    def test_banking_operating_profit_before_impairment_is_a_distinct_subtotal(self):
        chart = select_item_chart("000001")
        markdown = "\n".join((
            "| 项目 | 本期 | 上期 |",
            "| 三、减值损失前营业利润 | 100 | 95 |",
            "| 四、营业利润 | 85 | 80 |",
        ))
        state = parse_statement(markdown, chart, "income_statement", stock_code="000001")
        self.assertEqual(state.unmapped_rows, [])
        self.assertEqual(state.amounts, {
            "is.OperatingProfitBIL": Decimal("100"),
            "is.OperatingProfit": Decimal("85"),
        })
        self.assertLess(item_id_sort_key("is.OperatingProfitBIL"), item_id_sort_key("is.OperatingProfit"))

    def test_unmapped_bank_fair_value_row_is_not_ignored_as_an_oci_suffix(self):
        chart = select_item_chart("601229")
        label = "公允价值变动净损益"
        item_id = "is.TotalRevenue.FairValueChangeGains"
        markdown = "\n".join((
            "| 项目 | 附注 | 本期 | 上期 |",
            "| 营业收入 | | 26,247,066 | 0 |",
            f"| {label} | 五(39) | 4,718 | 2,765,751 |",
            f"| {label} | | | |",
        ))
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "banking.txt"
            source.write_text(chart.source_path.read_text(encoding="utf-8").replace(
                f"{item_id}|{label}\n", ""), encoding="utf-8")
            state = parse_statement(markdown, LineItemChart(source), "income_statement", stock_code="601229")
        self.assertEqual(state.unmapped_rows, [{"line": 3, "original_label": label, "label": label}])
        state = parse_statement(markdown, chart, "income_statement", stock_code="601229")
        self.assertEqual(state.unmapped_rows, [])
        self.assertEqual(state.amounts[item_id], Decimal("4718"))

    def test_industry_statements_parse_and_serialize_default_only_labels(self):
        for stock_code in ("601318", "601229", "600030"):
            chart = select_item_chart(stock_code)
            primary = LineItemChart(chart.source_path)
            for statement, label, item_id in (
                ("balance_sheet", "存货", "bs.Asset.Current.Inventories"),
                ("cash_flow_statement", "销售商品、提供劳务收到的现金", "cf.operating.Inflow.01"),
            ):
                with self.subTest(stock_code=stock_code, statement=statement):
                    self.assertIsNone(primary.get(label, statement_type=statement))
                    markdown = f"| 项目 | 本期 | 上期 |\n| --- | --- | --- |\n| {label} | 12 | 10 |"
                    state = parse_statement(markdown, chart, statement, stock_code=stock_code)
                    self.assertEqual(state.unmapped_rows, [])
                    self.assertEqual(state.amounts[item_id], Decimal("12"))
                    items = serialize_statement_items(state, chart, statement, Decimal("1"))
                    self.assertEqual(items[0]["matched_name"], label)

    def test_nonreclassifiable_oci_tax_effect_uses_its_section_context(self):
        markdown = "\n".join((
            "| 项目 | 本期 | 上期 |",
            "| --- | --- | --- |",
            "| 所得税影响 | -9 | |",
            "| （一）不能重分类进损益的其他综合收益 | 8 | |",
            "| 其他权益工具投资公允价值变动 | 10 | |",
            "| 5.所得税影响 | -2 | |",
            "| （二）将重分类进损益的其他综合收益 | 20 | |",
            "| 所得税影响 | -5 | |",
        ))
        state = parse_statement(markdown, self.chart, "income_statement")
        self.assertEqual(state.amounts['is.OCI.ParentOwners.NotClassify.TaxEffects'], Decimal("-2"))
        self.assertEqual(state.issues, [])
        self.assertEqual([row["label"] for row in state.unmapped_rows],
                         ["所得税影响", "所得税影响"])
        self.assertEqual(self.chart._items_by_id['is.OCI.ParentOwners.NotClassify.TaxEffects'].name, "所得税影响")

    def test_oci_tax_effect_context_ends_at_another_section(self):
        for boundary in ('is.OCI.ParentOwners.WillClassify', 'is.OCI.MinorityInterests', 'is.TCI', 'is.IncomeTaxExpense', 'is.EPS.Basic'):
            for label in ("所得税影响", "所得税影响额"):
                with self.subTest(boundary=boundary, label=label):
                    markdown = "\n".join((
                        "| 项目 | 本期 | 上期 |",
                        "| --- | --- | --- |",
                        "| 不能重分类进损益的其他综合收益 | 8 | |",
                        f"| {self.chart._items_by_id[boundary].name} | 1 | |",
                        f"| {label} | -2 | |",
                    ))
                    state = parse_statement(markdown, self.chart, "income_statement")
                    self.assertNotIn('is.OCI.ParentOwners.NotClassify.TaxEffects', state.amounts)
                    self.assertEqual([row["label"] for row in state.unmapped_rows], [label])

    def test_oci_tax_effect_is_included_in_its_subtotal(self):
        values = {}
        for item_id, amount in self.income.items():
            values[item_id] = "5" if item_id == 'is.OCI.ParentOwners.NotClassify.BenefitPlanRemeasurements' else amount
            if item_id == 'is.OCI.ParentOwners.NotClassify.BenefitPlanRemeasurements':
                values['is.OCI.ParentOwners.NotClassify.TaxEffects'] = "-1"
        result = self.check(income, "income_statement", values)
        self.assertTrue(result["passed"], result["issues"])
        subtotal = next(check for check in result["checks"]
                        if check["check"] == "children_sum" and check["item_id"] == 'is.OCI.ParentOwners.NotClassify')
        self.assertIn('is.OCI.ParentOwners.NotClassify.TaxEffects', subtotal["children"])
        self.assertEqual(subtotal["children_sum"], "4")

    def test_income_each_required_total_and_tax_dependency(self):
        for item_id in (*income.REQUIRED_IDS, 'is.IncomeTaxExpense'):
            with self.subTest(item_id=item_id):
                result = self.check(income, "income_statement", {key: value for key, value in self.income.items() if key != item_id})
                self.assertFalse(result["passed"])

    def test_oci_credit_impairments_are_separate_components(self):
        for debt_impairment in ("0", "2"):
            for label in ("8.应收款项融资信用减值准备", "应收款项融资信用减值准备金"):
                for notes in (False, True):
                    with self.subTest(debt_impairment=debt_impairment, label=label, notes=notes):
                        values = {**self.income, 'is.OCI.ParentOwners.WillClassify.CreditLossAllowanceFVOCI': debt_impairment, 'is.OCI.ParentOwners.WillClassify.ReceivablesFinancingCreditLosses': "3",
                                  'is.OCI.ParentOwners.WillClassify.ForeignCurrencyTranslation': str(-1 - Decimal(debt_impairment))}
                        result = self.check(income, "income_statement", values, notes=notes,
                                            labels={'is.OCI.ParentOwners.WillClassify.ReceivablesFinancingCreditLosses': label})
                        self.assertTrue(result["passed"], result["issues"])
                        self.assertEqual(result["unmapped_rows"], [])
                        items = {item["item_id"]: item for item in result["items"]}
                        self.assertEqual(items['is.OCI.ParentOwners.WillClassify.CreditLossAllowanceFVOCI']["statement_amount"], debt_impairment)
                        self.assertEqual(items['is.OCI.ParentOwners.WillClassify.ReceivablesFinancingCreditLosses']["statement_amount"], "3")
                        subtotal = next(check for check in result["checks"]
                                        if check["check"] == "children_sum"
                                        and check["item_id"] == 'is.OCI.ParentOwners.WillClassify')
                        self.assertIn('is.OCI.ParentOwners.WillClassify.CreditLossAllowanceFVOCI', subtotal["children"])
                        self.assertIn('is.OCI.ParentOwners.WillClassify.ReceivablesFinancingCreditLosses', subtotal["children"])
                        self.assertEqual(subtotal["children_sum"], "2")

    def test_income_legacy_business_tax_label_maps_to_tax_surcharges(self):
        markdown = "\n".join((
            "| 项目 | 本期 | 上期 |",
            "| --- | --- | --- |",
            "| 二、营业总成本 | 600 |  |",
            "| 其中：营业成本 | 500 |  |",
            "| 营业税金及附加 | 50 |  |",
            "| 销售费用 | 30 |  |",
            "| 管理费用 | 20 |  |",
        ))
        state = parse_statement(markdown, self.chart, "income_statement")
        self.assertEqual(state.amounts['is.TotalCosts.17'], Decimal("50"))
        self.assertEqual(state.unmapped_rows, [])

    def test_no_total_revenue_or_total_cost_row_uses_details_without_double_counting(self):
        values = {key: value for key, value in self.income.items() if key not in ('is.TotalRevenue', 'is.TotalCosts', 'is.TotalRevenue.03')}
        values['is.TotalRevenue.OperatingRevenue'] = "1000"
        result = self.check(income, "income_statement", values)
        self.assertTrue(result["passed"], result["issues"])

    def test_eps_never_scaled_with_statement_currency_unit(self):
        result = self.check(income, "income_statement", self.income, unit="万元")
        self.assertTrue(result["passed"], result["issues"])
        items = {item["item_id"]: item for item in result["items"]}
        self.assertEqual(items['is.TotalRevenue']["amount"], "10000000")
        self.assertEqual(items['is.EPS.Basic']["amount"], "0.1256")
        self.assertEqual(items['is.EPS.Basic']["amount_unit"], "元/股")

    def test_profit_losses_and_zero_profit_are_valid(self):
        for profit in ("-100", "0"):
            values = {'is.TotalRevenue': "100", 'is.TotalRevenue.OperatingRevenue': "100", 'is.TotalCosts': str(100 - Decimal(profit)),
                      'is.TotalCosts.CostOfRevenue': str(100 - Decimal(profit)), 'is.OperatingProfit': profit, 'is.TotalProfit': profit, 'is.IncomeTaxExpense': "0", 'is.NetProfit': profit}
            result = self.check(income, "income_statement", values)
            self.assertTrue(result["passed"], result["issues"])

    def test_loss_sign_conventions_and_refunds(self):
        values = {'is.TotalRevenue': "100", 'is.TotalRevenue.OperatingRevenue': "100", 'is.TotalCosts': "50", 'is.TotalCosts.CostOfRevenue': "50", 'is.CreditImpairmentLosses': "3", 'is.OperatingProfit': "47", 'is.TotalProfit': "47", 'is.IncomeTaxExpense': "-2", 'is.NetProfit': "49"}
        result = self.check(income, "income_statement", values, labels={'is.CreditImpairmentLosses': "减：信用减值损失"})
        self.assertTrue(result["passed"], result["issues"])
        cost_check = next(check for check in result["checks"]
                          if check["check"] == "children_sum" and check["item_id"] == 'is.TotalCosts')
        self.assertNotIn('is.CreditImpairmentLosses', cost_check["children"])
        result = self.check(income, "income_statement", values,
                            labels={'is.CreditImpairmentLosses': "信用减值损失（损失以“-”号填列）"})
        self.assertTrue(result["passed"], result["issues"])
        values.update({'is.CreditImpairmentLosses': "-3"})
        result = self.check(income, "income_statement", values)
        self.assertTrue(result["passed"], result["issues"])

    def test_net_profit_classifications_are_separate_equations(self):
        result = self.check(income, "income_statement", self.income)
        checks = {check["check"]: check for check in result["checks"]}
        self.assertEqual(checks["net_profit_by_operations"]["children_sum"], "300")
        self.assertEqual(checks["net_profit_by_ownership"]["children_sum"], "300")
        result = self.check(income, "income_statement", {**self.income, 'is.NetProfit.Ownership.MinorityInterests': "21"})
        self.assertFalse(result["passed"])

    def test_net_profit_with_superscript_footnote_reconciles(self):
        result = self.check(income, "income_statement",
                            {**self.income, 'is.NetProfit': "300<sup>1</sup>"})
        self.assertTrue(result["passed"], result["issues"])
        check = next(check for check in result["checks"] if check["check"] == "comprehensive_income")
        self.assertEqual(check["children_sum"], "307")

    def test_minority_interest_disclosure_can_exceed_parent_without_double_counting(self):
        parent = 'cf.financing.Inflow.EquityContributions'
        child = 'cf.financing.Inflow.EquityContributions.SubsidiaryMinority'
        values = {
            'cf.operating.Inflow': "0", 'cf.operating.Outflow': "0", 'cf.operating': "0",
            'cf.investing.Inflow': "0", 'cf.investing.Outflow': "0", 'cf.investing': "0",
            'cf.financing.Inflow': "100",
            parent: "100", child: "200", 'cf.financing': "100",
            'cf.CashEquivalentsNetIncrease': "100", 'cf.BeginingCashEquivalents': "50",
            'cf.EndingCashEquivalents': "150",
        }
        for notes in (False, True):
            with self.subTest(notes=notes):
                result = self.check(cash, "cash_flow_statement", values, notes=notes)
                self.assertTrue(result["passed"], result["issues"])
                inflows = next(check for check in result["checks"]
                               if check.get("item_id") == 'cf.financing.Inflow')
                self.assertEqual(inflows["children"], [parent])
                self.assertEqual(inflows["children_sum"], "100")
                items = {item["item_id"]: item for item in result["items"]}
                self.assertEqual(items[child]["statement_amount"], "200")

    def test_joint_venture_disposal_receipts_reconcile_investing_cash_flows(self):
        label = "处置合营或联营企业收到的现金"
        values = {**self.cash, 'cf.investing.Inflow.07': "5", 'cf.investing.Inflow': "15", 'cf.investing': "-5", 'cf.CashEquivalentsNetIncrease': "66", 'cf.EndingCashEquivalents': "166"}
        for notes in (False, True):
            with self.subTest(notes=notes):
                result = self.check(cash, "cash_flow_statement", values, notes=notes,
                                    labels={'cf.investing.Inflow.07': label})
                self.assertTrue(result["passed"], result["issues"])
                self.assertEqual(result["unmapped_rows"], [])
                subtotal = next(check for check in result["checks"]
                                if check["check"] == "children_sum" and check["item_id"] == 'cf.investing.Inflow')
                self.assertIn('cf.investing.Inflow.07', subtotal["children"])
                self.assertEqual(subtotal["children_sum"], "15")

    def test_joint_venture_and_subsidiary_disposal_receipts_are_combined(self):
        joint_venture_label = "处置合营或联营企业收到的现金"
        subsidiary_label = self.chart._items_by_id['cf.investing.Inflow.07'].name
        for subsidiary_amount in ("5", "10"):
            for joint_venture_first in (False, True):
                with self.subTest(subsidiary_amount=subsidiary_amount,
                                  joint_venture_first=joint_venture_first):
                    receipts = [(subsidiary_label, subsidiary_amount), (joint_venture_label, "5")]
                    if joint_venture_first:
                        receipts.reverse()
                    total = Decimal(subsidiary_amount) + Decimal("5")
                    markdown = "\n".join((
                        "| 项目 | 本期 | 上期 |",
                        "| --- | --- | --- |",
                        *(f"| {label} | {amount} | |" for label, amount in receipts),
                        f"| 投资活动现金流入小计 | {total} | |",
                    ))
                    state = parse_statement(markdown, self.chart, "cash_flow_statement")
                    self.assertEqual(state.issues, [])
                    self.assertEqual(state.unmapped_rows, [])
                    self.assertEqual(state.amounts['cf.investing.Inflow.07'], total)
                    self.assertEqual(state.amounts['cf.investing.Inflow'], total)

    def test_other_equity_instrument_cash_flows_and_included_interest(self):
        values = {**self.cash, 'cf.financing.Inflow.08': "19", 'cf.financing.Inflow': "49", 'cf.financing.Outflow.03.03': "4",
                  'cf.financing.Outflow.12': "20", 'cf.financing.Outflow': "70", 'cf.financing': "-21", 'cf.CashEquivalentsNetIncrease': "60", 'cf.EndingCashEquivalents': "160"}
        for labels in ({}, {'cf.financing.Outflow.03.03': "支付的其他权益工具利息", 'cf.financing.Outflow.12': "赎回永续债支付的现金"}):
            for notes in (False, True):
                with self.subTest(labels=labels, notes=notes):
                    result = self.check(cash, "cash_flow_statement", values,
                                        notes=notes, labels=labels)
                    self.assertTrue(result["passed"], result["issues"])
                    self.assertEqual(result["unmapped_rows"], [])
                    subtotals = {check["item_id"]: check for check in result["checks"]
                                 if check["check"] == "children_sum"}
                    self.assertIn('cf.financing.Inflow.08', subtotals['cf.financing.Inflow']["children"])
                    self.assertEqual(subtotals['cf.financing.Inflow']["children_sum"], "49")
                    self.assertIn('cf.financing.Outflow.12', subtotals['cf.financing.Outflow']["children"])
                    self.assertNotIn('cf.financing.Outflow.03.03', subtotals['cf.financing.Outflow']["children"])
                    self.assertEqual(subtotals['cf.financing.Outflow']["children_sum"], "70")
                    items = {item["item_id"]: item for item in result["items"]}
                    self.assertEqual(items['cf.financing.Outflow.03.03']["statement_amount"], "4")

    def test_failed_included_detail_highlights_both_cash_flow_rows(self):
        parent = 'cf.financing.Inflow.EquityContributions'
        child = 'cf.financing.Inflow.EquityContributions.SubsidiaryMinority'
        statement = "cash_flow_statement"
        values = {parent: "100", child: "200"}
        row = self.row(statement, values)
        result = {
            "passed": False,
            "checks": [{"check": "included_detail", "item_id": child,
                        "parent_id": parent, "passed": False}],
            "items": [{"item_id": item_id, "original_name": self.chart._items_by_id[item_id].name,
                       "statement_amount": amount} for item_id, amount in values.items()],
        }
        with redirect_stdout(io.StringIO()) as output:
            _print_failed_statement_markdown(statement, row, result, self.chart)
        lines = output.getvalue().splitlines()
        self.assertTrue(lines[1].startswith("\033[90m  1\033[0m "))
        lines = [re.sub(r"^\x1b\[90m *\d+\x1b\[0m ", "", line) for line in lines]
        highlighted_rows = [line.removeprefix("\033[91m").removesuffix("\033[0m").strip()
                            for line in lines if line.startswith("\033[91m")]
        self.assertEqual(highlighted_rows, [
            f"{source} ({self.chart.source_path.stem}.{item_id})"
            for source, item_id in zip(row[statement].splitlines()[-2:], values)
        ])

    def test_failed_result_colors_only_top_level_issues_in_terminal(self):
        row = {"pdf_hash": "a" * 32}
        report = {**row, "passed": False, "issues": ['含有 "issues" 的问题'],
                  "checks": [{"issues": ["not highlighted"]}]}
        for is_terminal in (True, False):
            with self.subTest(is_terminal=is_terminal), redirect_stderr(io.StringIO()):
                output = io.StringIO()
                with redirect_stdout(output), patch.object(output, "isatty", return_value=is_terminal):
                    _print_result("cash_flow_statement", row, {**report, "items": []})
                rendered = output.getvalue()
                if is_terminal:
                    issues = json.dumps(report["issues"], ensure_ascii=False)
                    self.assertIn(f'\033[91m"issues": {issues}\033[0m', rendered)
                    self.assertEqual(rendered.count("\033[91m"), 1)
                    rendered = rendered.replace("\033[91m", "").replace("\033[0m", "")
                self.assertEqual(json.loads(rendered), report)

    def test_rows_with_wrong_table_width_are_reported(self):
        markdown = "\n".join((
            "| 项目 | 本期 | 上期 |",
            "| 营业总收入 | 100 | 100 |",
            "| 营业收入 | 100 |",
        ))
        state = parse_statement(markdown, self.chart, "income_statement")
        self.assertTrue(any("expected 3 table columns, got 2" in issue
                            for issue in state.issues))
        with redirect_stdout(io.StringIO()) as output:
            _print_failed_statement_markdown(
                "income_statement", {"income_statement": markdown},
                {"passed": False, "issues": state.issues}, self.chart,
            )
        self.assertIn("\033[90m  3\033[0m \033[91m", output.getvalue())
        self.assertIn("| 营业收入 | 100 | (line-item-chart.is.TotalRevenue.OperatingRevenue)\033[0m",
                      output.getvalue())

    def test_comprehensive_income_ownership_mismatches_warn_for_any_report(self):
        values = {
            'is.TotalRevenue': "200000000",
            'is.TotalCosts': "51593985.63",
            'is.OperatingProfit': "148406014.37",
            'is.TotalProfit': "148406014.37",
            'is.IncomeTaxExpense': "0",
            'is.NetProfit': "148406014.37",
            'is.NetProfit.Ownership.ParentOwners': "145774046.76",
            'is.NetProfit.Ownership.MinorityInterests': "2631967.61",
            'is.OCI': "-25726288.88",
            'is.OCI.ParentOwners': "-22314982.98",
            'is.OCI.MinorityInterests': "-3411305.90",
            'is.TCI': "122679725.49",
            'is.TCI.ParentOwners': "123343672.53",
            'is.TCI.MinorityInterests': "-663947.04",
        }
        row = self.row("income_statement", values)
        for pdf_hash in ("d1e4f475b27b3881d81fcd1ca081b075", "b" * 32):
            with self.subTest(pdf_hash=pdf_hash), redirect_stdout(io.StringIO()) as output:
                result = income.check_report({**row, "pdf_hash": pdf_hash}, self.chart)
                self.assertTrue(result["passed"], result["issues"])
                self.assertEqual(len(result["warnings"]), 2)
                self.assertEqual(output.getvalue().count(": WARNING)"), 2)
                self.assertTrue(any(check["check"] == "comprehensive_income" and check["passed"]
                                    for check in result["checks"]))
                self.assertEqual({check["item_id"] for check in result["checks"]
                                  if check.get("warning") and not check["passed"]},
                                 {'is.TCI.ParentOwners', 'is.TCI.MinorityInterests'})
                items = {item["item_id"]: item for item in result["items"]}
                self.assertEqual(items['is.TCI.ParentOwners']["statement_amount"], "123343672.53")
                self.assertEqual(items['is.TCI.MinorityInterests']["statement_amount"], "-663947.04")

        values['is.TCI'] = "122680000"
        values['is.TCI.MinorityInterests'] = "-663672.53"
        result = self.check(income, "income_statement", values)
        self.assertFalse(result["passed"])
        self.assertTrue(any(check["check"] == "comprehensive_income" and not check["passed"]
                            and not check.get("warning") for check in result["checks"]))

    def test_blank_minority_comprehensive_total_is_derived_from_minority_profit(self):
        values = {key: value for key, value in self.income.items()
                  if not str(key).startswith(("is.NetProfit", "is.OCI", "is.TCI"))}
        values.update({'is.OperatingProfit': "369611314.60", 'is.TotalProfit': "369611314.60", 'is.IncomeTaxExpense': "0",
                       'is.NetProfit': "369611314.60", 'is.NetProfit.Ownership.ParentOwners': "370592915.28",
                       'is.NetProfit.Ownership.MinorityInterests': "-981600.68", 'is.OCI': "0", 'is.TCI.ParentOwners': "370592915.28",
                       'is.TCI': "369611314.60"})
        result = self.check(income, "income_statement", values)
        check = next(check for check in result["checks"]
                     if check.get("item_id") == 'is.TCI.MinorityInterests')
        self.assertTrue(check["passed"])
        self.assertEqual(check["derived_item_ids"], ['is.TCI.MinorityInterests'])
        self.assertNotIn("amount", check)
        self.assertNotIn('is.TCI.MinorityInterests', {item["item_id"] for item in result["items"]})

    def test_blank_ownership_profit_does_not_crash_comprehensive_repair(self):
        values = {**self.income, 'is.NetProfit.Ownership.MinorityInterests': "", 'is.TCI.MinorityInterests': ""}
        result = self.check(income, "income_statement", values)
        self.assertFalse(result["passed"])
        self.assertFalse(any("Unable to check report" in issue for issue in result["issues"]))

    def test_negative_financial_sector_cash_components_are_valid(self):
        result = self.check(cash, "cash_flow_statement", {**self.cash, 'cf.operating.Inflow.CustomerAndInterbankDeposits': "-5", 'cf.operating.Inflow.ReverseRepos': "55"})
        self.assertTrue(result["passed"], result["issues"])

    def test_blank_financing_activity_and_zero_net_cash_are_valid(self):
        values = {key: ("" if str(key).startswith("cf.financing") else value) for key, value in self.cash.items()}
        values.update({'cf.CashEquivalentsNetIncrease': "81", 'cf.EndingCashEquivalents': "181"})
        result = self.check(cash, "cash_flow_statement", values)
        self.assertTrue(result["passed"], result["issues"])

    def test_cash_each_required_item_is_required_and_closing_cash_nonnegative(self):
        for item_id in cash.REQUIRED_IDS:
            with self.subTest(item_id=item_id):
                values = {key: value for key, value in self.cash.items() if key != item_id}
                self.assertFalse(self.check(cash, "cash_flow_statement", values)["passed"])
        result = self.check(cash, "cash_flow_statement", {**self.cash, 'cf.EndingCashEquivalents': "-1"})
        self.assertTrue(any("cannot be negative" in issue for issue in result["issues"]))

    def test_fx_and_cash_roll_forward_are_checked(self):
        for item_id in ('cf.84', 'cf.CashEquivalentsNetIncrease', 'cf.BeginingCashEquivalents', 'cf.EndingCashEquivalents', 'cf.operating.Inflow', 'cf.investing.Outflow'):
            with self.subTest(item_id=item_id):
                result = self.check(cash, "cash_flow_statement", {**self.cash, item_id: str(Decimal(self.cash[item_id]) + 5)})
                self.assertFalse(result["passed"])

    def test_unmapped_malformed_and_missing_metadata_fail(self):
        for module, field, values in ((income, "income_statement", self.income), (cash, "cash_flow_statement", self.cash)):
            for addition in ("\n| 未知科目 | 0 | 0 |", "\n| 空科目 |  |  |"):
                row = self.row(field, values)
                row[field] += addition
                with redirect_stdout(io.StringIO()):
                    result = module.check_report(row, self.chart)
                self.assertTrue(result["passed"], result["issues"])
                self.assertEqual(result["unmapped_rows"], [])
            row = self.row(field, values)
            row[field] += "\n| 未知科目 | 1000000 | 1000000 |"
            with redirect_stdout(io.StringIO()):
                result = module.check_report(row, self.chart)
            self.assertFalse(result["passed"])
            self.assertTrue(result["unmapped_rows"])
            row = self.row(field, values)
            row[field] += "\n| 其他科目 | abc | 0 |"
            with redirect_stdout(io.StringIO()):
                result = module.check_report(row, self.chart)
            self.assertFalse(result["passed"])
            self.assertTrue(result["unmapped_rows"])
            for metadata in ("stock_code", "reporting_date", "pdf_creation_date", field):
                row = self.row(field, values)
                row[metadata] = None
                with redirect_stdout(io.StringIO()):
                    self.assertFalse(module.check_report(row, self.chart)["passed"])
            bad = {**values, next(iter(values)): "bad amount"}
            result = self.check(module, field, bad)
            self.assertFalse(result["passed"])
            self.assertTrue(any("Invalid amount" in issue for issue in result["issues"]))

    def test_tolerances_apply_to_signed_reconciliations(self):
        row = self.row("income_statement", {**self.income, 'is.OperatingProfit': "411"})
        with redirect_stdout(io.StringIO()):
            strict = income.check_report(row, self.chart)
            relaxed = income.check_report(row, self.chart, absolute_tolerance=Decimal("1"))
        self.assertFalse(strict["passed"])
        self.assertTrue(relaxed["passed"], relaxed["issues"])

    def test_multiple_possible_omissions_are_not_guessed(self):
        values = {**self.cash, 'cf.investing.Outflow.PledgedPolicyLoans': "5", 'cf.investing.Outflow.DepositsAndOtherPayments': "5", 'cf.investing.Outflow': "25", 'cf.investing': "-15", 'cf.CashEquivalentsNetIncrease': "56", 'cf.EndingCashEquivalents': "156"}
        row = self.row("cash_flow_statement", values, notes=True)
        for item_id in ('cf.investing.Outflow.PledgedPolicyLoans', 'cf.investing.Outflow.DepositsAndOtherPayments'):
            name = self.chart._items_by_id[item_id].name
            row["cash_flow_statement"] = row["cash_flow_statement"].replace(
                f"| {name} | 六、1 | 5 | 99999 |", f"| {name} | | 5.00 | |")
        row["cash_flow_statement"] = row["cash_flow_statement"].replace(
            "| 投资活动现金流出小计 | 六、1 | 25 | 99999 |", "| 投资活动现金流出小计 | 25.00 | 99999.00 | |")
        with redirect_stdout(io.StringIO()):
            result = cash.check_report(row, self.chart)
        self.assertFalse(result["passed"])
        self.assertNotIn("column_adjustments", result)
        self.assertTrue(all(any(item["item_id"] == item_id for item in result["items"]) for item_id in ('cf.investing.Outflow.PledgedPolicyLoans', 'cf.investing.Outflow.DepositsAndOtherPayments')))

    def test_empty_required_income_totals_and_empty_closing_cash_fail(self):
        values = {'is.TotalRevenue': "0", 'is.TotalRevenue.OperatingRevenue': "0", 'is.TotalCosts': "0", 'is.TotalCosts.CostOfRevenue': "0", 'is.OperatingProfit': "", 'is.TotalProfit': "", 'is.IncomeTaxExpense': "0", 'is.NetProfit': ""}
        self.assertFalse(self.check(income, "income_statement", values)["passed"])
        self.assertFalse(self.check(cash, "cash_flow_statement", {**self.cash, 'cf.EndingCashEquivalents': ""})["passed"])

    def test_shifted_current_amount_and_ambiguous_prior_period_are_resolved(self):
        for module, field, original, extra_id, parent_id in (
                (income, "income_statement", self.income, 'is.TotalCosts.FeesAndCommissions', 'is.TotalCosts'),
                (cash, "cash_flow_statement", self.cash, 'cf.investing.Outflow.PledgedPolicyLoans', 'cf.investing.Outflow')):
            for shifted, keep, extra in ((True, False, "5"), (False, True, "5"), (True, True, "0")):
                with self.subTest(field=field, shifted=shifted, extra=extra):
                    row = self.row(field, {**original, extra_id: extra}, notes=True)
                    extra_name = self.chart._items_by_id[extra_id].name
                    parent_name = self.chart._items_by_id[parent_id].name
                    row[field] = row[field].replace(f"| {extra_name} | 六、1 | {extra} | 99999 |", f"| {extra_name} | | {extra}.00 | |")
                    if shifted:
                        row[field] = row[field].replace(f"| {parent_name} | 六、1 | {original[parent_id]} | 99999 |",
                                                        f"| {parent_name} | {original[parent_id]}.00 | 99999.00 | |")
                    with redirect_stdout(io.StringIO()):
                        result = module.check_report(row, self.chart)
                    self.assertEqual(any(item["item_id"] == extra_id for item in result["items"]), keep)
                    self.assertEqual(result["passed"], shifted)
                    if not keep:
                        self.assertEqual(result["column_adjustments"][0]["item_id"], extra_id)

    @patch("statement_digestion.LineItemStorage")
    def test_cli_processes_entire_queue_hash_override_and_dry_run(self, factory):
        storage = factory.return_value.__enter__.return_value
        for module, field, values in ((income, "income_statement", self.income), (cash, "cash_flow_statement", self.cash)):
            storage.reset_mock()
            storage.get_statement_reports.return_value = [self.row(field, values), self.row(field, values)]
            with redirect_stdout(io.StringIO()):
                self.assertEqual(module.main([]), 0)
            self.assertEqual(storage.store_statement_digestion.call_count, 2)
            storage.store_statement_digestion.reset_mock()
            with redirect_stdout(io.StringIO()):
                self.assertEqual(module.main(["--hash", "A" * 32, "--dry-run"]), 0)
            storage.get_statement_reports.assert_called_with(field, pdf_hash="a" * 32, retry=False)
            storage.store_statement_digestion.assert_not_called()
            with redirect_stdout(io.StringIO()):
                self.assertEqual(module.main(["--retry", "--dry-run"]), 0)
            storage.get_statement_reports.assert_called_with(field, pdf_hash=None, retry=True)

    def test_cli_prefers_each_available_export_without_requiring_a_complete_set(self):
        pdf_hash = "a" * 32
        row = {"pdf_hash": pdf_hash, "stock_code": "002304", "reporting_date": "2025-12-31",
               "balance_sheet": "database BS", "income_statement": "database IS",
               "cash_flow_statement": "database CF", "fallback_balance_sheet": "database BS"}
        with tempfile.TemporaryDirectory() as directory, \
                patch("exported_markdown.PROJECT_DIR", Path(directory)), \
                patch("statement_digestion.LineItemStorage") as storage, \
                patch("digest_cli._print_result"), redirect_stdout(io.StringIO()) as output:
            export_dir = Path(directory) / "manual-edit" / "04" / "002304"
            export_dir.mkdir(parents=True)
            (export_dir / f"002304.2025-12-31.{pdf_hash}.is.md").write_text("exported IS", encoding="utf-8")
            for statement, expected in (("balance_sheet", "database BS"),
                                        ("income_statement", "exported IS"),
                                        ("cash_flow_statement", "database CF")):
                with self.subTest(statement=statement), patch("digest_cli.select_item_chart"), \
                        patch.object(income, "check_report", return_value={"passed": True}) as check:
                    status = run_digest_cli(
                        statement, check, lambda *_: [row], None, ["--hash", pdf_hash, "--dry-run"],
                        description=statement, absolute_tolerance=Decimal(0),
                        relative_tolerance=Decimal(0), retry_help="", storage_class=storage,
                    )
                    self.assertEqual(status, 0)
                    self.assertEqual(check.call_args.args[0][statement], expected)

        self.assertEqual(output.getvalue().count("Markdown source: manual-edited"), 1)
        self.assertEqual(output.getvalue().count("Markdown source: in-database"), 2)

    @patch("statement_digestion.LineItemStorage")
    def test_cli_reports_where_check_error_was_raised(self, factory):
        row = {"pdf_hash": "a" * 32, "stock_code": "600036", "reporting_date": "2025-06-30"}

        def check_report(row, chart, **kwargs):
            item_id_child("is.OCI.ParentOwners.NotClassify", "")

        with patch("digest_cli.load_exported_statement_markdown", return_value={}), \
                redirect_stdout(io.StringIO()) as output:
            status = run_digest_cli(
                "income_statement", check_report, lambda *_: [row], None, ["--dry-run"],
                description="income statement", absolute_tolerance=Decimal(0),
                relative_tolerance=Decimal(0), retry_help="", storage_class=factory,
            )

        self.assertEqual(status, 1)
        report = next(json.loads(line) for line in output.getvalue().splitlines() if line.startswith("{"))
        self.assertFalse(report["passed"])
        issue, = report["issues"]
        self.assertIn("Invalid statement item ID segment: ''", issue)
        self.assertRegex(issue, r"item_id_utils\.py:\d+ \(item_id_child\)")
        self.assertRegex(issue, r"test_statement_digestion\.py:\d+ \(check_report\)")

    @patch("statement_digestion.LineItemStorage")
    def test_cli_saves_failure_and_continues_after_storage_error(self, factory):
        storage = factory.return_value.__enter__.return_value
        storage.get_statement_reports.return_value = [self.row("income_statement", self.income)] * 2
        storage.store_statement_digestion.side_effect = [RuntimeError("database unavailable"), None, None]
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(income.main(["--hash", "a" * 32]), 1)
        self.assertEqual(storage.store_statement_digestion.call_count, 3)
        self.assertTrue(storage.store_statement_digestion.call_args.kwargs["allow_any_stage"])
        reports = [json.loads(line) for line in output.getvalue().splitlines() if line.startswith("{")]
        self.assertFalse(reports[0]["passed"])
        self.assertEqual(len(reports), 1)
        self.assertIn(":" + " PASS", output.getvalue())
        self.assertTrue(all("items" not in report for report in reports))
