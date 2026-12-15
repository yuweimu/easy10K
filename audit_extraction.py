"""Audit completed database extractions or a PDF corpus, saving audit.json.

This is a screening tool, not a cell-by-cell certification of financial data.
"""
import argparse
from collections import Counter
from dataclasses import asdict
import json
from pathlib import Path
import re
import sys

from extract import (CHINESE_NOTE_SUFFIX, COMBINED_AMOUNT, STATEMENTS, ReportExtraction,
                     Statement, _statement_item_names, extract_report)
from line_item_storage import LineItemStorage
from exported_markdown import load_exported_markdown, markdown_source
from report_metadata import match_filename_reporting_date
from statement_parsing import normalize_statement_label, split_cells, table_width_issues

PROJECT_DIR = Path(__file__).resolve().parent
NUMBER = re.compile(r"(?<![\d.])[-−]?\d[\d,]*\.\d{2,}(?!\d)")


def audit_report(report: ReportExtraction, pdf_path: Path, *,
                 flagged: dict[str, tuple[set[int], Counter[str]]] | None = None) -> dict:
    """Check metadata, statement structure, boundaries, and decimal coverage."""
    entry = {"file": str(pdf_path), "issues": [], "statements": {}}
    for key in ("stock_code", "reporting_date"):
        entry[key] = getattr(report, key)
        if not entry[key]:
            entry["issues"].append("missing " + key)
    entry["title_reporting_date"] = report.title_reporting_date
    entry["balance_sheet_reporting_date"] = report.balance_sheet_reporting_date
    entry["reporting_dates_match"] = report.reporting_dates_match
    if (report.title_reporting_date and report.balance_sheet_reporting_date
            and report.title_reporting_date != report.balance_sheet_reporting_date):
        entry["issues"].append(
            f"reporting_date sources disagree: title {report.title_reporting_date}, "
            f"balance sheet {report.balance_sheet_reporting_date}"
        )
    expected = match_filename_reporting_date(pdf_path.stem)
    if expected and report.reporting_date and report.reporting_date != expected:
        entry["issues"].append(
            f"reporting_date {report.reporting_date} differs from filename expected {expected}"
        )
    for key in dict.fromkeys(STATEMENTS.values()):
        statement = getattr(report, key)
        if statement is None:
            entry["issues"].append("missing " + key)
            continue
        issue_count = len(entry["issues"])
        text_numbers = Counter(NUMBER.findall(statement.text))
        row_numbers = Counter(NUMBER.findall(" ".join(" ".join(row) for row in statement.rows)))
        missing_numbers = text_numbers - row_numbers
        total_sum = sum(text_numbers.values())
        missing_sum = sum(missing_numbers.values())
        entry["statements"][key] = {
            "pages": statement.pages, "rows": len(statement.rows),
            "column_counts": sorted(set(map(len, statement.rows))),
            "source_decimal_sum": total_sum, "missing_decimal_sum": missing_sum,
            "missing_decimal_examples": list(missing_numbers)[:8],
        }
        if len(statement.rows) < 10:
            entry["issues"].append(f"{key}{statement.pages}: too few rows ({len(statement.rows)})")
        if len(statement.pages) > 10:
            entry["issues"].append(f"{key}{statement.pages}: unusually long")
        missing_decimals = missing_sum >= max(3, total_sum * .05)
        if missing_decimals:
            entry["issues"].append(f"{key}{statement.pages}: decimals missing from rows ({missing_sum}/{total_sum}) {missing_numbers}")
        width_issues = table_width_issues(statement.rows)
        for row_number, expected_width, actual_width in width_issues:
            entry["issues"].append(
                f"{key}{statement.pages}: row {row_number} has {actual_width} columns; "
                f"expected {expected_width}"
            )
        source_lines = statement.text.splitlines()
        missing_label_lines = _missing_source_label_lines(statement, key, source_lines)
        if missing_label_lines:
            examples = [re.sub(r"\s+", " ", source_lines[number]).strip()
                        for number in sorted(missing_label_lines)[:8]]
            remaining = len(missing_label_lines) - len(examples)
            suffix = f" (+{remaining} more)" if remaining else ""
            entry["issues"].append(
                f"{key}{statement.pages}: source labels missing from Markdown: "
                f"{examples}{suffix}"
            )
        if flagged is not None and len(entry["issues"]) > issue_count:
            flagged[key] = ({number for number, _, _ in width_issues},
                            missing_numbers if missing_decimals else Counter())
    return entry


def _missing_decimal_rows(statement: Statement, missing: Counter[str]) -> tuple[set[int], list[str]]:
    """Find extracted counterparts and keep source evidence for unmatched rows."""
    if not missing:
        return set(), []

    by_label: dict[str, list[tuple[int, Counter[str]]]] = {}
    for number, cells in enumerate(statement.rows, 1):
        if cells and (label := normalize_statement_label(cells[0])):
            by_label.setdefault(label, []).append((number, Counter(NUMBER.findall(" ".join(cells[1:])))))

    implicated = set()
    source_lines = []
    located = Counter()
    for source in statement.source_rows:
        cells = [re.sub(r"\s+", " ", cell).strip() for cell in source.get("cells", [])]
        if not cells:
            continue
        amounts = Counter(NUMBER.findall(" ".join(cells[1:])))
        if not amounts.keys() & missing.keys():
            continue
        matches = by_label.get(normalize_statement_label(cells[0]), [])
        if len(matches) > 1:
            matches = [match for match in matches if match[1] & amounts]
        if len(matches) == 1:
            number, extracted = matches[0]
            if missing_here := (amounts - extracted) & missing:
                implicated.add(number)
                located.update(missing_here)
        else:
            located.update(amounts & missing)
            row_text = " | ".join(cell.replace("|", "\\|") for cell in cells)
            source_lines.append(f"Page {source.get('page_number', '?')}: | {row_text} |")
    # Completely dropped rows (and older saved extractions) may not have PDF
    # table cells to match. Show the source text, not an unrelated Markdown row.
    unresolved = (missing - located).keys()
    if unresolved:
        source_lines.extend(line.strip() for line in statement.text.splitlines()
                            if unresolved & set(NUMBER.findall(line)))
    return implicated, source_lines


def _missing_source_label_lines(statement: Statement, family: str, lines: list[str], *,
                                include_label_only: bool = False) -> set[int]:
    """Locate source-text labels absent from the extracted table's label column."""
    def normalized_label(value: str) -> str:
        return normalize_statement_label(value.replace("＊", "*"))

    markdown_labels = {normalized_label(row[0]) for row in statement.rows if row}
    known_labels = {normalized_label(name) for name in _statement_item_names(family)}
    # A saved PDF source row can itself be a fragment. Only chart labels and
    # Markdown labels are candidates for a complete cross-line match.
    complete_labels = known_labels | markdown_labels
    wrapped_labels: dict[str, set[str]] = {}
    for source in statement.source_rows:
        if cells := source.get("cells"):
            label = normalized_label(cells[0])
            known_labels.add(label)
            fragments = cells[0].splitlines()
            if len(fragments) > 1:
                for fragment in fragments:
                    wrapped_labels.setdefault(normalized_label(fragment), set()).add(label)

    page_furniture = re.compile(r"(?:\d+\s*[/／]\s*\d+|20\d{2}\s*年.*报告(?:全文)?)")
    continuation_lines = set()
    missing_lines = set()
    for index, line in enumerate(lines):
        if index in continuation_lines:
            continue
        label_text = line.strip()
        label = normalized_label(label_text)
        if not label or label in markdown_labels:
            continue
        # A line that normalizes to a known item by itself has no additional
        # table fields, so it is not an audit issue. It can still be highlighted
        # as a warning when printing source text for review.
        if label in known_labels:
            if include_label_only:
                missing_lines.add(index)
            continue
        # For populated lines, strip trailing values and note references before matching.
        if label not in wrapped_labels:
            fields = label_text.split()
            end = len(fields)
            while end and COMBINED_AMOUNT.fullmatch(fields[end - 1]):
                end -= 1
            if end == len(fields):
                continue
            label_text = CHINESE_NOTE_SUFFIX.sub("", " ".join(fields[:end])).strip()
            # A whitespace-separated note number may have been stripped with the values.
            label_text = re.sub(r"\s+[一二三四五六七八九十]+[、.．]$", "", label_text)
            # Amount-only lines, note references and column headers are not labels.
            if not re.search(r"[\u3400-\u9fff]", label_text):
                continue
            if (re.fullmatch(r"[一二三四五六七八九十]+[、.．\d ]*|项\s*目|科\s*目|附\s*注", label_text)
                    or label_text.startswith(("编制单位", "金额单位", "单位", "币种"))
                    or re.match(r"\d{4}\s*年", label_text)):
                continue
            label = normalized_label(label_text)
            # A page break can put the amounts on the first line and the
            # rest of the label after the footer and repeated report heading.
            if label and label not in complete_labels and any(
                    name.startswith(label) for name in complete_labels):
                for next_index in range(index + 1, len(lines)):
                    fragment = lines[next_index].strip()
                    if not fragment or page_furniture.fullmatch(fragment):
                        continue
                    joined = normalized_label(label_text + fragment)
                    if joined in complete_labels:
                        label = joined
                        continuation_lines.add(next_index)
                    break
        if label and label not in markdown_labels and not (wrapped_labels.get(label, set()) & markdown_labels):
            missing_lines.add(index)
    return missing_lines


def _source_line_as_markdown_row(line: str) -> str:
    """Render aligned source-text columns as a compact Markdown-style row."""
    fields = [field.strip() for field in re.split(r"\s{2,}", line.strip()) if field.strip()]
    trailing_amount = re.compile(
        r"\s+(?P<amount>(?:[-—–－]|\(?[+\-−]?\d[\d,]*(?:\.\d+)?\)?))$"
    )
    amounts = []
    while fields:
        if CHINESE_NOTE_SUFFIX.fullmatch(" " + fields[-1]):
            break
        if COMBINED_AMOUNT.fullmatch(fields[-1]):
            amounts.insert(0, fields.pop())
            continue
        match = trailing_amount.search(fields[-1])
        if not match:
            break
        amounts.insert(0, match["amount"])
        remainder = fields[-1][:match.start()].strip()
        if remainder:
            fields[-1] = remainder
        else:
            fields.pop()
    fields.extend(amounts)
    return "|" + "  |  ".join(fields) + "|"


def _print_flagged_markdown(report: ReportExtraction,
                            flagged: dict[str, tuple[set[int], Counter[str]]], *,
                            verbose: bool = False) -> None:
    use_color = sys.stdout.isatty()

    def highlight(line: str) -> str:
        return f"\033[96m{line}\033[0m" if use_color else line

    def highlight_missing_label(line: str, *, blocking: bool) -> str:
        color = "91" if blocking else "93"
        return f"\033[{color}m{line}\033[0m" if use_color else line

    statement_keys = dict.fromkeys(STATEMENTS.values()) if verbose else flagged
    for key in statement_keys:
        statement = getattr(report, key)
        if statement is None:
            if verbose:
                print(f"Saved PDF text ({key}.text): unavailable in extraction_report", flush=True)
            continue
        width_rows, missing = flagged.get(key, (set(), Counter()))
        decimal_rows, source_lines = _missing_decimal_rows(statement, missing)
        if report_rows := width_rows | decimal_rows:
            # The Markdown renderer inserts one separator after its first row.
            lines = statement.markdown().splitlines()
            row_start = len(lines) - len(statement.rows) - 1
            for number in report_rows:
                index = row_start + number - 1 + (number > 1)
                lines[index] = highlight(lines[index])
            markdown = "\n".join(lines)
        else:
            markdown = statement.markdown().rstrip("\n")
        print(f"--------------------   Extracted {key} Markdown:\n{markdown}", flush=True)
        lines = statement.text.splitlines(keepends=True)
        blocking_missing_labels = _missing_source_label_lines(statement, key, lines)
        missing_labels = _missing_source_label_lines(
            statement, key, lines, include_label_only=True,
        )
        for index in sorted(missing_labels, reverse=True):
            line = lines[index].rstrip("\r\n")
            line_ending = lines[index][len(line):] or "\n"
            blocking = index in blocking_missing_labels
            lines[index] = highlight_missing_label(line, blocking=blocking) + line_ending
            markdown_row = _source_line_as_markdown_row(line)
            lines.insert(index + 1, highlight_missing_label(markdown_row, blocking=blocking) + "\n")
        source_text = "".join(lines)
        print(f"Saved PDF text ({key}.text):\n{source_text}",
              end="" if source_text.endswith("\n") else "\n", flush=True)
        if source_lines:
            print("PDF source evidence for missing decimals not located in Markdown:", flush=True)
            for line in source_lines:
                print(highlight(line), flush=True)
        if missing and not (decimal_rows or source_lines):
            print("Missing decimals could not be located in a specific Markdown row.", flush=True)


def load_cached_report(path: Path) -> ReportExtraction:
    """Load saved extraction data, including older results without pdf_hash."""
    return load_report_json(path.read_text(encoding="utf-8"))


def load_report_json(payload: str) -> ReportExtraction:
    """Reconstruct statement objects from a saved extraction JSON payload."""
    data = json.loads(payload)
    # Older extraction reports included this field; creation time now comes
    # exclusively from the download-stage database record.
    data.pop("pdf_creation_time", None)
    for key in dict.fromkeys(STATEMENTS.values()):
        if data[key] is not None:
            data[key] = Statement(**data[key])
    return ReportExtraction(**data)


def _markdown_table_rows(markdown: str) -> list[list[str]]:
    """Parse Markdown table rows while ignoring header separators."""
    rows = []
    for line in markdown.splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = split_cells(line)
        if cells and all(re.fullmatch(r":?-{3,}:?", cell.replace(" ", "")) for cell in cells):
            continue
        rows.append(cells)
    return rows


def _report_with_exported_markdown(report: ReportExtraction,
                                   markdowns: dict[str, str]) -> ReportExtraction:
    """Audit exported table rows against the original extracted PDF text."""
    for key, markdown in markdowns.items():
        original = getattr(report, key)
        rows = _markdown_table_rows(markdown)
        heading = next((line[2:].strip() for line in markdown.splitlines()
                        if line.startswith("# ")), None)
        title = heading or (original.title if original else key)
        source_text = original.text if original else "\n".join(" ".join(row) for row in rows)
        setattr(report, key, Statement(
            title=title,
            pages=original.pages if original else [],
            rows=rows,
            text=source_text,
            source_rows=original.source_rows if original else [],
            amount_unit=original.amount_unit if original else None,
            reporting_date=original.reporting_date if original else None,
        ))
    return report


def write_json(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _print_stock_report_status(storage: LineItemStorage, stock_code: str) -> None:
    """List every registered report and its current processing stage."""
    try:
        reports = storage.get_report_listing(stock_code)
    except Exception as error:
        print(f"Unable to list reports for {stock_code}: {error}", file=sys.stderr)
        return
    print(f"Registered reports for {stock_code}: {len(reports)}", flush=True)
    if reports:
        print("Hash\tStage\tFile path", flush=True)
    for report in reports:
        path = report["local_path"]
        if path:
            full_path = Path(path).expanduser()
            if not full_path.is_absolute():
                full_path = PROJECT_DIR / full_path
            path_text = str(full_path.resolve())
        else:
            path_text = "-"
        print(f"{report['pdf_hash']}\t{report['digestion_stage']}\t{path_text}", flush=True)


def audit_extracted_reports(output_dir: Path, pdf_hash: str | None = None,
                            stock_code: str | None = None,
                            *, retry: bool = False, verbose: bool = False) -> list[dict]:
    """Audit queued extraction rows and persist details and stages by hash."""
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    results = []
    with LineItemStorage() as storage:
        duplicate_groups = storage.find_duplicate_date_reports(stock_code)
        if not isinstance(duplicate_groups, list):
            duplicate_groups = []
        if pdf_hash:
            duplicate_groups = [group for group in duplicate_groups
                                if pdf_hash in group["pdf_hashes"]]
        options = {"pdf_hash": pdf_hash, "stock_code": stock_code, "retry": retry}
        rows = storage.get_extracted_reports(**options)
        duplicate_by_hash = {
            duplicate_hash: group
            for group in duplicate_groups
            for duplicate_hash in group["pdf_hashes"]
        }
        for group in duplicate_groups:
            involved = ", ".join(
                f"{path or duplicate_hash} ({duplicate_hash})"
                for path, duplicate_hash in zip(group["local_paths"], group["pdf_hashes"])
            )
            message = (
                f"Duplicate stock_code/reporting_date {group['stock_code']}/"
                f"{group['reporting_date']}: {involved}"
            )
            for duplicate_hash, path in zip(group["pdf_hashes"], group["local_paths"]):
                if pdf_hash and duplicate_hash != pdf_hash:
                    continue
                results.append({"pdf_hash": duplicate_hash, "file": path,
                                "issues": [message], "error": message,
                                "statements": {}})
        write_json(output_dir / "audit.json", results)
        for index, row in enumerate(rows, 1):
            if row["pdf_hash"] in duplicate_by_hash:
                continue
            entry = {"pdf_hash": row["pdf_hash"], "file": row["local_path"],
                     "issues": [], "statements": {}}
            flagged = {}
            report = None

            try:
                print(f"Audit {row['pdf_hash']} {row['stock_code']} {row['reporting_date']}: Markdown source: "
                      f"{markdown_source(row)}", flush=True)
                report = load_report_json(row["extraction_report"])
                path = Path(row["local_path"] or report.pdf_file)
                if markdowns := load_exported_markdown(row):
                    report = _report_with_exported_markdown(report, markdowns)
                entry.update(audit_report(report, path, flagged=flagged))
            except Exception as error:
                entry["error"] = repr(error)
                entry["issues"].append("extraction exception")
            duplicate_group = duplicate_by_hash.get(row["pdf_hash"])
            if duplicate_group:
                involved = ", ".join(
                    f"{path or duplicate_hash} ({duplicate_hash})"
                    for path, duplicate_hash in zip(
                        duplicate_group["local_paths"], duplicate_group["pdf_hashes"]
                    )
                )
                message = (
                    f"Duplicate stock_code/reporting_date {duplicate_group['stock_code']}/"
                    f"{duplicate_group['reporting_date']}: {involved}"
                )
                entry["error"] = message
                entry["issues"].append(message)
            results.append(entry)
            write_json(output_dir / "audit.json", results)
            storage.store_extraction_audit(row["pdf_hash"], entry["issues"], entry["statements"])
            print(f"{index}/{len(rows)} {row['pdf_hash']} {row['local_path']}: "
                  + ("; ".join(entry["issues"]) or "PASS"), flush=True)
            if report is not None:
                _print_flagged_markdown(report, flagged, verbose=verbose)
        if stock_code and not pdf_hash:
            _print_stock_report_status(storage, stock_code)
    passed = sum(not result["issues"] for result in results)
    flagged = len(results) - passed
    print(f"TOTAL {len(results)}; PASS {passed}; flagged {flagged}", flush=True)
    return results


def audit_reports(input_dir: Path, output_dir: Path, *, cached: bool = False,
                  stock_code: str | None = None, verbose: bool = False) -> list[dict]:
    """Recursively extract PDFs, continuing after errors and saving progress.

    Cached mode trusts existing results without checking source freshness. Omit
    it after changing PDFs or extraction logic. Output subdirectories mirror the
    input tree; existing generated report files are replaced.
    """
    input_dir = Path(input_dir).resolve()
    output_dir = Path(output_dir).resolve()
    if not input_dir.is_dir():
        raise NotADirectoryError(input_dir)
    files = sorted(path for path in input_dir.rglob("*")
                   if path.is_file() and path.suffix.lower() == ".pdf")
    output_dir.mkdir(parents=True, exist_ok=True)
    results = []
    write_json(output_dir / "audit.json", results)
    for index, path in enumerate(files, 1):
        try:
            relative_path = path.relative_to(PROJECT_DIR)
        except ValueError:
            relative_path = path
        entry = {"file": str(relative_path), "issues": [], "statements": {}}
        flagged = {}
        report = None
        try:
            folder = output_dir / path.relative_to(input_dir).with_suffix("")
            cache = folder / "extraction_report.json"
            report = load_cached_report(cache) if cached and cache.exists() else extract_report(path)
            if stock_code and report.stock_code != stock_code:
                continue
            entry = audit_report(report, relative_path, flagged=flagged)
            folder.mkdir(parents=True, exist_ok=True)
            write_json(cache, asdict(report))
            for key in STATEMENTS.values():
                statement = getattr(report, key)
                if statement is not None:
                    (folder / f"{key}.md").write_text(statement.markdown(), encoding="utf-8")
        except Exception as error:
            entry["error"] = repr(error)
            entry["issues"].append("extraction exception")
        results.append(entry)
        print(f"{index}/{len(files)} {path.name}: " + ("; ".join(entry["issues"]) or "PASS"), flush=True)
        if report is not None:
            _print_flagged_markdown(report, flagged, verbose=verbose)
        write_json(output_dir / "audit.json", results)
    passed = sum(not result["issues"] for result in results)
    flagged = len(results) - passed
    print(f"TOTAL {len(results)}: PASS {passed}, flagged {flagged}", flush=True)
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path,
                        help="Extract PDFs from this directory instead of auditing database rows")
    parser.add_argument("--output-dir", type=Path, default=PROJECT_DIR / "extracted/pdf")
    parser.add_argument("--hash", dest="pdf_hash",
                        help="Audit one registered PDF by its hash, regardless of stage")
    parser.add_argument("--stock_code", help="Audit only reports for this stock code")
    parser.add_argument("--retry", action="store_true",
                        help="Retry reports currently at the AuditErr stage")
    parser.add_argument("--cached", action="store_true",
                        help="Trust saved extraction_report.json results; extract only uncached PDFs")
    parser.add_argument("--verbose", "-v", action="store_true",
                        help="Print all extracted statement Markdown and saved PDF text")
    parser.add_argument("--fail-on-issues", action="store_true",
                        help="Return exit code 1 if any report has audit issues")
    args = parser.parse_args(argv)
    if args.input_dir is not None:
        if args.pdf_hash:
            parser.error("--hash cannot be combined with --input-dir")
        if not args.input_dir.is_dir():
            parser.error(f"Input directory does not exist: {args.input_dir}")
        results = audit_reports(args.input_dir, args.output_dir, cached=args.cached,
                                stock_code=args.stock_code, verbose=args.verbose)
    else:
        if args.cached:
            parser.error("--cached requires --input-dir; database mode always uses stored extractions")
        if args.retry and args.pdf_hash:
            parser.error("--retry cannot be combined with --hash")
        results = audit_extracted_reports(args.output_dir, pdf_hash=args.pdf_hash,
                                          stock_code=args.stock_code, retry=args.retry,
                                          verbose=args.verbose)
        if args.pdf_hash and not results:
            print(f"No report found for PDF hash {args.pdf_hash}")
            return 1
    return int(args.fail_on_issues and any(entry["issues"] for entry in results))


if __name__ == "__main__":
    raise SystemExit(main())
