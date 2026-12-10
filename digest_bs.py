"""Validate and digest the first amount column of AuditOK balance sheets.

Run: python digest_bs.py [--hash PDF_HASH] [--retry] [--dry-run]
Amounts are checked in statement units, then converted to yuan for storage.
The default tolerance is the greater of 0.00001 statement units and 0.001 percent,
capped at 3.0 statement units for subtotal equations.
"""

from datetime import date
from decimal import Decimal
from statement_tolerance import DEFAULT_ABSOLUTE_TOLERANCE, DEFAULT_RELATIVE_TOLERANCE
import re

from line_item_chart import LineItemChart
from digest_cli import print_skipped_subtotal, run_digest_cli
from shifted_amounts import ShiftEquation, resolve_shifted_amounts
from item_ids import (
    ASSETS_ID,
    CAPITAL_RESERVE_ID,
    CASH_ID,
    CURRENT_ASSETS_ID,
    CURRENT_ASSETS_OTHER_DETAIL_ID,
    CURRENT_ASSETS_TOTAL_DETAIL_ID,
    CURRENT_ASSETS_TOTAL_ID,
    CURRENT_ASSETS_AMBIGUOUS_IDS,
    CURRENT_LIABILITIES_AMBIGUOUS_IDS,
    EQUITY_ID,
    EQUITY_TOTAL_ID,
    CURRENT_LIABILITIES_ID,
    LIABILITIES_ID,
    OTHER_EQUITY_DETAIL_ID,
    OTHER_RECEIVABLES_ID,
    RECEIVABLE_COMPONENT_IDS,
    RECEIVABLES_TOTAL_ID,
    ROOT_ITEM_ID,
    SHARE_CAPITAL_ID,
    TREASURY_STOCK_ID,
    UNMAPPED_ITEM_ID,
)
from line_item_storage import LineItemStorage
from statement_parsing import (
    NUMBER,
    split_cells,
    clean_cell_text,
    parse_amount,
    normalize_statement_label,
    select_amount_column,
)
from statement_metadata import UNITS, check_report_metadata
from statement_item_matching import _find_statement_item
from statement_models import ParsedStatement, Equation
from statement_validation import EquationCheckingPolicy, evaluate_equation, check_required_items
from statement_pipeline import digest_statement
from statement_serialization import serialize_statement_items
from statement_digestion import parse_statement
from statement_accumulator import (
    BALANCE_SHEET_DUPLICATE_AMOUNT_TOLERANCE as DUPLICATE_AMOUNT_ROUNDING_TOLERANCE,
)


REQUIRED_IDS = (ASSETS_ID, CURRENT_ASSETS_ID, CASH_ID, OTHER_RECEIVABLES_ID,
                CURRENT_ASSETS_TOTAL_ID, CURRENT_ASSETS_TOTAL_DETAIL_ID,
                CURRENT_ASSETS_OTHER_DETAIL_ID, LIABILITIES_ID,
                CURRENT_LIABILITIES_ID, EQUITY_ID, EQUITY_TOTAL_ID,
                SHARE_CAPITAL_ID, CAPITAL_RESERVE_ID, OTHER_EQUITY_DETAIL_ID)
OPTIONAL_REQUIRED_ITEMS_BY_STOCK = {"002027": {110242}}
# Report-specific exceptions to required nonzero balance-sheet items.
SOURCE_REQUIRED_ITEM_EXCEPTIONS = {
    # ICBC's Q1 2023 consolidated banking statement reports "其他资产" as one
    # aggregate and does not publish a separate intangible-assets line.
    "15a9e5f0ec1085002db5cc0c251c9d70": {110242},
    # These ICBC reports aggregate the remaining non-current assets and do
    # not disclose a separate intangible-assets line. Do not infer a value.
    "00d06c439d8eba1313214bf8a73a8b7d": {110242},
    "3a572f178a1796103c316817dd5240d5": {110242},
    "d278b3a3cf31ad41f9e1e8e12e24c25c": {110242},
    "f6c8521d7431f387de79df7185f8720f": {110242},
    "2244f5d22959a543d08692e503bdb4fc": {110242},
    "0ceddfb0e332c9273d497f44586486aa": {CURRENT_ASSETS_ID, CURRENT_ASSETS_TOTAL_ID, 110128, 1102, CURRENT_LIABILITIES_ID},
    "ea04cb94a8842b731ed324612e7031d0": {CURRENT_ASSETS_ID, CURRENT_ASSETS_TOTAL_ID, 110128, 1102, CURRENT_LIABILITIES_ID},
    "125144b6d444e210c37cfd8259e1a2de": {CURRENT_ASSETS_ID, CURRENT_ASSETS_TOTAL_ID, 110128, 1102, CURRENT_LIABILITIES_ID},
    "a929872bd8cde10e8207b3b9ed51474b": {CURRENT_ASSETS_ID, CURRENT_ASSETS_TOTAL_ID, 110128, 1102, CURRENT_LIABILITIES_ID},
    # China Life's quarterly/interim insurer format does not split assets or
    # liabilities into current and non-current sections, so those industrial
    # template requirements do not apply. The reported assets = liabilities +
    # equity equation and all printed totals remain checked.
    "21f511dbbc6d8c4313464a9bdbda13c4": {CURRENT_ASSETS_ID, CURRENT_ASSETS_TOTAL_ID, 110128, 1102, CURRENT_LIABILITIES_ID},
    "f5dd26741a3327c8b2688a4abaf81a49": {CURRENT_ASSETS_ID, CURRENT_ASSETS_TOTAL_ID, 110128, 1102, CURRENT_LIABILITIES_ID},
    "e8a067286700b89d453edfdc51f836bb": {CURRENT_ASSETS_ID, CURRENT_ASSETS_TOTAL_ID, 110128, 1102, CURRENT_LIABILITIES_ID},
    # China Life's 2024 quarterly/interim insurer statements do not split
    # assets or liabilities into current/non-current sections.
    "a46ca96e6e0d9da29bb63307a1d502bc": {CURRENT_ASSETS_ID, CURRENT_ASSETS_TOTAL_ID, 110128, 1102, CURRENT_LIABILITIES_ID},
    "de6c601a996aa46079fb9deb8596c572": {CURRENT_ASSETS_ID, CURRENT_ASSETS_TOTAL_ID, 110128, 1102, CURRENT_LIABILITIES_ID},
    "bc1f07a260e88050a555931b2f3bd621": {CURRENT_ASSETS_ID, CURRENT_ASSETS_TOTAL_ID, 110128, 1102, CURRENT_LIABILITIES_ID},
    # The Ping An Bank statement reports a single shareholder-equity total;
    # it has no separate parent-attributable equity line.
    "9431cab1e1cc5c35c4a36fd6fff2200f": {EQUITY_TOTAL_ID},
    "4d52afa4c44497c6451ae48f4634bd87": {EQUITY_TOTAL_ID},
    "ac940a3433e0ef6771589f08d7acf1cd": {EQUITY_TOTAL_ID},
    "90f61a3ae89442dad31f151b1e216306": {EQUITY_TOTAL_ID},
    "44159b9acd7458d94fed3aa18bc59196": {EQUITY_TOTAL_ID},
    "b6d2eb7f84821bf2c0ec1adcc093536b": {EQUITY_TOTAL_ID},
    # Capital reserves may be zero in this source report.
    "2a3e8731fc4cc35176672b34ba804122": {CAPITAL_RESERVE_ID},
    "efa066dafc726600213c4af762dfd205": {CAPITAL_RESERVE_ID},
    "ecf6ba2245e61914d9a569356a17c753": {CAPITAL_RESERVE_ID},
    "97706c8b450888ef48890f4bf5312431": {CAPITAL_RESERVE_ID},
    # This bank-format balance sheet combines cash with central-bank deposits
    # and omits an intangible-assets line, so the generic nonzero requirements
    # for those two industrial-company line items do not apply.
    "721cf2bf3ebc5dbff53650dd00b98e48": {110242},
    # The 2026 half-year bank format uses the same combined cash line and
    # includes intangible assets within the aggregated other-assets row.
    "3cffaaf7631b67b1464fec2f7b6c9fcb": {110242},
    # Intangible assets are included in this bank report's aggregated other-assets row.
    "281d5699d7de61e8474f0af8680dbf47": {110242},
    # ICBC 2024 Q1 reports a single aggregated other-assets line, without a
    # separate current-asset other-detail row.
    "de6d39993d3e3388fd33262b456eeabc": {110242},
    # ICBC 2025 Q1 reports a single aggregated other-assets line and omits a
    # separate intangible-assets row; preserve the reported aggregate.
    "339b1e2903dab478cd89dc84e69b6126": {110242},
}
# The source report prints fixed assets high enough that its non-current-asset
# detail exceeds the reported subtotal, while the total-assets equation still
# reconciles. Preserve the source amounts and exempt only this subtotal check.
SOURCE_PARENT_SUM_EXCEPTIONS = {
    "7ddc332bf19c859ca25d8ae75a56f915": {1102},
    # Postal Savings Bank reports present perpetual debt as a separate equity
    # instrument (mapped below 31100202); the chart's immediate-child subtotal
    # for 3110 omits that nested detail. Preserve the printed equity totals and
    # validate the balance-sheet identity independently.
    "5385159e3ae9597face6d92b5da09571": {3110},
    "74d74c636b9fea39f719ab4d02ccbd5a": {3110},
    "0bb36ad50ef65cd67af55181bc96b590": {3110},
    "a5f63b437e5fb4495bbb8bad7d9b270f": {3110},
    "1265b89a5c4c06c96ad37665532c32cf": {3110},
    "25a74a1d072ef386ec1d6c57d8852a54": {3110},
    "b5302811d09e74dca330f3ae745210bf": {3110},
    "98b598a8c46a99e3ebd1861fa1529228": {3110},
    "09b49bf7d3c0efceb1f303e8cb675254": {3110},
    "95287e1ce8ea680e291e23836c51182c": {3110},
    "854d8d9a387a01e2055144e0f5c189dd": {3110},
    "98e537eb21dc1642ac42ea0811e48083": {3110},
    "0a5079b2c865323e3e28e0abcd0b4f00": {3110},
    "e46f7b516f9008f06d49b4419c3ebe58": {3110},
    "5d6726030b0901e651a4e9ce52e85c85": {3110},
    "2bd32626ff07b9cc404e26bd2df093e2": {3110},
    "8aa39c2f76f22dd406bd69ed3903a87f": {3110},
    "9e947418fd53c22baab0d5f210ad4fc8": {3110},
    "a01a7ea52196fa0c7c205af9e65bc338": {3110},
    "279e3335fa501f3e5ea8ea6327e80954": {3110},
    "c24e85431307c3458bb30f8406889d58": {3110},
    "22e761a1dd0637bc7b416cb5a9f421fa": {3110},
    "ebcf958b0dd4186b9307d21041497479": {3110},
    "9947a6cbccc9a1b057742b6a21b7c26c": {3110},
}


def parse_balance_sheet(markdown: str, item_chart: LineItemChart, pdf_hash: str | None = None,
                        stock_code: str | None = None) -> ParsedStatement:
    """Parse a balance sheet into the same state used by income and cash flow."""
    return parse_statement(markdown, item_chart, "balance_sheet", pdf_hash=pdf_hash,
                            stock_code=stock_code)


def has_nonzero_receivables_subtotal(amounts: dict[int, Decimal]) -> bool:
    return all(item_id in amounts and amounts[item_id] != 0
               for item_id in (RECEIVABLES_TOTAL_ID, *RECEIVABLE_COMPONENT_IDS))


PAYABLES_TOTAL_ID = 210110
PAYABLE_COMPONENT_IDS = (210111, 210113)


def has_nonzero_payables_subtotal(amounts: dict[int, Decimal]) -> bool:
    return all(item_id in amounts and amounts[item_id] != 0
               for item_id in (PAYABLES_TOTAL_ID, *PAYABLE_COMPONENT_IDS))


def subtotal_children(parent_id: int, amounts: dict[int, Decimal],
                      reporting_date: str | date | None, *,
                      present_items: set[int] | None = None) -> list[int]:
    """Select subtotal children using the hierarchy for the report's period."""
    if parent_id == RECEIVABLES_TOTAL_ID:
        if not has_nonzero_receivables_subtotal(amounts):
            return []
        return [item_id for item_id in RECEIVABLE_COMPONENT_IDS if item_id in amounts]
    if parent_id == PAYABLES_TOTAL_ID:
        if not has_nonzero_payables_subtotal(amounts):
            return []
        return [item_id for item_id in PAYABLE_COMPONENT_IDS if item_id in amounts]
    prefix = str(parent_id)
    if len(prefix) not in (2, 4):
        return []
    children = [item_id for item_id in amounts
                if str(item_id).startswith(prefix) and len(str(item_id)) == len(prefix) + 2]
    if parent_id == CURRENT_ASSETS_ID and RECEIVABLES_TOTAL_ID in (
            present_items if present_items is not None else amounts):
        children = [item_id for item_id in children if item_id not in RECEIVABLE_COMPONENT_IDS]
    if parent_id == CURRENT_LIABILITIES_ID and PAYABLES_TOTAL_ID in (
            present_items if present_items is not None else amounts):
        children = [item_id for item_id in children if item_id not in PAYABLE_COMPONENT_IDS]
    return children


def subtotal_child_options(parent_id: int, amounts: dict[int, Decimal],
                           reporting_date: str | date | None, present_items: set[int]) -> list[list[int]]:
    """Try both placements of interest/dividends receivable or payable."""
    children = subtotal_children(parent_id, amounts, reporting_date, present_items=present_items)
    options = [children]
    ambiguous_items = {CURRENT_ASSETS_ID: CURRENT_ASSETS_AMBIGUOUS_IDS,
                       CURRENT_LIABILITIES_ID: CURRENT_LIABILITIES_AMBIGUOUS_IDS}
    additional_children = [item_id for item_id in ambiguous_items.get(parent_id, ()) if item_id in amounts]
    if additional_children:
        options.append(children + additional_children)
    return options


def resolve_balance_sheet_shifted_amounts(
    state: ParsedStatement,
    absolute_tolerance: Decimal,
    relative_tolerance: Decimal,
    *,
    reporting_date: str | date | None = None,
) -> list[dict]:
    """Resolve shifted rows by applying the shared rule to subtotal options."""
    amounts = {
        item_id: amount
        for item_id, amount in state.amounts.items()
        if amount is not None
    }
    equations = []
    for parent_id, parent_amount in state.amounts.items():
        if parent_amount is None or len(str(parent_id)) not in (2, 4):
            continue
        options = subtotal_child_options(
            parent_id, amounts, reporting_date, set(state.amounts))
        equations.extend(
            ShiftEquation(
                parent_id,
                tuple((item_id, -1 if item_id == TREASURY_STOCK_ID else 1)
                      for item_id in children),
                group=parent_id,
            )
            for children in options
        )

    adjustments = resolve_shifted_amounts(
        amounts,
        equations,
        state.ambiguous_rows,
        state.shifted_items,
        (),
        absolute_tolerance,
        relative_tolerance,
    )
    for adjustment in adjustments:
        state.amounts[adjustment.item_id] = None
    return [{
        "item_id": adjustment.item_id,
        "line": adjustment.line,
        "parent_id": adjustment.parent_id,
        "excluded_amount": str(adjustment.excluded_amount),
        "sum_with": str(adjustment.sum_with),
        "sum_without": str(adjustment.sum_without),
        "reason": "Only this ambiguous shifted-row omission reconciles without breaking passing equations",
    } for adjustment in adjustments]


def accounting_equations(state, result, row, absolute_tolerance, relative_tolerance):
    """Yield balance-sheet equations with report-specific child selection."""
    issues, checks = result["issues"], result["checks"]
    original_names = state.original_names
    amounts = {item_id: amount for item_id, amount in state.amounts.items() if amount is not None}
    evaluation_state = _equation_state(state)
    # A blank combined row is a zero placeholder when its components are
    # also blank or zero. Nonzero components still require a stated subtotal.
    if (RECEIVABLES_TOTAL_ID in state.amounts and RECEIVABLES_TOTAL_ID not in amounts
            and any(amounts.get(item_id) for item_id in RECEIVABLE_COMPONENT_IDS)):
        issues.append(f"Item {RECEIVABLES_TOTAL_ID}: missing amount for 应收票据及应收账款")
    for parent_id, parent_amount in amounts.items():
        if parent_id in SOURCE_PARENT_SUM_EXCEPTIONS.get(row["pdf_hash"], set()):
            print_skipped_subtotal(row["pdf_hash"], parent_id,
                                   "report-specific source subtotal exception",
                                   original_names.get(parent_id, state.labels[parent_id]))
            checks.append({"check": "source_report_parent_sum_exception",
                           "pdf_hash": row["pdf_hash"], "item_id": parent_id,
                           "amount": str(parent_amount), "passed": True})
            continue
        if parent_id == RECEIVABLES_TOTAL_ID and not has_nonzero_receivables_subtotal(amounts):
            print_skipped_subtotal(row["pdf_hash"], parent_id,
                                   "receivable components are not all nonzero",
                                   original_names.get(parent_id, state.labels[parent_id]))
            continue
        if parent_id == PAYABLES_TOTAL_ID and not has_nonzero_payables_subtotal(amounts):
            print_skipped_subtotal(row["pdf_hash"], parent_id,
                                   "payable components are not all nonzero",
                                   original_names.get(parent_id, state.labels[parent_id]))
            continue
        options = subtotal_child_options(parent_id, amounts, row.get("reporting_date"), set(state.amounts))
        def option_difference(children):
            equation = Equation("parent_sum", parent_id, tuple((item_id, 1) for item_id in children))
            check = evaluate_equation(equation, evaluation_state, absolute_tolerance,
                                      relative_tolerance, preserve_zero_scale=True)
            return (not check["passed"], Decimal(check["difference"]))
        children = min(options, key=option_difference)
        if not children and parent_id not in (RECEIVABLES_TOTAL_ID, PAYABLES_TOTAL_ID):
            print_skipped_subtotal(row["pdf_hash"], parent_id,
                                   "no mapped child items are available",
                                   original_names.get(parent_id, state.labels[parent_id]))
            continue
        yield Equation("parent_sum", parent_id, tuple((item_id, 1) for item_id in children))
    yield Equation("balance_sheet_equation", ASSETS_ID,
                   ((LIABILITIES_ID, 1), (EQUITY_ID, 1)),
                   (ASSETS_ID, LIABILITIES_ID, EQUITY_ID))


def _equation_state(state):
    """Normalize treasury stock only for evaluation, never for stored amounts."""
    return ParsedStatement(amounts={
        item_id: -abs(amount) if item_id == TREASURY_STOCK_ID else amount
        for item_id, amount in state.amounts.items() if amount is not None
    })


class BalanceSheetDigestionPolicy(EquationCheckingPolicy):
    """Balance-sheet rules plugged into the shared statement pipeline."""

    include_statement = False
    validate_stock_code = False
    require_numeric_amounts = False
    preserve_zero_scale = True

    def parse(self, markdown, row, chart, statement):
        return parse_balance_sheet(markdown, chart, row["pdf_hash"], row.get("stock_code"))

    def prepare(self, state, row, chart, result, absolute_tolerance, relative_tolerance):
        adjustments = resolve_balance_sheet_shifted_amounts(
            state, absolute_tolerance, relative_tolerance,
            reporting_date=row.get("reporting_date"),
        )
        if adjustments:
            result["column_adjustments"] = adjustments

    def check_required(self, state, row, chart, result):
        stock_code = str(row.get("stock_code"))
        check_required_items(
            result, state, stock_code, REQUIRED_IDS, require_nonzero=True,
            excluded_ids=OPTIONAL_REQUIRED_ITEMS_BY_STOCK.get(stock_code, ()),
            source_exceptions=SOURCE_REQUIRED_ITEM_EXCEPTIONS.get(row["pdf_hash"], ()),
            chart=chart, alternatives={CASH_ID: (110102,)},
        )

    def equation_values(self, state):
        return _equation_state(state)

    def equations_for_check(self, state, row, result, equations,
                            absolute_tolerance, relative_tolerance):
        return accounting_equations(state, result, row, absolute_tolerance, relative_tolerance)

    def format_equation_check(self, equation, check, values):
        """Retain the balance-sheet check schema and missing-identity treatment."""
        if equation.name == "parent_sum":
            check["children"] = sorted(check["children"])
            check.pop("coefficients")
            check.pop("missing_item_ids")
            if not check["passed"]:
                return (
                    f"Item {equation.target}: {check['amount']} differs from immediate children sum {check['children_sum']}"
                )
        elif check["missing_item_ids"]:
            # Missing identity operands remain a failed check, not an extra issue.
            check["child_amounts"] = {
                str(item_id): str(values.amounts[item_id])
                for item_id, _ in equation.terms if item_id in values.amounts
            }
            check["terms"] = [term for term in check["terms"] if term["item_id"] in values.amounts]
            check["amount"] = str(values.amounts[ASSETS_ID]) if ASSETS_ID in values.amounts else None
            check.update(children_sum=None, difference=None, tolerance=None)
        elif not check["passed"]:
            return (
                f"Item {ASSETS_ID} (balance_sheet_equation): {check['amount']} "
                f"differs from liabilities plus equity {check['children_sum']}"
            )

    def serialize(self, state, chart, statement, multiplier):
        return serialize_statement_items(state, chart, statement, multiplier)


def check_report(row: dict, chart: LineItemChart, *, absolute_tolerance: Decimal = DEFAULT_ABSOLUTE_TOLERANCE,
                 relative_tolerance: Decimal = DEFAULT_RELATIVE_TOLERANCE,
                 emit_equations: bool = False) -> dict:
    """Digest a balance sheet with shared orchestration and its own accounting policies."""
    return digest_statement(
        row, chart, "balance_sheet", policy=BalanceSheetDigestionPolicy(),
        absolute_tolerance=absolute_tolerance, relative_tolerance=relative_tolerance,
        emit_equations=emit_equations,
    )


def main(argv: list[str] | None = None) -> int:
    def load_rows(storage, args):
        options = {"pdf_hash": args.pdf_hash, "retry": args.retry}
        if args.stock_code:
            options["stock_code"] = args.stock_code
        return storage.get_audit_pass_reports(**options)

    def save_row(storage, row, result, args, retry_failure=False):
        options = {"allow_any_stage": True} if args.pdf_hash or (args.retry and not retry_failure) else {}
        storage.store_statement_digestion("balance_sheet", row, result, **options)

    return run_digest_cli(
        "balance_sheet", check_report, load_rows, save_row, argv,
        description=__doc__, absolute_tolerance=DEFAULT_ABSOLUTE_TOLERANCE,
        relative_tolerance=DEFAULT_RELATIVE_TOLERANCE,
        retry_help="Retry reports at the BalanceErr stage",
        storage_class=LineItemStorage,
    )


if __name__ == "__main__":
    raise SystemExit(main())
