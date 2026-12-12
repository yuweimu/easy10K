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


def digest_statement(db_report_digestion_row, chart,
                     statement_type, *, policy: StatementDigestionPolicy,
                     absolute_tolerance, relative_tolerance, emit_equations=False):
    """Run the common lifecycle without imposing one statement family's rules."""
    result = {
        "pdf_hash": db_report_digestion_row["pdf_hash"],
        "passed": False,
        "issues": [],
        "checks": [],
        "unmapped_rows": [],
        "items": [],
        "tolerance": {
            "absolute_statement_units": str(absolute_tolerance),
            "relative": str(relative_tolerance),
        },
    }
    if policy.include_statement:
        result["statement"] = statement_type
        result["_stock_code"] = db_report_digestion_row.get("stock_code")
    metadata_row = {**db_report_digestion_row, "balance_sheet": db_report_digestion_row.get(statement_type)}
    if statement_type != "balance_sheet":
        metadata_row["fallback_balance_sheet"] = (
            db_report_digestion_row.get("fallback_balance_sheet") or db_report_digestion_row.get("balance_sheet")
        )
    markdown, multiplier = check_report_metadata(metadata_row, result)
    result["issues"] = [issue.replace("balance_sheet", statement_type) for issue in result["issues"]]
    if (policy.validate_stock_code and db_report_digestion_row.get("stock_code")
            and not re.fullmatch(r"\d{6}", str(db_report_digestion_row["stock_code"]))):
        result["issues"].append("Invalid stock_code")
    parsed_statement = policy.parse(markdown, db_report_digestion_row, chart, statement_type)
    result["issues"].extend(parsed_statement.issues)
    equations = policy.prepare(parsed_statement, db_report_digestion_row, chart, result, absolute_tolerance, relative_tolerance)
    result["unmapped_rows"] = parsed_statement.unmapped_rows
    if parsed_statement.unmapped_rows:
        result["issues"].append(f"Unmapped {statement_type} rows: {len(parsed_statement.unmapped_rows)}")
    if policy.require_numeric_amounts and not any(amount is not None for amount in parsed_statement.amounts.values()):
        result["issues"].append("No numeric statement amounts")
    policy.check_required(parsed_statement, db_report_digestion_row, chart, result)
    policy.check_equations(parsed_statement, db_report_digestion_row, chart, result, equations,
                           absolute_tolerance, relative_tolerance, emit_equations)
    result["items"] = policy.serialize(parsed_statement, chart, statement_type, multiplier)
    result["passed"] = not result["issues"]
    result.pop("_stock_code", None)
    return result
