"""Resume extraction and digestion for every registered report of one stock.

Usage:
    python run.py 300750
    python run.py 300750 --reextract

Each report is advanced from its current digestion stage. Deprecated reports are
ignored. Pass --copy to copy reports ending at ExtractErr or AuditErr to the
AI review directory after processing. Pass --deep-copy to also include reports
ending at BalanceErr, IncomeErr, or CashFlowErr. Original PDFs
are copied to reports/ai-extract with their PDF hashes in the filenames.
Extraction or persistent audit failures for reports dated after November 2025
also create a hash-specific manual extraction request and PDF under
reports/ai-extract/manual-extraction-requests for the project skill workflow.
"""

import argparse
from collections import Counter
from datetime import date
from pathlib import Path
import shutil
import sys

import audit_extraction
import digest_bs
import digest_cf
import digest_is
from extract import _extract_one_report
from line_item_storage import LineItemStorage


PROJECT_DIR = Path(__file__).resolve().parent
DEFAULT_AI_EXTRACT_DIR = PROJECT_DIR / "reports" / "ai-extract"
MANUAL_EXTRACTION_CUTOFF = date(2025, 11, 30)
MANUAL_EXTRACTION_SKILL = Path(".agents/skills/manual-consolidated-statement-extraction/SKILL.md")
MANUAL_EXTRACTION_REQUEST_DIR = DEFAULT_AI_EXTRACT_DIR / "manual-extraction-requests"
TERMINAL_STAGES = {"CashFlowOK", "ExCashFlowOK", "FileErr", "DuplicateDate"}
REPORT_STAGES = (
    "FileOK", "FileErr", "ExtractOK", "ExtractErr", "AuditOK", "AuditErr",
    "Deprecated", "DuplicateDate", "BalanceOK", "BalanceErr", "IncomeOK",
    "IncomeErr", "CashFlowOK", "CashFlowErr", "ExExtractOK", "ExExtractErr",
    "ExAuditOK", "ExAuditErr", "ExBalanceOK", "ExBalanceErr", "ExIncomeOK",
    "ExIncomeErr", "ExCashFlowOK", "ExCashFlowErr",
)


def _refresh_report(storage: LineItemStorage, stock_code: str, pdf_hash: str) -> dict:
    report = next(
        (row for row in storage.get_report_pipeline_rows(stock_code)
         if row["pdf_hash"] == pdf_hash),
        None,
    )
    if report is None:
        raise ValueError(f"Report {pdf_hash} disappeared from report_digestion")
    return report


def _run_digest(module, pdf_hash: str) -> int:
    """Run one statement digester against a single registered report."""
    return module.main(["--hash", pdf_hash])


def _run_report_digest(module, report: dict) -> int:
    """Run a digester and include the full PDF path in any failure message."""
    pdf_hash = report["pdf_hash"]
    path_value = report.get("local_path")
    pdf_path = Path(path_value) if path_value else None
    if pdf_path is not None and not pdf_path.is_absolute():
        pdf_path = PROJECT_DIR / pdf_path
    full_path = str(pdf_path.resolve()) if pdf_path is not None else "<unavailable>"

    try:
        return_code = _run_digest(module, pdf_hash)
    except Exception as error:
        print(
            f"{pdf_hash}: {module.__name__} raised an error for PDF {full_path}: {error}",
            file=sys.stderr,
            flush=True,
        )
        return 1

    if return_code:
        print(
            f"{pdf_hash}: {module.__name__} failed for PDF {full_path} "
            f"(exit code {return_code})",
            file=sys.stderr,
            flush=True,
        )
    return return_code


def _release_storage_connection(storage: LineItemStorage) -> None:
    """Release the runner's read transaction before opening a worker connection.

    The digesters run in-process and create their own ``LineItemStorage``.
    PostgreSQL keeps the runner's SELECT transaction open until it is
    committed or closed; the digester's idempotent schema setup contains DDL
    and otherwise waits indefinitely for that transaction's table lock.
    ``LineItemStorage`` reconnects lazily when the runner refreshes the row.
    """
    storage.close()


def _queue_manual_extraction_fallback(report: dict, error: Exception | str) -> Path | None:
    """Create a manual-skill handoff for extraction or audit failures after Nov 2025."""
    raw_date = report.get("reporting_date")
    try:
        reporting_date = date.fromisoformat(str(raw_date)[:10])
    except (TypeError, ValueError):
        return None
    if reporting_date <= MANUAL_EXTRACTION_CUTOFF:
        return None

    pdf_hash = report["pdf_hash"]
    source_value = report.get("local_path")
    source = Path(source_value) if source_value else None
    if source is not None and not source.is_absolute():
        source = PROJECT_DIR / source
    copied_pdf = None
    if source is not None and source.is_file():
        MANUAL_EXTRACTION_REQUEST_DIR.mkdir(parents=True, exist_ok=True)
        copied_pdf = MANUAL_EXTRACTION_REQUEST_DIR / f"{pdf_hash}_{source.name}"
        if source.resolve() != copied_pdf.resolve():
            shutil.copy2(source, copied_pdf)

    MANUAL_EXTRACTION_REQUEST_DIR.mkdir(parents=True, exist_ok=True)
    request_path = MANUAL_EXTRACTION_REQUEST_DIR / f"{pdf_hash}.md"
    pdf_path = copied_pdf or source
    request_path.write_text(
        "\n".join([
            "# Manual consolidated-statement extraction requested",
            "",
            f"- PDF hash: `{pdf_hash}`",
            f"- Stock code: `{report.get('stock_code') or 'unknown'}`",
            f"- Reporting date: `{reporting_date.isoformat()}`",
            f"- Original PDF: `{source or 'unavailable'}`",
            f"- Review PDF: `{pdf_path or 'unavailable'}`",
            f"- Automatic extraction error: `{error}`",
            f"- Skill: `{MANUAL_EXTRACTION_SKILL.as_posix()}`",
            "",
            "Use the project manual-consolidated-statement-extraction skill for this hash. "
            "Visually transcribe and validate all available consolidated statements, "
            "including each statement's amount unit and reporting date, then persist "
            "the verified extraction in `report_digestion`.",
            "",
        ]),
        encoding="utf-8",
    )
    return request_path


def _process_report(storage: LineItemStorage, report: dict, stock_code: str, *,
                    reextract: bool = False) -> None:
    """Advance one report, stopping after a stage remains in an error state."""
    attempted_stages: set[str] = set()
    while True:
        stage = report["digestion_stage"]
        pdf_hash = report["pdf_hash"]
        path = report.get("local_path")
        if stage in TERMINAL_STAGES:
            if stage == "FileErr":
                filename = Path(path).name if path else "<unknown file>"
                print(f"{pdf_hash}: {stage} ({filename})")
            else:
                print(f"{pdf_hash}: {stage}")
            return
        if stage == "Deprecated":
            return
        if stage in attempted_stages:
            print(f"{pdf_hash}: stopped at {stage}", file=sys.stderr)
            return
        attempted_stages.add(stage)

        if stage == "ExtractErr" and not reextract:
            reporting_date = report.get("reporting_date")
            report_label = f"{pdf_hash}({str(reporting_date)[:10] if reporting_date else ''})"
            try:
                request_path = _queue_manual_extraction_fallback(
                    report, "Report is at ExtractErr; extraction retry was skipped"
                )
            except Exception as error:
                request_path = None
                print(
                    f"{pdf_hash}: unable to queue manual extraction request: {error}",
                    file=sys.stderr,
                    flush=True,
                )
            if request_path:
                print(
                    f"{report_label}: skipping extraction retry at ExtractErr (use --reextract); "
                    f"queued for manual extraction: {request_path}",
                    flush=True,
                )
            else:
                print(
                    f"{report_label}: skipping extraction retry at ExtractErr (use --reextract); "
                    "no manual request was queued",
                    flush=True,
                )
            return

        if stage in {"FileOK", "ExtractErr"}:
            print(f"{pdf_hash}: extracting {path}", flush=True)
            try:
                _extract_one_report(storage, report, None, PROJECT_DIR)
            except Exception as error:
                print(f"{pdf_hash}: extraction failed: {error}", file=sys.stderr)
                storage.close()
                try:
                    storage.update_report_digestion_stage(pdf_hash, "ExtractErr")
                except Exception as stage_error:
                    print(f"{pdf_hash}: unable to save ExtractErr: {stage_error}", file=sys.stderr)
                try:
                    request_path = _queue_manual_extraction_fallback(report, error)
                    if request_path:
                        print(
                            f"{pdf_hash}: queued manual extraction fallback "
                            f"for reporting date {report['reporting_date']}: {request_path}",
                            file=sys.stderr,
                            flush=True,
                        )
                except Exception as fallback_error:
                    print(
                        f"{pdf_hash}: unable to queue manual extraction fallback: "
                        f"{fallback_error}",
                        file=sys.stderr,
                    )
                return
            report = _refresh_report(storage, stock_code, pdf_hash)
            continue

        if stage == "AuditErr" and reextract:
            print(f"{pdf_hash}: re-extracting after AuditErr (--reextract)", flush=True)
            try:
                _extract_one_report(storage, report, None, PROJECT_DIR)
            except Exception as error:
                print(f"{pdf_hash}: extraction failed: {error}", file=sys.stderr)
                storage.close()
                try:
                    storage.update_report_digestion_stage(pdf_hash, "ExtractErr")
                except Exception as stage_error:
                    print(f"{pdf_hash}: unable to save ExtractErr: {stage_error}", file=sys.stderr)
                return
            report = _refresh_report(storage, stock_code, pdf_hash)
            continue

        if stage in {"ExtractOK", "AuditErr"}:
            print(f"{pdf_hash}: auditing extraction", flush=True)
            _release_storage_connection(storage)
            audit_results = audit_extraction.audit_extracted_reports(
                PROJECT_DIR / "extracted" / "pdf",
                pdf_hash=pdf_hash,
                stock_code=stock_code,
                retry=stage == "AuditErr",
            )
            report = _refresh_report(storage, stock_code, pdf_hash)
            if stage == "AuditErr" and report["digestion_stage"] == "AuditErr":
                audit_result = next(
                    (item for item in audit_results if item.get("pdf_hash") == pdf_hash),
                    {},
                )
                audit_reason = "; ".join(audit_result.get("issues", []))
                if not audit_reason:
                    audit_reason = audit_result.get("error") or "AuditErr remained after retry"
                try:
                    request_path = _queue_manual_extraction_fallback(report, audit_reason)
                    if request_path:
                        print(
                            f"{pdf_hash}: queued manual extraction fallback after audit retry "
                            f"for reporting date {report['reporting_date']}: {request_path}",
                            file=sys.stderr,
                            flush=True,
                        )
                except Exception as fallback_error:
                    print(
                        f"{pdf_hash}: unable to queue manual extraction fallback after audit: "
                        f"{fallback_error}",
                        file=sys.stderr,
                    )
            continue

        if stage in {"AuditOK", "ManualPass", "BalanceErr"}:
            print(f"{pdf_hash}: digesting balance sheet", flush=True)
            _release_storage_connection(storage)
            return_code = _run_report_digest(digest_bs, report)
            report = _refresh_report(storage, stock_code, pdf_hash)
            if return_code:
                return
            continue

        if stage in {"BalanceOK", "IncomeErr"}:
            print(f"{pdf_hash}: digesting income statement", flush=True)
            _release_storage_connection(storage)
            return_code = _run_report_digest(digest_is, report)
            report = _refresh_report(storage, stock_code, pdf_hash)
            if return_code:
                return
            continue

        if stage in {"IncomeOK", "CashFlowErr"}:
            print(f"{pdf_hash}: digesting cash-flow statement", flush=True)
            _release_storage_connection(storage)
            return_code = _run_report_digest(digest_cf, report)
            report = _refresh_report(storage, stock_code, pdf_hash)
            if return_code:
                return
            continue

        print(f"{pdf_hash}: unsupported digestion stage {stage}", file=sys.stderr)
        return


def _copy_error_reports(rows: list[dict], destination: Path, *,
                        include_extract_audit_errors: bool = False,
                        include_digestion_errors: bool = False) -> int:
    stages = set()
    if include_extract_audit_errors or include_digestion_errors:
        stages.update({"ExtractErr", "AuditErr"})
    if include_digestion_errors:
        stages.update({"BalanceErr", "IncomeErr", "CashFlowErr"})
    if not stages:
        return 0
    destination.mkdir(parents=True, exist_ok=True)
    copied = 0
    for row in rows:
        if row["digestion_stage"] not in stages:
            continue
        local_path = row.get("local_path")
        if not local_path:
            print(f"{row['pdf_hash']}: error stage has no local path", file=sys.stderr)
            continue
        source = Path(local_path)
        if not source.is_absolute():
            source = PROJECT_DIR / source
        source = source.resolve()
        if not source.is_file():
            print(f"{row['pdf_hash']}: PDF not found at {source}", file=sys.stderr)
            continue
        target = destination / f"{row['pdf_hash']}_{source.name}"
        shutil.copy2(source, target)
        copied += 1
        print(f"Copied original {row['digestion_stage']} PDF: {source} -> {target}", flush=True)
    return copied


def _print_stage_summary(stock_code: str, rows: list[dict]) -> None:
    """Print the final non-deprecated file count and every digestion-stage count."""
    counts = Counter(row.get("digestion_stage") for row in rows)
    reset = "\033[0m"
    bold_purple = "\033[1;35m"
    red = "\033[31m"
    green = "\033[32m"
    print(f"Summary for {stock_code}:", flush=True)
    print(f"{bold_purple}  Total non-deprecated files: {len(rows)}{reset}", flush=True)
    for stage in REPORT_STAGES:
        count = counts.get(stage, 0)
        color = red if stage.endswith("Err") and count else green if stage in {"CashFlowOK", "ExCashFlowOK"} else ""
        suffix = reset if color else ""
        print(f"{color}  {stage}: {count}{suffix}", flush=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stock_code",
                        help="Process all registered reports for this stock code")
    parser.add_argument("--copy", action="store_true",
                        help="Copy ExtractErr/AuditErr original PDFs to reports/ai-extract")
    parser.add_argument("--deep-copy", action="store_true",
                        help="Also copy BalanceErr/IncomeErr/CashFlowErr original PDFs (and ExtractErr/AuditErr)")
    parser.add_argument("--reextract", action="store_true",
                        help="Re-run extraction for reports currently at ExtractErr or AuditErr")
    args = parser.parse_args(argv)

    with LineItemStorage() as storage:
        if not storage.database_url:
            print("DATABASE_URL is not configured", file=sys.stderr)
            return 1
        try:
            reports = storage.get_report_pipeline_rows(args.stock_code)
        except Exception as error:
            print(f"Unable to load reports for {args.stock_code}: {error}", file=sys.stderr)
            return 1
        print(f"Found {len(reports)} non-deprecated reports for {args.stock_code}.", flush=True)
        for report in reports:
            _process_report(storage, report, args.stock_code, reextract=args.reextract)
        final_reports = storage.get_report_pipeline_rows(args.stock_code)

    copied = _copy_error_reports(final_reports, DEFAULT_AI_EXTRACT_DIR,
                                 include_extract_audit_errors=args.copy,
                                 include_digestion_errors=args.deep_copy)
    error_count = sum(row["digestion_stage"] in {"ExtractErr", "AuditErr"} for row in final_reports)
    print(f"Finished {args.stock_code}: {error_count} error-stage reports; copied {copied} file(s).", flush=True)
    _print_stage_summary(args.stock_code, final_reports)
    return int(error_count > 0)


if __name__ == "__main__":
    raise SystemExit(main())
