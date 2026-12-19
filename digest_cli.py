"""Shared command-line orchestration for financial-statement digesters."""

import argparse
from collections.abc import Collection
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import re
import sys
from traceback import extract_tb

from exported_markdown import load_exported_statement_markdown


def nonnegative_decimal(value: str) -> Decimal:
    try:
        number = Decimal(value)
        if not number.is_finite() or number < 0:
            raise ValueError
        return number
    except (InvalidOperation, ValueError):
        raise argparse.ArgumentTypeError("Expected a finite nonnegative number") from None


def pdf_hash_argument(value: str) -> str:
    if not re.fullmatch(r"[0-9a-fA-F]{32}", value.strip()):
        raise argparse.ArgumentTypeError("Expected a 32-character hexadecimal PDF hash")
    return value.strip().lower()


def write_statement_items_file(statement: str, row: dict, result: dict) -> Path | None:
    """Write the digested statement items in the compact public JSON format."""
    stock_code = str(row.get("stock_code") or "").strip()
    reporting_date = str(row.get("reporting_date") or "").strip()
    if (not stock_code or not re.fullmatch(r"\d{6}", stock_code)
            or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", reporting_date)):
        return None
    suffix = {
        "balance_sheet": "bs",
        "income_statement": "is",
        "cash_flow_statement": "cf",
    }.get(statement)
    if suffix is None:
        return None

    items = []
    for item in result.get("items", []):
        amount = item.get("amount")
        if amount is None:
            continue
        items.append({
            "k": str(item["item_id"]),
            "v": float(Decimal(str(amount))),
            "original_name": item.get("original_name") or item.get("matched_name") or str(item["item_id"]),
            "matched_name": item.get("matched_name") or item.get("original_name") or str(item["item_id"]),
        })

    payload = {
        "pdf_hash": row.get("pdf_hash"),
        "stock_code": stock_code,
        "reporting_date": reporting_date,
        "items": items,
    }
    output_dir = Path(__file__).resolve().parent / "statement-items" / stock_code[-2:] / stock_code
    output_dir.mkdir(parents=True, exist_ok=True)
    pdf_hash = str(row.get("pdf_hash") or "").strip()
    if not re.fullmatch(r"[0-9a-fA-F]{32}", pdf_hash):
        return None
    output_path = output_dir / f"{stock_code}.{reporting_date}.{pdf_hash.lower()}.{suffix}.json"
    temporary_path = output_path.with_suffix(output_path.suffix + ".tmp")
    temporary_path.write_text(json.dumps(payload, ensure_ascii=False, indent=4) + "\n", encoding="utf-8")
    temporary_path.replace(output_path)
    return output_path


def _print_result(statement_family: str, row: dict, result: dict, storage=None) -> None:
    if result["passed"]:
        print(f"{row['pdf_hash']}: {statement_family} digestion PASS", flush=True)
    else:
        local_path = row.get("local_path")
        if not local_path and storage is not None:
            try:
                local_path = storage.get_digestion_pdf_path(row["pdf_hash"])
            except Exception:
                local_path = None
        if local_path:
            pdf_path = Path(local_path)
            if not pdf_path.is_absolute():
                pdf_path = Path(__file__).resolve().parent / pdf_path
            print(
                f"{row['pdf_hash']}: {statement_family} digestion failed for PDF: {pdf_path.resolve()}",
                file=sys.stderr,
                flush=True,
            )
        else:
            print(
                f"{row['pdf_hash']}: {statement_family} digestion failed; PDF file path unavailable",
                file=sys.stderr,
                flush=True,
            )
        report = {key: value for key, value in result.items() if key != "items"}
        if sys.stdout.isatty() and "issues" in report:
            fields = []
            for key, value in report.items():
                field = f"{json.dumps(key, ensure_ascii=False)}: {json.dumps(value, ensure_ascii=False)}"
                if key == "issues":
                    field = f"\033[91m{field}\033[0m"
                fields.append(field)
            output = "{" + ", ".join(fields) + "}"
        else:
            output = json.dumps(report, ensure_ascii=False)
        print(output, flush=True)


def _print_failed_statement_markdown(statement: str, row: dict, result: dict, chart=None) -> None:
    """Show failed source Markdown with rows implicated in validation highlighted."""
    if result.get("passed", True):
        return
    markdown = row.get(statement)
    if not isinstance(markdown, str) or not markdown.strip():
        return

    from statement_parsing import clean_cell_text, normalize_markdown_row_caption, parse_cell_amount, split_cells

    issue_lines = {entry["line"] for entry in result.get("unmapped_rows", [])}
    failed_item_ids = set()
    for issue in result.get("issues", []):
        if match := re.match(r"Line ([0-9]+):", issue):
            issue_lines.add(int(match[1]))
        elif match := re.match(r"(?:Item|Conflicting amounts for item) ([\w.]+)(?=[:(])", issue):
            failed_item_ids.add(match[1])
    for check in result.get("checks", []):
        if check.get("passed") is not False or check.get("warning"):
            continue
        failed_item_ids.update(check.get("failed_item_ids", ()))
        if "terms" in check:
            failed_item_ids.add(check["item_id"])
            failed_item_ids.update(term["item_id"] for term in check["terms"])
        elif check.get("check") == "included_detail":
            failed_item_ids.update((check["item_id"], check["parent_id"]))
    items = result.get("items", [])

    def matching_item(cells):
        label = clean_cell_text(cells[0])
        for item in items:
            if label != clean_cell_text(item.get("original_name") or ""):
                continue
            statement_amount = item.get("statement_amount")
            if statement_amount in (None, "None"):
                return item
            for cell in cells[1:]:
                try:
                    amount = parse_cell_amount(cell)
                except ValueError:
                    continue
                if amount is not None and amount == Decimal(statement_amount):
                    return item
        return None

    print(f"++++++++++++++++++++++++++++++   Extracted {statement} Markdown:", flush=True)
    lines = markdown.splitlines()
    number_width = max(3, len(str(len(lines))))
    chart_prefix = f"{chart.source_path.stem}." if chart is not None else ""
    for line_number, line in enumerate(lines, start=1):
        cells = split_cells(line) if line.strip().startswith("|") else []
        line = normalize_markdown_row_caption(line)
        item = matching_item(cells) if cells else None
        item_id = item["item_id"] if item is not None else None
        if item_id is None and len(cells) >= 2 and chart is not None:
            # Rows omitted from serialized amounts still have a chart hierarchy.
            candidates = chart.get_candidates(cells[0], statement)
            if len(candidates) == 1:
                item_id = candidates[0].item_id
        if item_id is not None:
            level = max(0, str(item_id).count(".") - 1)
            line = "        " * level + line + f" ({chart_prefix}{item_id})"
        if line_number in issue_lines or item_id in failed_item_ids:
            line = f"\033[91m{line}\033[0m"
        print(f"\033[90m{line_number:>{number_width}}\033[0m {line}", flush=True)


def is_insurance_company(code: str) -> bool:
    return code in {"601318", "601319", "601628"}

def is_banking_company(code: str) -> bool:
    return code in {
        "000001", "001227",
        "002142", "600000", "600015", "600016", "600036",
        "600919", "601398", "601288", "601988", "601229",
        "601166", "600000", "601998", "601818",
    }

def is_security_company(code: str) -> bool:
    return code in {"600030", "601688", "601901"}


def select_item_chart(stock_code):
    """Prefer the stock's industry chart, then match missing labels in the default."""
    from line_item_chart import LineItemChart

    stock_code = str(stock_code)
    if is_insurance_company(stock_code):
        filename = "insurance.txt"
    elif is_banking_company(stock_code):
        filename = "banking.txt"
    elif is_security_company(stock_code):
        filename = "securities.txt"
    else:
        return LineItemChart()
    return LineItemChart(Path(__file__).with_name("item-charts") / filename,
                         fallback=LineItemChart())


def print_equation(pdf_hash: str, item_id: str, item_name: str,
                   amount, terms: list[dict], total, difference, tolerance,
                   passed: bool, *, show_passed: bool = False, warning: bool = False,
                   derived_item_ids: Collection[str] = ()) -> None:
    """Print an equation, distinguishing inferred amounts from reported ones."""
    if passed and not show_passed:
        return None
    status = "PASS" if passed else "WARNING" if warning else "FAIL"
    color = {"PASS": "32", "WARNING": "33", "FAIL": "31"}[status]
    operator = "≈" if passed else "≠"

    def format_amount(value) -> str:
        return f"{Decimal(str(value)):,.2f}"

    def calculated_note(operand_id: str) -> str:
        return " [calculated]" if operand_id in derived_item_ids else ""

    formatted_amount = format_amount(amount)
    formatted_total = format_amount(total)
    formatted_terms = [
        {**term, "formatted_amount": format_amount(term["amount"]),
         "sign": "+" if int(term["coefficient"]) >= 0 else "-"}
        for term in terms
    ]
    amount_width = max(
        [len(formatted_amount), len(formatted_total)]
        + [len(term["formatted_amount"]) for term in formatted_terms]
    )
    lines = [f"{pdf_hash} item-equation"]
    lines.append(
        f"{formatted_amount:>{amount_width}}    ({item_name},{item_id}){calculated_note(item_id)}"
    )
    if formatted_terms:
        first, *remaining = formatted_terms
        lines.append(
            f"    {operator} {first['sign']} {abs(int(first['coefficient'])):>2} × "
            f"{first['formatted_amount']:>{amount_width}}    "
            f"({first['name']}, {first['item_id']}){calculated_note(first['item_id'])}"
        )
        lines.extend(
            f"      {term['sign']} {abs(int(term['coefficient'])):>2} × "
            f"{term['formatted_amount']:>{amount_width}}    "
            f"({term['name']}, {term['item_id']}){calculated_note(term['item_id'])}"
            for term in remaining
        )
    else:
        lines.append(f"    {operator} 0")
    lines.append(
        f"    = {formatted_total:>{amount_width}}    "
        f"(difference={format_amount(difference)}, "
        f"tolerance={format_amount(tolerance)}: {status})"
    )
    output = "\n".join(lines)
    print(f"\033[{color}m{output}\033[0m", flush=True)


def print_skipped_subtotal(pdf_hash: str, item_id: str, reason: str,
                           item_name: str | None = None) -> None:
    """Explain a deliberately skipped subtotal check in orange."""
    label = f"{item_name},{item_id}" if item_name else str(item_id)
    print(f"\033[33m{pdf_hash} subtotal check skipped for item {label}: {reason}\033[0m",
          flush=True)


def run_digest_cli(statement: str, check_report, load_rows, save_row, argv=None,
                   *, description: str, absolute_tolerance: Decimal,
                   relative_tolerance: Decimal, retry_help: str,
                   storage_class=None) -> int:
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--hash", dest="pdf_hash", type=pdf_hash_argument,
                        help="Process this hash regardless of stage")
    parser.add_argument("--stock_code", help="Process only reports for this stock code")
    parser.add_argument("--retry", action="store_true", help=retry_help)
    parser.add_argument("--equation", action="store_true",
                        help="Print every evaluated accounting equation")
    parser.add_argument("--absolute-tolerance", type=nonnegative_decimal,
                        default=absolute_tolerance)
    parser.add_argument("--relative-tolerance", type=nonnegative_decimal,
                        default=relative_tolerance)
    parser.add_argument("--dry-run", action="store_true",
                        help="Validate without writing to the database")
    args = parser.parse_args(argv)
    dry_run = getattr(args, "dry_run", False)
    succeeded = failures = 0

    if storage_class is None:
        from line_item_storage import LineItemStorage as storage_class

    with storage_class() as storage:
        try:
            rows = load_rows(storage, args)
        except Exception as error:
            print(f"Unable to load {statement}: {error}", file=sys.stderr)
            print("Summary: 0 succeeded, 1 failed", flush=True)
            return 1
        if args.pdf_hash and not rows:
            print(f"No report found for PDF hash {args.pdf_hash}", file=sys.stderr)
            print("Summary: 0 succeeded, 1 failed", flush=True)
            return 1

        for row in rows:
            chart = None
            try:
                requested = (statement,) if statement == "balance_sheet" else (statement, "balance_sheet")
                exported = load_exported_statement_markdown(row, *requested)
                source = "manual-edited" if statement in exported else "in-database"
                print(f"Digest {statement} {row['pdf_hash']} {row['stock_code']} {row['reporting_date']}:"
                      f" Markdown source: {source}", flush=True)
                if statement in exported:
                    row = {**row, statement: exported[statement]}
                if statement != "balance_sheet" and "balance_sheet" in exported:
                    row = {**row, "fallback_balance_sheet": exported["balance_sheet"]}
                chart = select_item_chart(row.get("stock_code", ""))
                result = check_report(
                    row,
                    chart,
                    absolute_tolerance=args.absolute_tolerance,
                    relative_tolerance=args.relative_tolerance,
                    emit_equations=args.equation,
                )
            except Exception as error:
                origin = " <- ".join(
                    f"{frame.filename}:{frame.lineno} ({frame.name})"
                    for frame in reversed(extract_tb(error.__traceback__, limit=-2))
                )
                result = {"pdf_hash": row["pdf_hash"], "statement": statement,
                          "passed": False, "issues": [f"Unable to check report: {error} [{origin}]"],
                          "checks": [], "items": [], "unmapped_rows": []}

            if not dry_run:
                try:
                    save_row(storage, row, result, args)
                    write_statement_items_file(statement, row, result)
                except Exception as error:
                    storage.close()
                    result["passed"] = False
                    result["issues"].append(f"Unable to save digestion: {error}")
                    try:
                        save_row(storage, row, result, args, retry_failure=True)
                    except Exception as retry_error:
                        print(f"{row['pdf_hash']}: unable to save failure: {retry_error}",
                              file=sys.stderr)
                        storage.close()

            if result["passed"]:
                succeeded += 1
            else:
                failures += 1
            _print_failed_statement_markdown(statement, row, result, chart)
            _print_result(statement, row, result, storage)

    print(f"Summary: {succeeded} succeeded, {failures} failed", flush=True)
    return int(failures > 0)
