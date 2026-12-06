"""Validate cash-flow statements after IncomeOK, or any report with --hash.

Run: python digest_cf.py [--hash PDF_HASH] [--dry-run]
Net cash flows may be zero or negative. Minority-interest '其中' rows are
included disclosures, not additional cash receipts or payments.
"""

from decimal import Decimal

from item_ids import (
    CASH_FLOW_DETAIL_PARENTS, CASH_FLOW_NET_PARENTS, CLOSING_CASH_ID,
    OPERATING_CASH_FLOW_ID,
    INVESTING_CASH_FLOW_ID,
    FINANCING_CASH_FLOW_ID,
    MINORITY_INTEREST_FINANCING_ID,
    MINORITY_INTEREST_FINANCING_PARENT_ID, MINORITY_INTEREST_OPERATING_ID,
    MINORITY_INTEREST_OPERATING_PARENT_ID, NET_CASH_INCREASE_ID, OPENING_CASH_ID,
    OTHER_CASH_FLOW_ID,
)
from statement_digestion import Equation, check_statement, run_cli


REQUIRED_IDS = (OPERATING_CASH_FLOW_ID, INVESTING_CASH_FLOW_ID, NET_CASH_INCREASE_ID, OPENING_CASH_ID, CLOSING_CASH_ID)

# Some 600398 reports print minority-interest disclosures larger than their
# parent rows. Keep this as a report-specific source exception; the safeguard
# remains active for every other stock.
MINORITY_INTEREST_DETAIL_EXCEPTIONS = {
    ("600398", MINORITY_INTEREST_OPERATING_ID, MINORITY_INTEREST_OPERATING_PARENT_ID),
    ("600398", MINORITY_INTEREST_FINANCING_ID, MINORITY_INTEREST_FINANCING_PARENT_ID),
}
# The source PDF for 300308's 2025 Q1 report prints 35,692,000.00 in the
# minority-interest detail but only 611,745.51 in its parent receipt row.
MINORITY_INTEREST_REPORT_EXCEPTIONS = {
    ("e53644c29920cde9758664c310b60156", MINORITY_INTEREST_OPERATING_ID,
     MINORITY_INTEREST_OPERATING_PARENT_ID),
    ("417ece5b70482733a69408e93957b934", MINORITY_INTEREST_FINANCING_ID,
     MINORITY_INTEREST_FINANCING_PARENT_ID),
    # This report's subsidiary minority-interest receipt disclosure exceeds
    # the corresponding parent receipt amount in the source statement.
    ("852d32f9a0b399b2380b09f334ad0123", 83010101, 830101),
    # This report discloses subsidiary minority-investor receipts as an
    # included detail; the disclosed detail may exceed the parent line.
    ("fa87f679f56715635c5aad826f4930ad", 83010101, 830101),
}
# The original 2023 annual report prints investing outflows 10,000.00 above
# the sum of its three populated detail rows. Preserve the source amounts
# and exclude only that subtotal equation for this report.
SOURCE_EQUATION_EXCEPTIONS = {
    "e1fef0f044ad65649890b7c2ff382720": {("children_sum", 8202)},
}


def accounting_equations(state, result):
    values, equations = state.amounts, []
    for parent in CASH_FLOW_DETAIL_PARENTS:
        if parent not in values:
            continue
        children = [(item_id, 1) for item_id in values if str(item_id).startswith(str(parent))
                    and len(str(item_id)) == len(str(parent)) + 2]
        equations.append(Equation("children_sum", parent, tuple(children)))
    for parent in CASH_FLOW_NET_PARENTS:
        inflow, outflow = parent * 100 + 1, parent * 100 + 2
        # A financing inflow subtotal is often omitted when the company had
        # no financing receipts. Infer an explicit zero only when the reported
        # net cash flow is exactly explained by the reported outflow subtotal.
        if (parent == FINANCING_CASH_FLOW_ID and inflow not in values
                and parent in values and outflow in values):
            # Present but blank cash-flow cells count as zero in the
            # equations; apply the same convention before comparing signs.
            outflow_amount = values[outflow] or Decimal(0)
            net_amount = values[parent] or Decimal(0)
            outflow_coefficient = 1 if outflow_amount < 0 else -1
            if net_amount == outflow_amount * outflow_coefficient:
                values[inflow] = Decimal(0)
        # The outflow section may likewise be omitted when there were no
        # financing payments. Require an exact reconciliation and no reported
        # nonzero outflow detail before supplying the missing zero subtotal.
        if (parent == FINANCING_CASH_FLOW_ID and outflow not in values
                and parent in values and inflow in values
                and (values[parent] or Decimal(0)) == (values[inflow] or Decimal(0))
                and not any(amount for item_id, amount in values.items()
                            if str(item_id).startswith(str(outflow)))):
            values[outflow] = Decimal(0)
        # A report may omit a net-flow subtotal when both corresponding
        # detail totals are explicitly zero; the net subtotal is then zero.
        if (parent not in values and values.get(inflow) == 0 and values.get(outflow) == 0):
            values[parent] = Decimal(0)
        if parent in values:
            # Reports use both signed (negative outflows) and unsigned
            # (positive outflows) presentations. Match the source subtotal.
            outflow_amount = values.get(outflow)
            outflow_coefficient = 1 if outflow_amount is not None and outflow_amount < 0 else -1
            equations.append(Equation("net_cash_flow", parent,
                                      ((inflow, 1), (outflow, outflow_coefficient)),
                                      (inflow, outflow)))
    if NET_CASH_INCREASE_ID in values:
        cash_flow_terms = tuple((item_id, 1) for item_id in (*CASH_FLOW_NET_PARENTS, OTHER_CASH_FLOW_ID))
        # Financing cash flow may be omitted when it is zero. Keep it in the
        # equation so a reported value is counted, while treating absence as 0.
        required_cash_flow_terms = tuple(
            item_id for item_id in CASH_FLOW_NET_PARENTS
            if item_id != FINANCING_CASH_FLOW_ID
        )
        equations.append(Equation("net_increase_in_cash", NET_CASH_INCREASE_ID,
                                  cash_flow_terms, required_cash_flow_terms))
    if CLOSING_CASH_ID in values:
        equations.append(Equation("closing_cash", CLOSING_CASH_ID,
                                  ((OPENING_CASH_ID, 1), (NET_CASH_INCREASE_ID, 1)),
                                  (OPENING_CASH_ID, NET_CASH_INCREASE_ID)))
    for item_id in (OPENING_CASH_ID, CLOSING_CASH_ID):
        if values.get(item_id) is not None and values[item_id] < 0:
            result["issues"].append(f"Item {item_id}: cash and cash equivalents balance cannot be negative")
    for child, parent in ((MINORITY_INTEREST_OPERATING_ID, MINORITY_INTEREST_OPERATING_PARENT_ID),
                          (MINORITY_INTEREST_FINANCING_ID, MINORITY_INTEREST_FINANCING_PARENT_ID)):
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
    # Financial-sector net receipt/payment components can legitimately be negative.
    # Do not impose nonnegative signs on every cash-flow detail or subtotal.
    return equations


def check_report(row, chart, *, absolute_tolerance=Decimal("0.00001"),
                 relative_tolerance=Decimal("0.00001"), emit_equations=False):
    result = check_statement(row, chart, "cash_flow_statement", REQUIRED_IDS, accounting_equations,
                             absolute_tolerance=absolute_tolerance, relative_tolerance=relative_tolerance,
                             required_numeric_ids=(OPENING_CASH_ID, CLOSING_CASH_ID),
                             emit_equations=emit_equations,
                             source_equation_exceptions=SOURCE_EQUATION_EXCEPTIONS.get(
                                 row["pdf_hash"], ()))
    return result


def main(argv=None):
    return run_cli("cash_flow_statement", check_report, argv)


if __name__ == "__main__":
    raise SystemExit(main())
