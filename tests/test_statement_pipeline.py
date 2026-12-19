from contextlib import redirect_stdout
from decimal import Decimal
import io
import unittest

import digest_bs
import digest_cf
import digest_is
from balance_sheet_item_resolver import BalanceSheetItemResolver
from digest_cli import _print_failed_statement_markdown, select_item_chart
from line_item_chart import LineItemChart
from statement_digestion import parse_statement
from statement_models import Equation, ParsedStatement
from statement_serialization import serialize_statement_items
from statement_validation import check_parent_totals, check_required_items
from statement_parsing import clean_cell_text, normalize_statement_label, parse_cell_amount


class SharedStatementPipelineTests(unittest.TestCase):
    def setUp(self):
        self.chart = LineItemChart()

    def test_serialized_items_keep_markdown_line_and_caption_for_all_statements(self):
        for statement, caption in (
            ("balance_sheet", "货币资金"),
            ("income_statement", "三、营业利润"),
            ("cash_flow_statement", "一、经营活动产生的现金流量净额"),
        ):
            with self.subTest(statement=statement):
                markdown = f"# 报表\n\n| 项目 | 本期 | 上期 |\n| --- | --- | --- |\n| {caption} | 12 | 10 |"
                state = parse_statement(markdown, self.chart, statement)
                item, = serialize_statement_items(state, self.chart, statement, Decimal(1))
                self.assertEqual((item["md_line"], item["md_item_name"]), (5, caption))

    def test_digestion_removes_layout_spaces_from_chinese_captions(self):
        statement = "cash_flow_statement"
        spaced_caption = "支付其他与经营活动有关的 现金"
        caption = "支付其他与经营活动有关的现金"
        markdown = ("| 项目 | 附注 | 本期 | 上期 |\n"
                    f"| {spaced_caption} | 60(1) | 9,012,158,197.61 | 9,015,412,761.18 |")
        state = parse_statement(markdown, self.chart, statement)
        items = serialize_statement_items(state, self.chart, statement, Decimal(1))
        item, = items
        self.assertEqual(item["item_id"], "cf.operating.Outflow.OtherCashPaid")
        self.assertEqual((item["md_line"], item["md_item_name"]), (2, caption))
        self.assertEqual(item["statement_amount"], "9012158197.61")

        with redirect_stdout(io.StringIO()) as output:
            _print_failed_statement_markdown(statement, {statement: markdown}, {"passed": False, "items": items})
        self.assertIn(f"| {caption} | 60(1) | 9,012,158,197.61 | 9,015,412,761.18 |", output.getvalue())
        self.assertNotIn(spaced_caption, output.getvalue())

    def test_markdown_source_follows_replacement_and_derived_amounts_are_not_serialized(self):
        markdown = (
            "| 项目 | 本期 | 上期 |\n| --- | --- | --- |\n"
            "| 发放贷款及垫款净减少额 | 0 | |\n"
            "| 发放贷款及垫款净减少额 | 12 | |"
        )
        statement = "cash_flow_statement"
        state = parse_statement(markdown, self.chart, statement,
                                pdf_hash="e9a18038b660f40e14f65d1a9a404831")
        item, = serialize_statement_items(state, self.chart, statement, Decimal(1))
        self.assertEqual((item["amount"], item["md_line"], item["md_item_name"]),
                         ("12", 4, "发放贷款及垫款净减少额"))
        state.derived_items.add(item["item_id"])
        self.assertEqual(serialize_statement_items(state, self.chart, statement, Decimal(1)), [])

    def test_cash_flow_net_subtotals_are_not_mistaken_for_empty_headings(self):
        for activity, item_id, amount in (("经营", 'cf.operating', "100"), ("投资", 'cf.investing', "-20"),
                                          ("筹资", 'cf.financing', "0")):
            with self.subTest(activity=activity):
                header = "| 项目 | 本期 | 上期 |\n"
                heading = f"| {activity}活动产生的现金流量 | | |\n"
                empty = parse_statement(header + heading, self.chart, "cash_flow_statement")
                self.assertEqual(empty.amounts, {})
                self.assertEqual(empty.issues, [])
                subtotal = f"| {activity}活动产生的现金流量净额 | {amount} | |"
                state = parse_statement(header + heading + subtotal, self.chart, "cash_flow_statement")
                self.assertEqual(state.amounts, {item_id: Decimal(amount)})
                self.assertEqual(state.unmapped_rows, [])
                self.assertEqual(state.issues, [])

    def test_statement_families_share_defaults_and_honor_explicit_tolerances(self):
        markdown = "单位：元\n| 项目 | 本期 | 上期 |\n| --- | --- | --- |"
        for module, statement in (
                (digest_bs, "balance_sheet"),
                (digest_is, "income_statement"),
                (digest_cf, "cash_flow_statement")):
            with self.subTest(statement=statement), redirect_stdout(io.StringIO()):
                row = {
                    "pdf_hash": "test", "stock_code": "600519",
                    "reporting_date": "2025-12-31", "pdf_creation_date": "created",
                    statement: markdown,
                }
                default = module.check_report(row, self.chart)
                self.assertEqual(default["tolerance"], {
                    "absolute_statement_units": "0.00001", "relative": "0.00001",
                })
                explicit = module.check_report(
                    row, self.chart, absolute_tolerance=Decimal("0.25"),
                    relative_tolerance=Decimal("0.02"),
                )
                self.assertEqual(explicit["tolerance"], {
                    "absolute_statement_units": "0.25", "relative": "0.02",
                })

    def test_provisions_follow_liability_section_with_per_report_state(self):
        resolver = BalanceSheetItemResolver(self.chart)
        resolver.update_sections("流动负债")
        self.assertEqual(resolver.resolve("预计负债").item_id, 'bs.Liability.Current.Provisions')
        resolver.update_sections("非流动负债")
        self.assertEqual(resolver.resolve("预计负债").item_id, 'bs.Liability.NonCurrent.Provisions')

        fresh = BalanceSheetItemResolver(self.chart)
        self.assertIsNone(fresh.liability_section)
        fresh.update_sections("流动负债")
        self.assertEqual(fresh.resolve("预计负债").item_id, 'bs.Liability.Current.Provisions')

    def test_ascii_colon_normalization_preserves_disclosure_matching(self):
        self.assertEqual(clean_cell_text("其中：优先股"), "其中:优先股")
        markdown = "\n".join((
            "| 项目 | 期末 | 期初 |",
            "| 其他权益工具 | 10 | |",
            "| 其中：优先股 | 3 | |",
            "| 其中:永续债 | 7 | |",
            "| 其中：存放财务公司款项 | 5 | |",
        ))
        state = parse_statement(markdown, self.chart, "balance_sheet")
        self.assertEqual(state.amounts['bs.Equity.ParentOwnersEquity.OtherEquity.PreferredShares'], Decimal("3"))
        self.assertEqual(state.amounts['bs.Equity.ParentOwnersEquity.OtherEquity.PerpetualBonds'], Decimal("7"))
        self.assertEqual(state.unmapped_rows, [])
        self.assertEqual(state.issues, [])
        self.assertEqual(self.chart.get("其中:存放财务公司款项").item_id, "0")

    def test_ascii_parentheses_preserve_amounts_units_and_chart_matching(self):
        self.assertEqual(clean_cell_text("项目（说明）"), "项目(说明)")
        self.assertEqual(clean_cell_text("项目(说明)"), "项目(说明)")
        self.assertEqual(parse_cell_amount("（1,234.50）"), Decimal("-1234.50"))
        self.assertEqual(parse_cell_amount("(1,234.50)"), Decimal("-1234.50"))
        self.assertEqual(normalize_statement_label("基本每股收益（元/股）"), "基本每股收益")
        for label in ("负债和所有者权益（或股东权益）总计", "负债和所有者权益(或股东权益)总计"):
            self.assertEqual(self.chart.get(label).item_id, "0")

    def test_slash_variants_normalize_to_ascii(self):
        for slash in ("/", "／", "╱"):
            with self.subTest(slash=slash):
                self.assertEqual(clean_cell_text(f"元{slash}股"), "元/股")
                self.assertIsNone(parse_cell_amount(slash))

    def test_nested_numbering_is_removed_once_by_the_shared_normalizer(self):
        for label in ("一、货币资金", "一、（一）货币资金", "一、(一)1.货币资金"):
            for balance_sheet in (False, True):
                with self.subTest(label=label, balance_sheet=balance_sheet):
                    normalized = normalize_statement_label(label, balance_sheet=balance_sheet)
                    self.assertEqual(normalized, "货币资金")
                    self.assertEqual(
                        normalize_statement_label(normalized, balance_sheet=balance_sheet), normalized,
                    )
        state = parse_statement(
            "| 项目 | 期末 | 期初 |\n| 一、（一）货币资金 | 123.45 | 100 |",
            self.chart, "balance_sheet",
        )
        self.assertEqual(state.amounts, {'bs.Asset.Current.Cash': Decimal("123.45")})
        self.assertEqual(state.unmapped_rows, [])

    def test_parent_totals_default_policy_records_signed_equation_failures(self):
        state = ParsedStatement(amounts={
            'cf.EndingCashEquivalents': Decimal("103"), 'cf.BeginingCashEquivalents': Decimal("100"), 'cf.CashEquivalentsNetIncrease': Decimal("2"),
        })
        result = {"issues": [], "checks": []}
        equation = Equation("closing_cash", 'cf.EndingCashEquivalents', (('cf.BeginingCashEquivalents', 1), ('cf.CashEquivalentsNetIncrease', 1)), ('cf.BeginingCashEquivalents', 'cf.CashEquivalentsNetIncrease'))
        with redirect_stdout(io.StringIO()):
            check_parent_totals(
                result, {"pdf_hash": "test"}, self.chart, state, [equation],
                Decimal("0.00001"), Decimal("0.00001"),
            )
        self.assertFalse(result["checks"][0]["passed"])
        self.assertEqual(result["checks"][0]["children_sum"], "102")
        self.assertEqual(result["issues"], [
            "Item 87(期末现金及现金等价物余额) (closing_cash): 103 differs from 102",
        ])

    def test_equation_using_a_derived_target_or_operand_warns_without_blocking(self):
        target, operand = 'cf.EndingCashEquivalents', 'cf.CashEquivalentsNetIncrease'
        equation = Equation("closing_cash", target, ((operand, 1),))
        for derived in (target, operand):
            with self.subTest(derived=derived), redirect_stdout(io.StringIO()) as output:
                state = ParsedStatement(amounts={target: Decimal(103), operand: Decimal(102)},
                                        derived_items={derived})
                result = {"issues": [], "checks": []}
                check_parent_totals(result, {"pdf_hash": "test"}, self.chart, state, [equation], Decimal(0), Decimal(0))
                check = result["checks"][0]
                self.assertFalse(check["passed"])
                self.assertTrue(check["warning"])
                self.assertEqual(check["derived_item_ids"], [derived])
                self.assertFalse({"amount", "children_sum", "difference", "terms", "child_amounts"} & check.keys())
                self.assertEqual(result["issues"], [])
                self.assertTrue(result["warnings"])
                printed = output.getvalue()
                self.assertIn("WARNING", printed)
                marked, = [line for line in printed.splitlines() if "[calculated]" in line]
                self.assertIn(f"{derived}) [calculated]", marked)

    def test_balance_sheet_subtotal_issues_include_chinese_item_name(self):
        state = ParsedStatement(amounts={
            'bs.Asset.Current': Decimal("120621320"), 'bs.Asset.Current.Cash': Decimal("119886137"),
        })
        state.labels = {item_id: self.chart._items_by_id[item_id].name for item_id in state.amounts}
        result = {"issues": [], "checks": []}
        with redirect_stdout(io.StringIO()):
            check_parent_totals(
                result, {"pdf_hash": "test"}, self.chart, state, None,
                Decimal("0.00001"), Decimal("0.00001"),
                policy=digest_bs.BalanceSheetDigestionPolicy(),
            )
        self.assertIn(
            "Item bs.Asset.Current(流动资产): 120621320 differs from immediate children sum 119886137",
            result["issues"],
        )

    def test_other_equity_subtotal_is_not_checked(self):
        parent = 'bs.Equity.ParentOwnersEquity.OtherEquity'
        for pdf_hash in ("009c725ed74ef38343eb9d4dec3a49bb", "another-report"):
            for amount in (Decimal("26709313"), Decimal("26670813")):
                with self.subTest(pdf_hash=pdf_hash, amount=amount), redirect_stdout(io.StringIO()) as output:
                    state = ParsedStatement(amounts={
                        parent: amount,
                        f"{parent}.PreferredShares": Decimal("26670813"),
                    })
                    state.labels = {item_id: self.chart._items_by_id[item_id].name
                                    for item_id in state.amounts}
                    result = {"issues": [], "checks": []}
                    check_parent_totals(
                        result, {"pdf_hash": pdf_hash}, self.chart, state, None,
                        Decimal("3"), Decimal(0), policy=digest_bs.BalanceSheetDigestionPolicy(),
                    )
                    self.assertNotIn(parent, [check["item_id"] for check in result["checks"]])
                    self.assertFalse(result.get("warnings"))
                    self.assertNotIn("WARNING", output.getvalue())
                    self.assertEqual(result["issues"], [])

    def test_required_items_distinguish_blank_numeric_values_from_valid_zeros(self):
        state = ParsedStatement(amounts={'bs.Asset.Current': None, 'bs.Asset.NonCurrent': Decimal("0")})
        result = {"checks": [], "issues": []}
        check_required_items(
            result, state, "600519", ('bs.Asset.Current', 'bs.Asset.NonCurrent', 'bs.Asset.03'),
            required_item_exceptions={("600519", 'bs.Asset.03')},
            required_amount_ids=('bs.Asset.Current', 'bs.Asset.NonCurrent'),
        )
        self.assertEqual(result["checks"], [{
            "check": "required_items", "checked": 3, "passed": False,
            "failed_item_ids": ['bs.Asset.Current'],
        }])
        self.assertEqual(result["issues"], ["Required items missing or blank: bs.Asset.Current"])

    def test_required_nonzero_items_support_chart_exclusions_and_alternate_cash(self):
        for alternate_cash in (Decimal("5"), Decimal("0")):
            with self.subTest(alternate_cash=alternate_cash):
                state = ParsedStatement(amounts={'bs.Asset.Current.CashCentralBankBalances': alternate_cash})
                result = {"pdf_hash": "test", "checks": [], "issues": []}
                check_required_items(
                    result, state, "600519", ('bs.Asset.Current.Cash', 'bs.Asset.NonCurrent.IntangibleAssets', 'bs.Asset', 'bs.Asset.99.99'),
                    require_nonzero=True, excluded_ids={'bs.Asset.NonCurrent.IntangibleAssets'}, source_exceptions={'bs.Asset'},
                    chart=self.chart, alternatives={'bs.Asset.Current.Cash': ('bs.Asset.Current.CashCentralBankBalances',)},
                )
                self.assertEqual(result["checks"][0], {
                    "check": "source_report_required_item_exception", "pdf_hash": "test",
                    "excluded_item_ids": ['bs.Asset'], "passed": True,
                })
                summary = result["checks"][1]
                self.assertEqual(summary["check"], "required_nonzero")
                self.assertEqual(summary["checked"], 1)
                self.assertEqual(summary["failed_item_ids"], [] if alternate_cash else ['bs.Asset.Current.Cash'])
                self.assertEqual(summary["passed"], bool(alternate_cash))

    def test_parent_owners_equity_is_optional_for_600426_only(self):
        parent_equity = 'bs.Equity.ParentOwnersEquity'
        state = ParsedStatement(amounts={item_id: Decimal(1) for item_id in digest_bs.REQUIRED_IDS
                                         if item_id != parent_equity})
        policy = digest_bs.BalanceSheetDigestionPolicy()
        for stock_code, expected in (("600426", []), ("600519", [parent_equity])):
            with self.subTest(stock_code=stock_code):
                row = {"stock_code": stock_code, "pdf_hash": "04d12ff69078be00e30f7f6f86986afb"}
                result = {"pdf_hash": row["pdf_hash"], "checks": [], "issues": []}
                policy.check_required(state, row, self.chart, result)
                self.assertEqual(result["checks"][0]["failed_item_ids"], expected)

    def test_shared_equations_deduct_treasury_stock_without_changing_stored_sign(self):
        for amount in (Decimal("10"), Decimal("-10")):
            with self.subTest(amount=amount), redirect_stdout(io.StringIO()):
                state = ParsedStatement(amounts={
                    'bs.Equity.ParentOwnersEquity': Decimal("90"), 'bs.Equity.ParentOwnersEquity.ShareCapital': Decimal("100"), 'bs.Equity.ParentOwnersEquity.TreasuryShares': amount,
                })
                state.labels = {item_id: self.chart._items_by_id[item_id].name
                                for item_id in state.amounts}
                result = {"issues": [], "checks": []}
                check_parent_totals(
                    result, {"pdf_hash": "test"}, self.chart, state, None,
                    Decimal("0.00001"), Decimal("0.00001"),
                    policy=digest_bs.BalanceSheetDigestionPolicy(),
                )
                subtotal = next(check for check in result["checks"]
                                if check["check"] == "parent_sum")
                self.assertTrue(subtotal["passed"])
                self.assertEqual(subtotal["children_sum"], "90")
                self.assertEqual(subtotal["child_amounts"]["bs.Equity.ParentOwnersEquity.TreasuryShares"], "-10")
                self.assertEqual(state.amounts['bs.Equity.ParentOwnersEquity.TreasuryShares'], amount)
                identity = result["checks"][-1]
                self.assertEqual(identity["missing_item_ids"], ['bs.Asset', 'bs.Liability', 'bs.Equity'])
                self.assertIsNone(identity["children_sum"])
                self.assertEqual(result["issues"], [])

    def test_balance_sheet_checks_preserve_reported_zero_scale(self):
        state = ParsedStatement(amounts={
            item_id: Decimal("0.00")
            for item_id in ('bs.Asset', 'bs.Asset.Current', 'bs.Asset.NonCurrent', 'bs.Liability', 'bs.Equity')
        })
        state.labels = {item_id: self.chart._items_by_id[item_id].name
                        for item_id in state.amounts}
        result = {"issues": [], "checks": []}
        with redirect_stdout(io.StringIO()):
            check_parent_totals(
                result, {"pdf_hash": "test"}, self.chart, state, None,
                Decimal("0.00001"), Decimal("0.00001"),
                policy=digest_bs.BalanceSheetDigestionPolicy(),
            )
        subtotal = next(check for check in result["checks"] if check["check"] == "parent_sum")
        self.assertEqual(subtotal["amount"], "0.00")
        self.assertEqual(subtotal["child_amounts"]["bs.Asset.Current"], "0.00")
        self.assertEqual(subtotal["children_sum"], "0.00")
        self.assertEqual(result["checks"][-1]["amount"], "0.00")

    def test_common_parser_handles_balance_sheet_layouts(self):
        packed = "\n".join((
            "| 项目 | 期末 | 期初 |",
            "| 货币资金1,234.002,345.00 | | |",
        ))
        state = parse_statement(packed, self.chart, "balance_sheet")
        self.assertEqual(state.amounts['bs.Asset.Current.Cash'], Decimal("1234.00"))
        self.assertEqual(state.original_names['bs.Asset.Current.Cash'], "货币资金")
        self.assertEqual(state.issues, [])

        shifted = "\n".join((
            "| 项目 | 附注 | 期末余额 | 期初余额 |",
            "| 货币资金 | 12.34 | 56.78 | |",
        ))
        state = parse_statement(shifted, self.chart, "balance_sheet")
        self.assertEqual(state.amounts['bs.Asset.Current.Cash'], Decimal("12.34"))
        self.assertEqual(state.shifted_items, {'bs.Asset.Current.Cash'})
        self.assertEqual(state.issues, [])

    def test_balance_sheet_entry_point_returns_the_shared_model(self):
        markdown = "\n".join((
            "| 项目 | 附注 | 期末余额 | 期初余额 |",
            "| 货币资金 | 12.34 | 56.78 | |",
        ))
        state = digest_bs.parse_balance_sheet(markdown, self.chart)
        self.assertIsInstance(state, ParsedStatement)
        self.assertEqual(state.amounts, {'bs.Asset.Current.Cash': Decimal("12.34")})
        self.assertEqual(state.original_names, {'bs.Asset.Current.Cash': "货币资金"})
        self.assertEqual(state.shifted_items, {'bs.Asset.Current.Cash'})
        self.assertEqual(state.issues, [])

        other = digest_bs.parse_balance_sheet("", self.chart)
        other.amounts['bs.Asset.Current.Cash'] = Decimal("999")
        other.shifted_items.add('bs.Asset')
        self.assertEqual(state.amounts['bs.Asset.Current.Cash'], Decimal("12.34"))
        self.assertEqual(state.shifted_items, {'bs.Asset.Current.Cash'})

    def test_common_parser_stops_at_balance_sheet_final_total(self):
        markdown = "\n".join((
            "| 项目 | 期末 | 期初 |",
            "| 资产总计 | 100 | 90 |",
            "| 负债和股东权益总计 | 100 | 90 |",
            "| 资产总计 | 999 | 999 |",
            "| 未知母公司项目 | 50 | 50 |",
        ))
        state = parse_statement(markdown, self.chart, "balance_sheet")
        self.assertEqual(state.amounts, {'bs.Asset': Decimal("100")})
        self.assertEqual(state.issues, [])
        self.assertEqual(state.unmapped_rows, [])

    def test_balance_sheet_zero_duplicates_are_not_added(self):
        from types import SimpleNamespace
        from line_item_chart import LineItem
        from statement_accumulator import BalanceSheetAccumulator
        # Exercise the legacy duplicate rule independently of chart renumbering.
        item_id = "bs.Asset.Current.07"
        chart = SimpleNamespace(_items_by_id={item_id: LineItem("交易性金融资产", item_id)})
        state = ParsedStatement()
        accumulator = BalanceSheetAccumulator(state, chart)
        for amount in ("0", "100", "0"):
            accumulator.add(item_id, Decimal(amount), "交易性金融资产", "交易性金融资产")
        self.assertEqual(state.amounts[item_id], Decimal("100"))
        self.assertEqual(state.issues, [])

    def test_balance_sheet_duplicates_keep_the_nonzero_amount_without_double_counting(self):
        item_id = 'bs.Asset.NonCurrent'
        for first, second, line in (("100", "100.00", 2), ("0", "100", 3), ("100", "0", 2),
                                    ("", "100", 3), ("100", "", 2)):
            with self.subTest(first=first, second=second):
                markdown = ("| 项目 | 期末余额 | 期初余额 |\n"
                            f"| 非流动资产: | {first} | 10 |\n"
                            f"| 非流动资产合计 | {second} | 10 |")
                state = parse_statement(markdown, self.chart, "balance_sheet")
                self.assertEqual(state.issues, [])
                self.assertEqual(state.amounts[item_id], Decimal(100))
                self.assertEqual(state.markdown_sources[item_id][0], line)

    def test_duplicate_amount_issues_include_the_chart_item_name(self):
        for statement, item_id, rows in (
                ("balance_sheet", 'bs.Asset', (
                    "| 资产总计 | 2312908859.91 | |",
                    "| 资产总计 | 402102001.51 | |",
                )),
                ("income_statement", 'is.TotalCosts.FinancialExpenses.InterestIncome', (
                    "| 财务费用 | 1 | |",
                    "| 利息收入 | 2312908859.91 | |",
                    "| 利息收入 | 402102001.51 | |",
                ))):
            with self.subTest(statement=statement):
                state = parse_statement(
                    "\n".join(("| 项目 | 本期 | 上期 |", *rows)), self.chart, statement,
                )
                item_name = self.chart._items_by_id[item_id].name
                first_line = 2 if statement == "balance_sheet" else 3
                self.assertEqual(state.issues, [
                    f"Conflicting amounts for item {item_id}({item_name}): 2312908859.91 and 402102001.51",
                    f"Multiple rows match item ID {item_id}: "
                    f"line {first_line} ({rows[-2].split('|')[1].strip()}), "
                    f"line {first_line + 1} ({rows[-1].split('|')[1].strip()})",
                ])
                self.assertEqual(state.amounts[item_id], Decimal("2312908859.91"))

    def test_cash_flow_reports_duplicate_matches_even_with_equal_amounts(self):
        markdown = "\n".join((
            "| 项目 | 附注 | 本期 | 上期 |",
            "| --- | --- | --- | --- |",
            "| 筹资活动产生的现金流量 | | | |",
            "| 保险业务拆入资金净增加额 | | 4,199 | |",
            "| 发行债券收到的现金 | | 878,243 | |",
            "| 保险业务卖出回购业务资金净增加额 | | 4,199 | |",
            "| 筹资活动产生的现金流量净额 | | 882,442 | |",
        ))
        item_id = "cf.financing.Inflow.InsuranceSaleAndRepurchase"
        state = parse_statement(markdown, select_item_chart("601318"), "cash_flow_statement")
        self.assertEqual(state.issues, [
            f"Multiple rows match item ID {item_id}: "
            "line 4 (保险业务拆入资金净增加额), line 6 (保险业务卖出回购业务资金净增加额)",
        ])
        self.assertEqual(state.amounts[item_id], Decimal("4199"))
