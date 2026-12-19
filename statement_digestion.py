"""Orchestrate statement parsing, validation, serialization, and CLI digestion."""

from decimal import Decimal
from statement_tolerance import DEFAULT_ABSOLUTE_TOLERANCE, DEFAULT_RELATIVE_TOLERANCE
from statement_parsing import (
    clean_cell_text, select_amount_column,
)
from statement_pipeline import digest_statement
from digest_cli import run_digest_cli
from line_item_storage import LineItemStorage
from shifted_amounts import resolve_shifted_amounts
from statement_models import Equation, ParsedStatement
from statement_parser_policy import (
    BalanceSheetParsingPolicy, IncomeCashFlowParsingPolicy, SKIP_ROW, has_numeric_amount,
)
from statement_serialization import serialize_statement_items
from statement_validation import evaluate_equation, check_required_items, check_parent_totals
from statement_validation import EquationCheckingPolicy
from item_id_utils import item_id_parent


def parse_statement(markdown, chart, statement_type, reporting_date=None, *, pdf_hash=None,
                    stock_code=None):
    """Parse every statement family through one row/amount/accumulation loop."""
    state = ParsedStatement()
    balance_sheet = statement_type == "balance_sheet"
    policy_class = (BalanceSheetParsingPolicy if balance_sheet
                    else IncomeCashFlowParsingPolicy)
    policy = policy_class(state, chart, statement_type, pdf_hash=pdf_hash, stock_code=stock_code)
    in_statement_body = False
    matched_rows = {}
    for row in policy.rows(markdown, reporting_date):
        amount_column = select_amount_column(row.cells, row.amount_column)
        if not in_statement_body:
            in_statement_body = has_numeric_amount(row.cells, amount_column)
        item_id = policy.resolve_item_id(row)
        if item_id is None:
            if in_statement_body:
                policy.handle_unmapped(row)
            continue
        if not balance_sheet and any(clean_cell_text(cell) for cell in row.cells[amount_column:]):
            matched_rows.setdefault(item_id, []).append((row.line, row.original_label, None))
        if len(row.cells) <= amount_column:
            state.issues.append(f"Line {row.line}: missing {policy.missing_amount_description} for {row.label}")
            # Preserve the old balance-sheet behavior for a malformed final row.
            row.is_final_total = False
            continue
        try:
            amount = policy.read_amount(row, item_id, amount_column)
        except ValueError as error:
            state.issues.append(f"Line {row.line}: {row.label}: {error}")
            continue
        # A balance-sheet heading may map to the same item as its subtotal.
        if balance_sheet and amount:
            matched_rows.setdefault(item_id, []).append((row.line, row.original_label, amount))
        if amount is SKIP_ROW or not policy.accumulate(row, item_id, amount):
            continue
        if amount is not None and row.amount_column == 2 and amount_column == 1:
            state.shifted_items.add(item_id)
        if (amount is not None and row.amount_column == amount_column == 2 and len(row.cells) >= 4
                and not clean_cell_text(row.cells[1]) and not clean_cell_text(row.cells[-1])):
            state.ambiguous_rows[item_id] = row.line
    for item_id, matches in matched_rows.items():
        if len(matches) > 1 and (not balance_sheet or len({amount for _, _, amount in matches}) > 1):
            locations = ", ".join(f"line {line} ({label})" for line, label, _ in matches)
            state.issues.append(f"Multiple rows match item ID {item_id}: {locations}")
    return state


class _IncomeCashFlowPolicy(EquationCheckingPolicy):
    """Default statement policies; callers continue to supply their equation builder."""

    include_statement = True
    validate_stock_code = True
    require_numeric_amounts = True

    def __init__(self, required_ids, equation_builder, required_amount_ids,
                 required_item_exceptions, source_equation_exceptions):
        self.required_ids = required_ids
        self.equation_builder = equation_builder
        self.required_amount_ids = required_amount_ids
        self.required_item_exceptions = required_item_exceptions
        self.source_equation_exceptions = source_equation_exceptions

    def parse(self, markdown, row, chart, statement):
        return parse_statement(markdown, chart, statement, row.get("reporting_date"),
                               pdf_hash=row["pdf_hash"], stock_code=row.get("stock_code"))

    def prepare(self, state, row, chart, result, absolute_tolerance, relative_tolerance):
        statement = result["statement"]
        if (statement == "income_statement"
                and 'is.TotalRevenue' in state.amounts
                and state.amounts['is.TotalRevenue'] in (None, Decimal(0))):
            revenue_children = [
                item_id for item_id in state.amounts
                if item_id_parent(item_id) == 'is.TotalRevenue'
            ]
            if revenue_children:
                state.amounts['is.TotalRevenue'] = sum(
                    (state.amounts[item_id] or Decimal(0) for item_id in revenue_children),
                    Decimal(0),
                )
                state.derived_items.add('is.TotalRevenue')
        equations = self.equation_builder(state, result)
        excluded_equations = set(self.source_equation_exceptions)
        if excluded_equations:
            equations = [equation for equation in equations
                         if (equation.name, equation.target) not in excluded_equations]
            result["checks"].append({"check": "source_report_equation_exception",
                                     "pdf_hash": row["pdf_hash"],
                                     "excluded_equations": [
                                         {"check": name, "item_id": item_id}
                                         for name, item_id in sorted(excluded_equations)],
                                     "passed": True})
        return equations

    def check_required(self, state, row, chart, result):
        stock_code = str(row.get("stock_code"))
        check_required_items(result, state, stock_code, self.required_ids,
                             self.required_item_exceptions, self.required_amount_ids)

    def adjust_equations(self, state, row, chart, result, equations,
                         absolute_tolerance, relative_tolerance):
        adjustments = resolve_shifted_amounts(
            state.amounts,
            [equation for equation in equations if not equation.is_advisory(state.derived_items)],
            state.ambiguous_rows,
            state.shifted_items,
            self.required_ids,
            absolute_tolerance,
            relative_tolerance,
        )
        if adjustments:
            result["column_adjustments"] = [{
                "item_id": adjustment.item_id,
                "line": adjustment.line,
                "parent_id": adjustment.parent_id,
                "excluded_amount": str(adjustment.excluded_amount),
                "sum_with": str(adjustment.sum_with),
                "sum_without": str(adjustment.sum_without),
                "reason": "Only this ambiguous shifted-row omission reconciles without breaking passing equations",
            } for adjustment in adjustments]

    def serialize(self, state, chart, statement, multiplier):
        return serialize_statement_items(state, chart, statement, multiplier)


def check_statement(row, chart, statement, required_ids, equation_builder, *,
                    absolute_tolerance=DEFAULT_ABSOLUTE_TOLERANCE, relative_tolerance=DEFAULT_RELATIVE_TOLERANCE,
                    required_amount_ids=(), required_item_exceptions=(),
                    source_equation_exceptions=(), emit_equations=False):
    """Digest an income or cash-flow statement through the common pipeline."""
    return digest_statement(
        row, chart, statement,
        policy=_IncomeCashFlowPolicy(required_ids, equation_builder, required_amount_ids,
                                     required_item_exceptions, source_equation_exceptions),
        absolute_tolerance=absolute_tolerance, relative_tolerance=relative_tolerance,
        emit_equations=emit_equations,
    )

def run_cli(statement_type, check_report, argv=None):
    def load_rows(storage, args):
        options = {"pdf_hash": args.pdf_hash, "retry": args.retry}
        if args.stock_code:
            options["stock_code"] = args.stock_code
        return storage.get_statement_markdown(statement_type, **options)

    def save_row(storage, row, result, args, retry_failure=False):
        options = {"allow_any_stage": True} if args.pdf_hash or (args.retry and not retry_failure) else {}
        storage.store_statement_digestion(statement_type, row, result, **options)

    return run_digest_cli(
        statement_type, check_report, load_rows, save_row, argv,
        description=f"Validate and digest {statement_type} reports",
        absolute_tolerance=DEFAULT_ABSOLUTE_TOLERANCE, relative_tolerance=DEFAULT_RELATIVE_TOLERANCE,
        retry_help=f"Retry reports at the {statement_type.replace('_', '-')} error stage",
        storage_class=LineItemStorage,
    )
