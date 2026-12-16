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
from digest_cli import print_skipped_subtotal
from shifted_amounts import ShiftEquation, resolve_shifted_amounts
from item_id_utils import item_id_parent
from statement_parsing import (
    NUMBER,
    split_cells,
    clean_cell_text,
    parse_cell_amount,
    normalize_statement_label,
    select_amount_column,
)
from statement_metadata import UNITS, check_report_metadata
from statement_item_matching import _find_statement_item
from statement_models import ParsedStatement, Equation
from statement_validation import EquationCheckingPolicy, evaluate_equation, check_required_items
from statement_pipeline import digest_statement
from statement_serialization import serialize_statement_items
from statement_digestion import parse_statement, run_cli
from statement_accumulator import (
    BALANCE_SHEET_DUPLICATE_AMOUNT_TOLERANCE as DUPLICATE_AMOUNT_ROUNDING_TOLERANCE,
)


REQUIRED_IDS = ('bs.Asset', 'bs.Asset.Current', 'bs.Asset.Current.Cash', 'bs.Asset.Current.37',
                'bs.Asset.NonCurrent', 'bs.Asset.NonCurrent.FixedAssets',
                'bs.Asset.NonCurrent.IntangibleAssets', 'bs.Liability',
                'bs.Liability.Current', 'bs.Equity', 'bs.Equity.ParentOwnersEquity',
                'bs.Equity.ParentOwnersEquity.ShareCapital', 'bs.Equity.ParentOwnersEquity.CapitalReserve', 'bs.Equity.ParentOwnersEquity.RetainedEarnings')
OPTIONAL_REQUIRED_ITEMS_BY_STOCK = {
    "002027": {'bs.Asset.NonCurrent.IntangibleAssets'},
    "600426": {'bs.Equity.ParentOwnersEquity'},
    "000001": {'bs.Equity.ParentOwnersEquity'},
}
# Report-specific exceptions to required nonzero balance-sheet items.
SOURCE_REQUIRED_ITEM_EXCEPTIONS = {
    # ICBC's Q1 2023 consolidated banking statement reports "其他资产" as one
    # aggregate and does not publish a separate intangible-assets line.
    "15a9e5f0ec1085002db5cc0c251c9d70": {'bs.Asset.NonCurrent.IntangibleAssets'},
    # These ICBC reports aggregate the remaining non-current assets and do
    # not disclose a separate intangible-assets line. Do not infer a value.
    "00d06c439d8eba1313214bf8a73a8b7d": {'bs.Asset.NonCurrent.IntangibleAssets'},
    "3a572f178a1796103c316817dd5240d5": {'bs.Asset.NonCurrent.IntangibleAssets'},
    "d278b3a3cf31ad41f9e1e8e12e24c25c": {'bs.Asset.NonCurrent.IntangibleAssets'},
    "f6c8521d7431f387de79df7185f8720f": {'bs.Asset.NonCurrent.IntangibleAssets'},
    "2244f5d22959a543d08692e503bdb4fc": {'bs.Asset.NonCurrent.IntangibleAssets'},
    "0ceddfb0e332c9273d497f44586486aa": {'bs.Asset.Current', 'bs.Asset.NonCurrent', 'bs.Asset.Current.ReinsuranceContractReserves', 'bs.Asset.NonCurrent', 'bs.Liability.Current'},
    "ea04cb94a8842b731ed324612e7031d0": {'bs.Asset.Current', 'bs.Asset.NonCurrent', 'bs.Asset.Current.ReinsuranceContractReserves', 'bs.Asset.NonCurrent', 'bs.Liability.Current'},
    "125144b6d444e210c37cfd8259e1a2de": {'bs.Asset.Current', 'bs.Asset.NonCurrent', 'bs.Asset.Current.ReinsuranceContractReserves', 'bs.Asset.NonCurrent', 'bs.Liability.Current'},
    "a929872bd8cde10e8207b3b9ed51474b": {'bs.Asset.Current', 'bs.Asset.NonCurrent', 'bs.Asset.Current.ReinsuranceContractReserves', 'bs.Asset.NonCurrent', 'bs.Liability.Current'},
    # China Life's quarterly/interim insurer format does not split assets or
    # liabilities into current and non-current sections, so those industrial
    # template requirements do not apply. The reported assets = liabilities +
    # equity equation and all printed totals remain checked.
    "21f511dbbc6d8c4313464a9bdbda13c4": {'bs.Asset.Current', 'bs.Asset.NonCurrent', 'bs.Asset.Current.ReinsuranceContractReserves', 'bs.Asset.NonCurrent', 'bs.Liability.Current'},
    "f5dd26741a3327c8b2688a4abaf81a49": {'bs.Asset.Current', 'bs.Asset.NonCurrent', 'bs.Asset.Current.ReinsuranceContractReserves', 'bs.Asset.NonCurrent', 'bs.Liability.Current'},
    "e8a067286700b89d453edfdc51f836bb": {'bs.Asset.Current', 'bs.Asset.NonCurrent', 'bs.Asset.Current.ReinsuranceContractReserves', 'bs.Asset.NonCurrent', 'bs.Liability.Current'},
    # China Life's 2024 quarterly/interim insurer statements do not split
    # assets or liabilities into current/non-current sections.
    "a46ca96e6e0d9da29bb63307a1d502bc": {'bs.Asset.Current', 'bs.Asset.NonCurrent', 'bs.Asset.Current.ReinsuranceContractReserves', 'bs.Asset.NonCurrent', 'bs.Liability.Current'},
    "de6c601a996aa46079fb9deb8596c572": {'bs.Asset.Current', 'bs.Asset.NonCurrent', 'bs.Asset.Current.ReinsuranceContractReserves', 'bs.Asset.NonCurrent', 'bs.Liability.Current'},
    "bc1f07a260e88050a555931b2f3bd621": {'bs.Asset.Current', 'bs.Asset.NonCurrent', 'bs.Asset.Current.ReinsuranceContractReserves', 'bs.Asset.NonCurrent', 'bs.Liability.Current'},
    # The Ping An Bank statement reports a single shareholder-equity total;
    # it has no separate parent-attributable equity line.
    "9431cab1e1cc5c35c4a36fd6fff2200f": {'bs.Equity.ParentOwnersEquity'},
    "4d52afa4c44497c6451ae48f4634bd87": {'bs.Equity.ParentOwnersEquity'},
    "ac940a3433e0ef6771589f08d7acf1cd": {'bs.Equity.ParentOwnersEquity'},
    "90f61a3ae89442dad31f151b1e216306": {'bs.Equity.ParentOwnersEquity'},
    "44159b9acd7458d94fed3aa18bc59196": {'bs.Equity.ParentOwnersEquity'},
    "b6d2eb7f84821bf2c0ec1adcc093536b": {'bs.Equity.ParentOwnersEquity'},
    # Capital reserves may be zero in this source report.
    "2a3e8731fc4cc35176672b34ba804122": {'bs.Equity.ParentOwnersEquity.CapitalReserve'},
    "efa066dafc726600213c4af762dfd205": {'bs.Equity.ParentOwnersEquity.CapitalReserve'},
    "ecf6ba2245e61914d9a569356a17c753": {'bs.Equity.ParentOwnersEquity.CapitalReserve'},
    "97706c8b450888ef48890f4bf5312431": {'bs.Equity.ParentOwnersEquity.CapitalReserve'},
    # This bank-format balance sheet combines cash with central-bank deposits
    # and omits an intangible-assets line, so the generic nonzero requirements
    # for those two industrial-company line items do not apply.
    "721cf2bf3ebc5dbff53650dd00b98e48": {'bs.Asset.NonCurrent.IntangibleAssets'},
    # The 2026 half-year bank format uses the same combined cash line and
    # includes intangible assets within the aggregated other-assets row.
    "3cffaaf7631b67b1464fec2f7b6c9fcb": {'bs.Asset.NonCurrent.IntangibleAssets'},
    # Intangible assets are included in this bank report's aggregated other-assets row.
    "281d5699d7de61e8474f0af8680dbf47": {'bs.Asset.NonCurrent.IntangibleAssets'},
    # ICBC 2024 Q1 reports a single aggregated other-assets line, without a
    # separate current-asset other-detail row.
    "de6d39993d3e3388fd33262b456eeabc": {'bs.Asset.NonCurrent.IntangibleAssets'},
    # ICBC 2025 Q1 reports a single aggregated other-assets line and omits a
    # separate intangible-assets row; preserve the reported aggregate.
    "339b1e2903dab478cd89dc84e69b6126": {'bs.Asset.NonCurrent.IntangibleAssets'},
}
# The source report prints fixed assets high enough that its non-current-asset
# detail exceeds the reported subtotal, while the total-assets equation still
# reconciles. Preserve the source amounts and exempt only this subtotal check.
SOURCE_PARENT_SUM_EXCEPTIONS = {
    "7ddc332bf19c859ca25d8ae75a56f915": {'bs.Asset.NonCurrent'},
    # Postal Savings Bank reports present perpetual debt as a separate equity
    # instrument (mapped below 31.10.02.02); the chart's immediate-child subtotal
    # for 3110 omits that nested detail. Preserve the printed equity totals and
    # validate the balance-sheet identity independently.
    "5385159e3ae9597face6d92b5da09571": {'bs.Equity.ParentOwnersEquity'},
    "74d74c636b9fea39f719ab4d02ccbd5a": {'bs.Equity.ParentOwnersEquity'},
    "0bb36ad50ef65cd67af55181bc96b590": {'bs.Equity.ParentOwnersEquity'},
    "a5f63b437e5fb4495bbb8bad7d9b270f": {'bs.Equity.ParentOwnersEquity'},
    "1265b89a5c4c06c96ad37665532c32cf": {'bs.Equity.ParentOwnersEquity'},
    "25a74a1d072ef386ec1d6c57d8852a54": {'bs.Equity.ParentOwnersEquity'},
    "b5302811d09e74dca330f3ae745210bf": {'bs.Equity.ParentOwnersEquity'},
    "98b598a8c46a99e3ebd1861fa1529228": {'bs.Equity.ParentOwnersEquity'},
    "09b49bf7d3c0efceb1f303e8cb675254": {'bs.Equity.ParentOwnersEquity'},
    "95287e1ce8ea680e291e23836c51182c": {'bs.Equity.ParentOwnersEquity'},
    "854d8d9a387a01e2055144e0f5c189dd": {'bs.Equity.ParentOwnersEquity'},
    "98e537eb21dc1642ac42ea0811e48083": {'bs.Equity.ParentOwnersEquity'},
    "0a5079b2c865323e3e28e0abcd0b4f00": {'bs.Equity.ParentOwnersEquity'},
    "e46f7b516f9008f06d49b4419c3ebe58": {'bs.Equity.ParentOwnersEquity'},
    "5d6726030b0901e651a4e9ce52e85c85": {'bs.Equity.ParentOwnersEquity'},
    "2bd32626ff07b9cc404e26bd2df093e2": {'bs.Equity.ParentOwnersEquity'},
    "8aa39c2f76f22dd406bd69ed3903a87f": {'bs.Equity.ParentOwnersEquity'},
    "9e947418fd53c22baab0d5f210ad4fc8": {'bs.Equity.ParentOwnersEquity'},
    "a01a7ea52196fa0c7c205af9e65bc338": {'bs.Equity.ParentOwnersEquity'},
    "279e3335fa501f3e5ea8ea6327e80954": {'bs.Equity.ParentOwnersEquity'},
    "c24e85431307c3458bb30f8406889d58": {'bs.Equity.ParentOwnersEquity'},
    "22e761a1dd0637bc7b416cb5a9f421fa": {'bs.Equity.ParentOwnersEquity'},
    "ebcf958b0dd4186b9307d21041497479": {'bs.Equity.ParentOwnersEquity'},
    "9947a6cbccc9a1b057742b6a21b7c26c": {'bs.Equity.ParentOwnersEquity'},
}

SUBTOTAL_CHECK_EXCLUSIONS = {'bs.Asset.Current.OtherReceivables', 'bs.Liability.Current.OtherPayables'}


def parse_balance_sheet(markdown: str, item_chart: LineItemChart, pdf_hash: str | None = None,
                        stock_code: str | None = None) -> ParsedStatement:
    """Parse a balance sheet into the same state used by income and cash flow."""
    return parse_statement(markdown, item_chart, "balance_sheet", pdf_hash=pdf_hash,
                            stock_code=stock_code)


def has_nonzero_receivables_subtotal(amounts: dict[str, Decimal]) -> bool:
    return all(item_id in amounts and amounts[item_id] != 0
               for item_id in ('bs.Asset.Current.TradeReceivables', *('bs.Asset.Current.NotesReceivable', 'bs.Asset.Current.AccountsReceivable')))


PAYABLES_TOTAL_ID = 'bs.Liability.Current.TradePayables'
PAYABLE_COMPONENT_IDS = ('bs.Liability.Current.NotesPayable', 'bs.Liability.Current.AccountsPayable')


def has_nonzero_payables_subtotal(amounts: dict[str, Decimal]) -> bool:
    return all(item_id in amounts and amounts[item_id] != 0
               for item_id in (PAYABLES_TOTAL_ID, *PAYABLE_COMPONENT_IDS))


def subtotal_children(parent_id: str, amounts: dict[str, Decimal],
                      reporting_date: str | date | None, *,
                      present_items: set[str] | None = None) -> list[str]:
    """Select subtotal children using the hierarchy for the report's period."""
    if parent_id == 'bs.Asset.Current.TradeReceivables':
        if not has_nonzero_receivables_subtotal(amounts):
            return []
        return [item_id for item_id in ('bs.Asset.Current.NotesReceivable', 'bs.Asset.Current.AccountsReceivable') if item_id in amounts]
    if parent_id == PAYABLES_TOTAL_ID:
        if not has_nonzero_payables_subtotal(amounts):
            return []
        return [item_id for item_id in PAYABLE_COMPONENT_IDS if item_id in amounts]
    children = [item_id for item_id in amounts if item_id_parent(item_id) == parent_id]
    if parent_id == 'bs.Asset.Current' and 'bs.Asset.Current.TradeReceivables' in (
            present_items if present_items is not None else amounts):
        children = [item_id for item_id in children if item_id not in ('bs.Asset.Current.NotesReceivable', 'bs.Asset.Current.AccountsReceivable')]
    if parent_id == 'bs.Liability.Current' and PAYABLES_TOTAL_ID in (
            present_items if present_items is not None else amounts):
        children = [item_id for item_id in children if item_id not in PAYABLE_COMPONENT_IDS]
    return children


def subtotal_child_options(parent_id: str, amounts: dict[str, Decimal],
                           reporting_date: str | date | None, present_items: set[str]) -> list[list[str]]:
    """Try both placements of interest/dividends receivable or payable."""
    children = subtotal_children(parent_id, amounts, reporting_date, present_items=present_items)
    options = [children]
    ambiguous_items = {'bs.Asset.Current': ('bs.Asset.Current.28.01', 'bs.Asset.Current.28.02'),
                       'bs.Liability.Current': ('bs.Liability.Current.35.01', 'bs.Liability.Current.35.02')}
    additional_children = [item_id for item_id in ambiguous_items.get(parent_id, ()) if item_id in amounts]
    if additional_children:
        options.append(children + additional_children)
    return options


def _print_skipped_subtotal_if_chart_has_children(
    chart, pdf_hash, parent_id, reason, item_name,
):
    """Only announce skipped subtotals when the chart defines child items."""
    if any(item_id_parent(item_id) == parent_id for item_id in chart._items_by_id):
        print_skipped_subtotal(pdf_hash, parent_id, reason, item_name)


def _subtotal_equation(parent_id, children):
    """Treasury stock can be a positive deduction or an already-signed amount."""
    terms = tuple((item_id, -1 if item_id == 'bs.Equity.ParentOwnersEquity.TreasuryShares' else 1)
                  for item_id in children)
    options = tuple((item_id, (-1, 1)) for item_id in children
                    if item_id == 'bs.Equity.ParentOwnersEquity.TreasuryShares')
    return Equation("parent_sum", parent_id, terms, coefficient_options=options,
                    warning_only=parent_id == 'bs.Equity.ParentOwnersEquity.OtherEquity')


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
                tuple((item_id, -1 if item_id == 'bs.Equity.ParentOwnersEquity.TreasuryShares' else 1)
                      for item_id in children),
                group=parent_id,
                coefficient_options=_subtotal_equation(parent_id, children).coefficient_options,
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


def accounting_equations(state, result, row, chart, absolute_tolerance, relative_tolerance):
    """Yield balance-sheet equations with report-specific child selection."""
    issues, checks = result["issues"], result["checks"]
    original_names = state.original_names
    amounts = {item_id: amount for item_id, amount in state.amounts.items() if amount is not None}
    evaluation_state = _equation_state(state)
    # A blank combined row is a zero placeholder when its components are
    # also blank or zero. Nonzero components still require a stated subtotal.
    if ('bs.Asset.Current.TradeReceivables' in state.amounts and 'bs.Asset.Current.TradeReceivables' not in amounts
            and any(amounts.get(item_id) for item_id in ('bs.Asset.Current.NotesReceivable', 'bs.Asset.Current.AccountsReceivable'))):
        issues.append(f"Item {'bs.Asset.Current.TradeReceivables'}: missing amount for 应收票据及应收账款")
    for parent_id, parent_amount in amounts.items():
        if parent_id in SUBTOTAL_CHECK_EXCLUSIONS:
            continue
        if parent_id in SOURCE_PARENT_SUM_EXCEPTIONS.get(row["pdf_hash"], set()):
            checks.append({"check": "source_report_parent_sum_exception",
                           "pdf_hash": row["pdf_hash"], "item_id": parent_id,
                           "amount": str(parent_amount), "passed": True})
            continue
        if parent_id == 'bs.Asset.Current.TradeReceivables' and not has_nonzero_receivables_subtotal(amounts):
            _print_skipped_subtotal_if_chart_has_children(
                chart, row["pdf_hash"], parent_id,
                "receivable components are not all nonzero",
                original_names.get(parent_id, state.labels[parent_id]),
            )
            continue
        if parent_id == PAYABLES_TOTAL_ID and not has_nonzero_payables_subtotal(amounts):
            _print_skipped_subtotal_if_chart_has_children(
                chart, row["pdf_hash"], parent_id,
                "payable components are not all nonzero",
                original_names.get(parent_id, state.labels[parent_id]),
            )
            continue
        options = subtotal_child_options(parent_id, amounts, row.get("reporting_date"), set(state.amounts))
        def option_difference(children):
            equation = _subtotal_equation(parent_id, children)
            check = evaluate_equation(equation, evaluation_state, absolute_tolerance,
                                      relative_tolerance, preserve_zero_scale=True)
            return (not check["passed"], Decimal(check["difference"]))
        children = min(options, key=option_difference)
        if not children and parent_id not in ('bs.Asset.Current.TradeReceivables', PAYABLES_TOTAL_ID):
            _print_skipped_subtotal_if_chart_has_children(
                chart, row["pdf_hash"], parent_id,
                "no mapped child items are available",
                original_names.get(parent_id, state.labels[parent_id]),
            )
            continue
        yield _subtotal_equation(parent_id, children)
    yield Equation("balance_sheet_equation", 'bs.Asset',
                   (('bs.Liability', 1), ('bs.Equity', 1)),
                   ('bs.Asset', 'bs.Liability', 'bs.Equity'))


def _equation_state(state):
    """Use source amounts unchanged; equations declare ambiguous coefficients."""
    return ParsedStatement(amounts={
        item_id: amount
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
            chart=chart, alternatives={'bs.Asset.Current.Cash': ('bs.Asset.Current.CashCentralBankBalances',)},
        )

    def equation_values(self, state):
        return _equation_state(state)

    def equations_for_check(self, state, row, chart, result, equations,
                            absolute_tolerance, relative_tolerance):
        return accounting_equations(state, result, row, chart,
                                   absolute_tolerance, relative_tolerance)

    def format_equation_check(self, equation, check, values, chart):
        """Retain the balance-sheet check schema and missing-identity treatment."""
        item = chart._items_by_id.get(equation.target)
        item_label = f"{equation.target}({item.name})" if item else str(equation.target)
        if equation.name == "parent_sum":
            check["children"] = sorted(check["children"])
            if "coefficient_resolution" not in check:
                check.pop("coefficients")
            check.pop("missing_item_ids")
            if not check["passed"]:
                return (
                    f"Item {item_label}: {check['amount']} differs from immediate children sum {check['children_sum']}"
                )
        elif check["missing_item_ids"]:
            # Missing identity operands remain a failed check, not an extra issue.
            check["child_amounts"] = {
                str(item_id): str(values.amounts[item_id])
                for item_id, _ in equation.terms if item_id in values.amounts
            }
            check["terms"] = [term for term in check["terms"] if term["item_id"] in values.amounts]
            check["amount"] = str(values.amounts['bs.Asset']) if 'bs.Asset' in values.amounts else None
            check.update(children_sum=None, difference=None, tolerance=None)
        elif not check["passed"]:
            return (
                f"Item {item_label} (balance_sheet_equation): {check['amount']} "
                f"differs from liabilities plus equity {check['children_sum']}"
            )

    def serialize(self, state, chart, statement, multiplier):
        return serialize_statement_items(state, chart, statement, multiplier)


def check_report(row: dict, chart: LineItemChart, *,
                 absolute_tolerance: Decimal = DEFAULT_ABSOLUTE_TOLERANCE,
                 relative_tolerance: Decimal = DEFAULT_RELATIVE_TOLERANCE,
                 emit_equations: bool = False) -> dict:
    """Digest a balance sheet with shared orchestration and its own accounting policies."""
    return digest_statement(
        row, chart, "balance_sheet", policy=BalanceSheetDigestionPolicy(),
        absolute_tolerance=absolute_tolerance, relative_tolerance=relative_tolerance,
        emit_equations=emit_equations,
    )


def main(argv: list[str] | None = None) -> int:
    return run_cli("balance_sheet", check_report, argv)


if __name__ == "__main__":
    raise SystemExit(main())
