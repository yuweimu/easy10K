"""Validate cash-flow statements after IncomeOK, or any report with --hash.

Run: python digest_cf.py [--hash PDF_HASH] [--dry-run]
Net cash flows may be zero or negative. Minority-interest '其中' rows are
included disclosures, not additional cash receipts or payments.
"""

from decimal import Decimal
from statement_tolerance import DEFAULT_ABSOLUTE_TOLERANCE, DEFAULT_RELATIVE_TOLERANCE

from statement_digestion import Equation, check_statement, run_cli
from statement_validation import evaluate_equation
from item_id_utils import is_item_descendant, item_id_parent


REQUIRED_IDS = ('cf.operating', 'cf.investing', 'cf.CashEquivalentsNetIncrease',
                'cf.BeginingCashEquivalents', 'cf.EndingCashEquivalents')

# Some 600398 reports print minority-interest disclosures larger than their
# parent rows. Keep this as a report-specific source exception; the safeguard
# remains active for every other stock.
MINORITY_INTEREST_DETAIL_EXCEPTIONS = {
    ("600398", 'cf.financing.Inflow.EquityContributions.SubsidiaryMinority', 'cf.financing.Inflow.EquityContributions'),
    ("600398", 'cf.financing.Outflow.03.01', 'cf.financing.Outflow.03'),
}
# The source PDF for 300308's 2025 Q1 report prints 35,692,000.00 in the
# minority-interest detail but only 611,745.51 in its parent receipt row.
MINORITY_INTEREST_REPORT_EXCEPTIONS = {
    ("e53644c29920cde9758664c310b60156", 'cf.financing.Inflow.EquityContributions.SubsidiaryMinority',
     'cf.financing.Inflow.EquityContributions'),
    ("417ece5b70482733a69408e93957b934", 'cf.financing.Outflow.03.01',
     'cf.financing.Outflow.03'),
    # This report's subsidiary minority-interest receipt disclosure exceeds
    # the corresponding parent receipt amount in the source statement.
    ("852d32f9a0b399b2380b09f334ad0123", 'cf.financing.Inflow.EquityContributions.SubsidiaryMinority', 'cf.financing.Inflow.EquityContributions'),
    # This report discloses subsidiary minority-investor receipts as an
    # included detail; the disclosed detail may exceed the parent line.
    ("fa87f679f56715635c5aad826f4930ad", 'cf.financing.Inflow.EquityContributions.SubsidiaryMinority', 'cf.financing.Inflow.EquityContributions'),
}
# The original 2023 annual report prints investing outflows 10,000.00 above
# the sum of its three populated detail rows. Preserve the source amounts
# and exclude only that subtotal equation for this report.
SOURCE_EQUATION_EXCEPTIONS = {
    # ICBC 2024 Q1 places a signed trading-liability movement in operating
    # outflows that has no matching chart detail, and prints financing/net-
    # increase subtotals that differ by 90 million. Preserve source amounts.
    "de6d39993d3e3388fd33262b456eeabc": {
        ("children_sum", 'cf.operating.Outflow'), ("children_sum", 'cf.financing.Outflow.03'),
        ("net_cash_flow", 'cf.financing'), ("net_increase_in_cash", 'cf.CashEquivalentsNetIncrease'),
    },
    # CITIC Securities 2022 H1 prints financing cash inflow of 77,103,924,559.94,
    # while its disclosed detail rows sum to 77,103,924,759.94. Preserve the
    # source subtotal and amounts; omit only this source-inconsistent detail sum.
    "a7ec8f36b50d490c7bc693e57bcc5386": {("children_sum", 'cf.financing.Inflow')},
    "e1fef0f044ad65649890b7c2ff382720": {("children_sum", 'cf.investing.Outflow')},
}
# These source rows are included details of their printed parent line. Keep
# their chart items, but do not add them a second time to the parent subtotal.
SOURCE_INCLUDED_DETAIL_EXCEPTIONS = {
    # CITIC Securities 2023 Q1 shows distributions to other equity holders
    # as an included detail of dividend and interest payments.
    "796a1f0181b21327f97fa67344a983e9": {'cf.financing.Outflow.18': ('cf.financing.Outflow', 'cf.financing.Outflow.03')},
    # CITIC Securities 2021 Q3 reports perpetual-bond proceeds as an included
    # detail of the capital-contribution cash receipt.
    "fb18485fa8b13fd9b0c4da235ab49b47": {'cf.financing.Inflow.01.02': ('cf.financing.Inflow', 'cf.financing.Inflow.EquityContributions')},
    # CITIC Securities 2022 Q1 reports perpetual-debt proceeds as included in
    # the broader investment-receipt line; validate against that line without
    # counting the detail again in financing cash inflows.
    "9847ef5c95a2942d520c1cde99bbfccb": {'cf.financing.Inflow.01.02': ('cf.financing.Inflow', 'cf.financing.Inflow.EquityContributions')},
    # CITIC Securities 2026 Q1 reports distributions to other equity holders
    # as included detail of dividend and interest payments.
    "95be1ce039c19d215d931753c285af96": {'cf.financing.Outflow.18': ('cf.financing.Outflow', 'cf.financing.Outflow.03')},
    # CITIC Securities 2025 Q1 discloses other-equity distributions as a
    # detail included in dividend and interest payments.
    "2ecf33359fc0c049d66e0131fb389a74": {'cf.financing.Outflow.18': ('cf.financing.Outflow', 'cf.financing.Outflow.03')},
    # CITIC Securities 2024 Q3 discloses payments to other equity holders
    # as a detail included in dividend and interest payments.
    "d9ec8639ba7865ce965e2bd5ae017751": {'cf.financing.Outflow.18': ('cf.financing.Outflow', 'cf.financing.Outflow.03')},
    # item_id: (cash-flow subtotal to omit from, detailed parent to validate against)
    "0f544ec30d918594b4871618fb836398": {'cf.financing.Outflow.18': ('cf.financing.Outflow', 'cf.financing.Outflow.03')},
    # CITIC Securities 2025 Q3 reports this distribution as a detail included
    # in dividend and interest payments; validate it against that parent but
    # do not add it again to financing cash outflows.
    "1705e1f016a90f0fff043f1ebb5ad311": {'cf.financing.Outflow.18': ('cf.financing.Outflow', 'cf.financing.Outflow.03')},
    # CITIC Securities 2022 Q3 reports this distribution as included detail
    # of dividend and interest payments.
    "e6e6f9997b7489d9d1d47cbdfaac331d": {'cf.financing.Outflow.18': ('cf.financing.Outflow', 'cf.financing.Outflow.03')},
    # The Q3 statement presents the other-equity-instrument distribution as
    # an included detail of dividend and interest payments.
    "ff34519c799300e89c901163b1de49c9": {'cf.financing.Outflow.18': ('cf.financing.Outflow', 'cf.financing.Outflow.03')},
}


def accounting_equations(state, result):
    values, equations = state.amounts, []
    reclassified_operating_outflows = (
        {'cf.operating.Inflow.NetCertificatesOfDeposit'} if result["pdf_hash"] == "de6d39993d3e3388fd33262b456eeabc" else set())
    for parent in ('cf.operating.Inflow', 'cf.operating.Outflow', 'cf.investing.Inflow', 'cf.investing.Outflow', 'cf.financing.Inflow', 'cf.financing.Outflow'):
        if parent not in values:
            continue
        included_children = {
            child for child, (subtotal_parent, _) in
            SOURCE_INCLUDED_DETAIL_EXCEPTIONS.get(result["pdf_hash"], {}).items()
            if subtotal_parent == parent
        }
        children = [(item_id, 1) for item_id in values if item_id_parent(item_id) == parent
                    and item_id not in included_children]
        if parent == 'cf.operating.Inflow':
            children = [(item_id, coefficient) for item_id, coefficient in children
                        if item_id not in reclassified_operating_outflows]
        elif parent == 'cf.operating.Outflow':
            children.extend((item_id, 1) for item_id in reclassified_operating_outflows
                            if item_id in values)
        equations.append(Equation("children_sum", parent, tuple(children)))
    for parent in ('cf.operating', 'cf.investing', 'cf.financing'):
        inflow, outflow = f"{parent}.Inflow", f"{parent}.Outflow"
        # A financing inflow subtotal is often omitted when the company had
        # no financing receipts. Infer an explicit zero only when the reported
        # net cash flow is exactly explained by the reported outflow subtotal.
        if (parent == 'cf.financing' and inflow not in values
                and parent in values and outflow in values):
            # Present but blank cash-flow cells count as zero in the
            # equations; apply the same convention before comparing signs.
            zero_inflow = Equation(
                "net_cash_flow", parent, ((outflow, -1),), (outflow,),
                coefficient_options=((outflow, (-1, 1)),),
            )
            check = evaluate_equation(zero_inflow, state, Decimal(0), Decimal(0))
            if check["passed"]:
                values[inflow] = Decimal(0)
        # The outflow section may likewise be omitted when there were no
        # financing payments. Require an exact reconciliation and no reported
        # nonzero outflow detail before supplying the missing zero subtotal.
        if (parent == 'cf.financing' and outflow not in values
                and parent in values and inflow in values
                and (values[parent] or Decimal(0)) == (values[inflow] or Decimal(0))
                and not any(amount for item_id, amount in values.items()
                            if item_id == outflow or is_item_descendant(item_id, outflow))):
            values[outflow] = Decimal(0)
        # A report may omit a net-flow subtotal when both corresponding
        # detail totals are explicitly zero; the net subtotal is then zero.
        if (parent not in values and values.get(inflow) == 0 and values.get(outflow) == 0):
            values[parent] = Decimal(0)
        if parent in values:
            equations.append(Equation(
                "net_cash_flow", parent, ((inflow, 1), (outflow, -1)),
                (inflow, outflow),
                coefficient_options=((outflow, (-1, 1)),),
            ))
    if 'cf.CashEquivalentsNetIncrease' in values:
        cash_flow_terms = tuple((item_id, 1) for item_id in (
            'cf.operating', 'cf.investing', 'cf.financing', 'cf.ExchangeRateOnCashEquivalents',
        ))
        # Financing cash flow may be omitted when it is zero. Keep it in the
        # equation so a reported value is counted, while treating absence as 0.
        required_cash_flow_terms = tuple(
            item_id for item_id in ('cf.operating', 'cf.investing', 'cf.financing')
            if item_id != 'cf.financing'
        )
        equations.append(Equation("net_increase_in_cash", 'cf.CashEquivalentsNetIncrease',
                                  cash_flow_terms, required_cash_flow_terms))
    if 'cf.EndingCashEquivalents' in values:
        equations.append(Equation("closing_cash", 'cf.EndingCashEquivalents',
                                  (('cf.BeginingCashEquivalents', 1), ('cf.CashEquivalentsNetIncrease', 1),
                                   ('cf.EndingCashEquivalents.HeldForSale', 1)),
                                  ('cf.BeginingCashEquivalents', 'cf.CashEquivalentsNetIncrease')))
    for item_id in ('cf.BeginingCashEquivalents', 'cf.EndingCashEquivalents'):
        if values.get(item_id) is not None and values[item_id] < 0:
            result["issues"].append(f"Item {item_id}: cash and cash equivalents balance cannot be negative")
    for child, parent in (('cf.financing.Inflow.EquityContributions.SubsidiaryMinority', 'cf.financing.Inflow.EquityContributions'),
                          ('cf.financing.Outflow.03.01', 'cf.financing.Outflow.03')):
        amount, total = values.get(child), values.get(parent)
        if amount is None or total is None or amount < 0 or total < 0:
            continue
        tolerance = max(Decimal(result["tolerance"]["absolute_statement_units"]),
                        Decimal(result["tolerance"]["relative"]) * max(amount, total))
        passed = (amount <= total + tolerance
                  or (result.get("_stock_code"), child, parent)
                  in MINORITY_INTEREST_DETAIL_EXCEPTIONS
                  or (result["pdf_hash"], child, parent)
                  in MINORITY_INTEREST_REPORT_EXCEPTIONS)
        result["checks"].append({"check": "included_detail", "item_id": child,
                                 "parent_id": parent, "passed": passed})
        if not passed:
            result["issues"].append(f"Item {child}: included minority-interest amount exceeds item {parent}")
    for child, (_, parent) in SOURCE_INCLUDED_DETAIL_EXCEPTIONS.get(result["pdf_hash"], {}).items():
        amount, total = values.get(child), values.get(parent)
        if amount is None or total is None or amount < 0 or total < 0:
            continue
        tolerance = max(Decimal(result["tolerance"]["absolute_statement_units"]),
                        Decimal(result["tolerance"]["relative"]) * max(amount, total))
        passed = amount <= total + tolerance
        result["checks"].append({"check": "included_detail", "item_id": child,
                                 "parent_id": parent, "passed": passed})
        if not passed:
            result["issues"].append(f"Item {child}: included amount exceeds parent item {parent}")
    # Financial-sector net receipt/payment components can legitimately be negative.
    # Do not impose nonnegative signs on every cash-flow detail or subtotal.
    return equations


def check_report(row, chart, *, absolute_tolerance=DEFAULT_ABSOLUTE_TOLERANCE,
                 relative_tolerance=DEFAULT_RELATIVE_TOLERANCE, emit_equations=False):
    required_ids = REQUIRED_IDS
    required_amount_ids = ('cf.BeginingCashEquivalents', 'cf.EndingCashEquivalents')
    if row["pdf_hash"] in {"a9c5681027c8013b66700cc552647ee4",
                            "d327f2a3123012ff905c38a9858e8b46",
                            "e260c26fb81ef16d4d4de29886bfdf09",
                            "a23f9bcd8b0de0cc10656152b9eca0ce",
                            "07070c91201103d7f55eac109da025ad",
                            "7aaf8634253a41f636bde490915fbf13",
                            "59399c4fbd4e02c4a468b814a8ab807f",
                            "13b23a5c80761069fd196c5debee81da",
                            "608a2af178df40756711ba3cd4a8770a"}:
        # The source statement ends at net cash change and omits opening/closing
        # cash balances; keep those absent rows out of its required set.
        required_ids = tuple(item_id for item_id in REQUIRED_IDS
                             if item_id not in ('cf.BeginingCashEquivalents', 'cf.EndingCashEquivalents'))
        required_amount_ids = ()
    result = check_statement(row, chart, "cash_flow_statement", required_ids, accounting_equations,
                             absolute_tolerance=absolute_tolerance, relative_tolerance=relative_tolerance,
                             required_amount_ids=required_amount_ids,
                             emit_equations=emit_equations,
                             source_equation_exceptions=SOURCE_EQUATION_EXCEPTIONS.get(
                                 row["pdf_hash"], ()))
    return result


def main(argv=None):
    return run_cli("cash_flow_statement", check_report, argv)


if __name__ == "__main__":
    raise SystemExit(main())
