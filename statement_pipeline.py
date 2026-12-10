"""Shared metadata, parsing, validation, and serialization lifecycle for statements."""

from typing import Protocol
import re

from statement_metadata import check_report_metadata
from statement_models import Equation, ParsedStatement


class StatementDigestionPolicy(Protocol):
    """Family-specific steps; each pipeline invocation owns its parsed state.

    prepare runs before required-item checks so a family can perform repairs
    or early column adjustments. check_equations may adjust amounts later when
    its reconciliation policy requires the already-built equations.
    """

    include_statement: bool
    validate_stock_code: bool
    require_numeric_amounts: bool

    def parse(self, markdown, row, chart, statement) -> ParsedStatement: ...

    def prepare(self, state, row, chart, result, absolute_tolerance,
                relative_tolerance) -> list[Equation] | None: ...

    def check_required(self, state, row, chart, result) -> None: ...

    def check_equations(self, state, row, chart, result, equations,
                        absolute_tolerance, relative_tolerance, emit_equations) -> None: ...

    def serialize(self, state, chart, statement, multiplier) -> list[dict]: ...


def digest_statement(row, chart, statement, *, policy: StatementDigestionPolicy,
                     absolute_tolerance, relative_tolerance, emit_equations=False):
    """Run the common lifecycle without imposing one statement family's rules."""
    result = {
        "pdf_hash": row["pdf_hash"], "passed": False, "issues": [], "checks": [],
        "unmapped_rows": [], "items": [],
        "tolerance": {
            "absolute_statement_units": str(absolute_tolerance),
            "relative": str(relative_tolerance),
        },
    }
    if policy.include_statement:
        result["statement"] = statement
        result["_stock_code"] = row.get("stock_code")
    metadata_row = {**row, "balance_sheet": row.get(statement)}
    if statement != "balance_sheet":
        metadata_row["fallback_balance_sheet"] = (
            row.get("fallback_balance_sheet") or row.get("balance_sheet")
        )
    markdown, multiplier = check_report_metadata(metadata_row, result)
    result["issues"] = [issue.replace("balance_sheet", statement) for issue in result["issues"]]
    if (policy.validate_stock_code and row.get("stock_code")
            and not re.fullmatch(r"\d{6}", str(row["stock_code"]))):
        result["issues"].append("Invalid stock_code")
    state = policy.parse(markdown, row, chart, statement)
    result["issues"].extend(state.issues)
    equations = policy.prepare(state, row, chart, result, absolute_tolerance, relative_tolerance)
    result["unmapped_rows"] = state.unmapped_rows
    if state.unmapped_rows:
        statement_label = "balance-sheet" if statement == "balance_sheet" else statement
        result["issues"].append(f"Unmapped {statement_label} rows: {len(state.unmapped_rows)}")
    if policy.require_numeric_amounts and not any(amount is not None for amount in state.amounts.values()):
        result["issues"].append("No numeric statement amounts")
    policy.check_required(state, row, chart, result)
    policy.check_equations(state, row, chart, result, equations,
                           absolute_tolerance, relative_tolerance, emit_equations)
    result["items"] = policy.serialize(state, chart, statement, multiplier)
    result["passed"] = not result["issues"]
    result.pop("_stock_code", None)
    return result
