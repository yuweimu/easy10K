"""Report metadata validation and currency-unit detection shared by digesters."""

from datetime import date
from statement_parsing import AMOUNT_UNIT_PATTERN, clean_cell_text

UNITS = {"元": 1, "千元": 1000, "万元": 10000, "百万元": 1000000, "亿元": 100000000}


def check_report_metadata(row: dict, result: dict) -> tuple[str, int | None]:
    """Validate report metadata and determine the displayed currency unit."""
    issues = result["issues"]
    markdown = row.get("balance_sheet") or ""
    if not markdown.strip():
        issues.append("Missing balance_sheet Markdown")
    for field in ("stock_code", "reporting_date", "pdf_creation_date"):
        if not row.get(field):
            issues.append(f"Missing {field}")
    if row.get("reporting_date"):
        try:
            date.fromisoformat(str(row["reporting_date"]))
        except ValueError:
            issues.append("Invalid reporting_date")
    def caption_units(statement_markdown: str) -> set[str]:
        # Only read the statement caption. Per-share rows in an income
        # statement can say ``人民币元`` and must not conflict with the
        # statement-wide unit (for example, ``人民币百万元``).
        caption_lines = []
        for line in statement_markdown.splitlines():
            if line.lstrip().startswith("|"):
                break
            caption_lines.append(line)
        return set(AMOUNT_UNIT_PATTERN.findall(clean_cell_text("\n".join(caption_lines))))

    units = caption_units(markdown)
    # Income and cash-flow statements sometimes omit their unit even though
    # the balance sheet gives it. Reuse that unit only when this statement
    # has no unit caption of its own.
    if not units and row.get("fallback_balance_sheet"):
        fallback_units = caption_units(row["fallback_balance_sheet"])
        if len(fallback_units) == 1:
            units = fallback_units
    multiplier = UNITS[next(iter(units))] if len(units) == 1 else None
    result["amount_unit"] = next(iter(units)) if len(units) == 1 else None
    if multiplier is None:
        issues.append("Missing or conflicting currency unit")
    return markdown, multiplier

