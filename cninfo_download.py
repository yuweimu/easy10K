"""Download full periodic reports from the 2016 annual report onward.

Usage: python cninfo_download.py 300750
Files: reports/cninfo/STOCK_CODE/REPORT_TITLE.pdf
Wait a random 1–5 seconds before every PDF fetch, including the first.
"""

import argparse
from datetime import date, datetime, timezone
import hashlib
from http.client import IncompleteRead
from itertools import chain
from pathlib import Path
from urllib.parse import urlencode, urljoin
from urllib.request import Request, urlopen
import json
import random
import re
import sys
import time

from report_download_common import (
    deprecate_non_statement_report,
    download_pdf,
    extract_local_report_metadata,
    is_deprecated_report,
    parse_delay,
    populate_local_report_metadata,
    remove_duplicate_pdfs,
    report_filename,
    save_download_log,
    validate_delay_range,
)
from line_item_storage import LineItemStorage


DEFAULT_REPORTS_DIR = Path(__file__).resolve().parent / "reports" / "cninfo"
SKIPPED_TITLE_MARKERS = ("已取消", "正文", "摘要")
YEARLESS_FULL_REPORT_TITLES = {
    "年报全文": "annual",
    "年度报告全文": "annual",
    "半年度报告全文": "semiannual",
    "季报全文": "quarterly",
}


def should_skip_title(title):
    return any(marker in title for marker in SKIPPED_TITLE_MARKERS)


def yearless_report_info(title, published_at):
    """Return a year-qualified title for CNInfo's yearless full attachment."""
    compact_title = re.sub(r"\s+", "", title)
    report_kind = YEARLESS_FULL_REPORT_TITLES.get(compact_title)
    if report_kind is None or not published_at:
        return None
    try:
        published = datetime.fromtimestamp(int(published_at) / 1000, tz=timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None

    if report_kind == "annual":
        year = published.year - 1
        period = "年度报告"
    elif report_kind == "semiannual":
        year = published.year
        period = "半年度报告"
    else:
        year = published.year
        # CNInfo uses the generic ``季报全文`` title for the Q3 full report
        # in the October announcement listing. Keep a conservative fallback
        # for unusual publication months.
        period = ("第一季度报告" if published.month <= 5 else
                  "第三季度报告" if published.month >= 9 else "季报全文")
    return year, f"{year}年{period}"


def local_report_filename(title, *, yearless=False):
    """Build a safe local filename, marking yearless CNInfo attachments."""
    filename = report_filename(title)
    if not yearless:
        return filename
    return report_filename(f"{Path(filename).stem}-yearless")


def post_json(path, payload, timeout=30):
    request = Request(
        "https://www.cninfo.com.cn" + path,
        data=urlencode(payload).encode(),
        headers={
            "User-Agent": "Mozilla/5.0",
            "Referer": "https://www.cninfo.com.cn/",
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    with urlopen(request, timeout=timeout) as response:
        return json.load(response)


def find_org_id(stock_code):
    matches = post_json("/new/information/topSearch/query", {
        "keyWord": stock_code, "maxNum": 20,
    })
    if not isinstance(matches, list):
        raise RuntimeError("Unexpected response from CNInfo stock lookup")
    for stock in matches:
        if stock.get("code") == stock_code and stock.get("orgId"):
            return stock["orgId"]
    raise ValueError(f"Stock code not found on CNInfo: {stock_code}")


def cninfo_pdf_urls(stock_code, org_id=None, *, column=None):
    if not re.fullmatch(r"\d{6}", stock_code):
        raise ValueError("Stock code must contain exactly six digits")
    org_id = org_id or find_org_id(stock_code)
    column = column or ("sse" if stock_code.startswith("6") else "szse")
    page = 1
    seen = set()

    while True:
        payload = {
            "stock": f"{stock_code},{org_id}",
            "column": column,
            "tabName": "fulltext",
            "category": (
                "category_ndbg_szsh;category_bndbg_szsh;"
                "category_yjdbg_szsh;category_sjdbg_szsh;"
            ),
            "pageNum": page,
            "pageSize": 30,
            "isHLtitle": "false",
            "seDate": f"2016-01-01~{date.today().isoformat()}",
            "sortName": "time",
            "sortType": "desc",
        }
        result = post_json("/new/hisAnnouncement/query", payload)
        if not isinstance(result, dict) or "announcements" not in result:
            raise RuntimeError(f"Unexpected response from CNInfo report query (page {page})")

        announcements = result.get("announcements") or []
        for item in announcements:
            title = item.get("announcementTitle") or ""
            path = item.get("adjunctUrl") or ""
            if (not path.lower().endswith(".pdf") or should_skip_title(title)
                    or "摘要" in title):
                continue
            compact_title = re.sub(r"\s+", "", title)
            if "英文" in compact_title:
                continue
            year_match = re.search(r"(?:19|20)\d{2}", compact_title)
            if not year_match:
                info = yearless_report_info(compact_title, item.get("announcementTime"))
                if info is None:
                    continue
                year, qualified_title = info
                source_title = title
                title = f"{stock_code}-{qualified_title}"
                yearless = True
            else:
                year = int(year_match.group())
                source_title = None
                yearless = False
            if year < 2016 or (year == 2016 and not re.search(r"(?<!半)年度报告|(?<!半)年报", compact_title)):
                continue
            url = urljoin("https://static.cninfo.com.cn/", path)
            if url not in seen:
                seen.add(url)
                report = {"title": title, "download_url": url}
                if yearless:
                    report.update(source_title=source_title, yearless=True)
                yield report

        if not announcements or page * 30 >= int(result["totalAnnouncement"]):
            break
        page += 1
        time.sleep(1)


def completed_downloads(stock_code, output_dir):
    """Trust a completed local listing without contacting CNInfo."""
    log_path = Path(output_dir) / stock_code / "download_reports.json"
    if not log_path.is_file():
        return None
    log = json.loads(log_path.read_text(encoding="utf-8"))
    if not isinstance(log, dict) or log.get("stock_code") != stock_code:
        return None
    entries = log.get("downloads")
    # Older logs have no listing_complete flag; honor their recorded DONE state.
    if log.get("listing_complete") is False or not isinstance(entries, dict) or not entries:
        return None
    for entry in entries.values():
        if not isinstance(entry, dict) or entry.get("status") not in {"DONE", "DUPLICATE"} or not entry.get("pdf_hash"):
            return None
        if entry.get("status") == "DUPLICATE":
            canonical = entry.get("duplicate_of")
            if not isinstance(canonical, str) or not (log_path.parent / canonical).is_file():
                return None
            continue
        filename = entry.get("file")
        if (not isinstance(filename, str) or Path(filename).name != filename
                or any(char in filename for char in ("/", "\\", "\x00"))
                or not filename.endswith(".pdf") or not (log_path.parent / filename).is_file()):
            return None
    return list(entries.values())


def download_reports(stock_code, reports, output_dir=DEFAULT_REPORTS_DIR, *, delay=(1, 5)):
    """Persist URL-based state, retry failures, and skip completed local files."""
    if not re.fullmatch(r"\d{6}", stock_code):
        raise ValueError("Stock code must contain exactly six digits")
    validate_delay_range(*delay)
    directory = Path(output_dir) / stock_code
    directory.mkdir(parents=True, exist_ok=True)
    log_path = directory / "download_reports.json"
    log = json.loads(log_path.read_text(encoding="utf-8")) if log_path.exists() else {
        "stock_code": stock_code, "downloads": {},
    }
    if not isinstance(log, dict) or log.get("stock_code") != stock_code or not isinstance(log.get("downloads"), dict):
        raise ValueError(f"Invalid download log: {log_path}")
    entries = log["downloads"]
    owners = {}
    for url, entry in entries.items():
        filename = entry.get("file") if isinstance(entry, dict) else None
        if (not isinstance(filename, str) or Path(filename).name != filename
                or any(char in filename for char in ("/", "\\", "\x00")) or not filename.endswith(".pdf")):
            raise ValueError(f"Invalid filename in download log: {log_path}")
        if filename.casefold() in owners:
            raise ValueError(f"Conflicting filenames in download log: {log_path}")
        owners[filename.casefold()] = url
    retry_reports = [{"title": entry["title"], "download_url": url}
                     for url, entry in entries.items()
                     if not should_skip_title(entry.get("title", ""))
                     if entry.get("status") in {"ERROR", "DOWNLOADING", "DOWNLOADED"}
                     or not entry.get("pdf_hash")]
    log["listing_complete"] = False
    save_download_log(log_path, log)
    seen = set()
    failed = False
    downloaded_count = 0
    skipped_count = 0
    failed_count = 0
    for report in chain(retry_reports, reports):
        title, url = report["title"], report["download_url"]
        if should_skip_title(title):
            continue
        if url in seen:
            continue
        seen.add(url)
        print(f"{title}\t{url}", flush=True)
        entry = entries.get(url)
        if entry is None:
            filename = local_report_filename(title, yearless=report.get("yearless", False))
            if filename.casefold() in owners and owners[filename.casefold()] != url:
                filename = f"{filename[:-4]}-{hashlib.sha256(url.encode()).hexdigest()[:12]}.pdf"
            owners[filename.casefold()] = url
            entry = entries[url] = {"title": title, "download_url": url, "file": filename, "attempts": 0}
            if report.get("source_title"):
                entry["source_title"] = report["source_title"]
            if report.get("yearless"):
                entry["yearless"] = True
        destination = directory / entry["file"]
        local_stock_code, reporting_date = extract_local_report_metadata(destination)
        entry.update(stock_code=local_stock_code, reporting_date=reporting_date)
        needs_fetch = (not destination.is_file() or entry.get("status") == "DOWNLOADING"
                       or (entry.get("status") == "ERROR" and entry.get("error_stage") != "enrollment"))
        if not needs_fetch:
            skipped_count += 1
            print(f"Network download request: NO\t{url}", flush=True)
            print(f"Skipping existing file: {destination}", file=sys.stderr, flush=True)
        else:
            seconds = random.uniform(*delay)
            print(f"Waiting {seconds:.1f}s before downloading: {destination}", file=sys.stderr, flush=True)
            entry.update(status="DOWNLOADING", attempts=entry.get("attempts", 0) + 1,
                         started_at=datetime.now(timezone.utc).isoformat())
            entry.pop("pdf_hash", None)
            save_download_log(log_path, log)
            time.sleep(seconds)
            try:
                print(f"Network download request: YES\t{url}", flush=True)
                info = download_pdf(url, destination, referer="https://www.cninfo.com.cn/")
                entry.update(info or {})
            except (OSError, ValueError, IncompleteRead) as error:
                failed = True
                failed_count += 1
                entry.update(status="ERROR", error_stage="download", error=str(error),
                             updated_at=datetime.now(timezone.utc).isoformat())
                save_download_log(log_path, log)
                print(f"Failed: {url}: {error}", file=sys.stderr, flush=True)
                continue
        try:
            local_stock_code, reporting_date, _, warnings = populate_local_report_metadata(
                entry, destination,
            )
        except OSError as error:
            failed = True
            failed_count += 1
            entry.update(status="ERROR", error_stage="enrollment", error=str(error))
            entry["updated_at"] = datetime.now(timezone.utc).isoformat()
            save_download_log(log_path, log)
            print(f"Unable to enroll {destination}: {error}", file=sys.stderr, flush=True)
            continue
        effective_pdf_creation_time = entry["pdf_creation_time"]
        if warnings:
            entry["warnings"] = warnings
            for warning in warnings:
                print(f"Warning: {destination}: {warning}", flush=True)
        else:
            entry.pop("warnings", None)
        entry["status"] = "DOWNLOADED"
        save_download_log(log_path, log)
        try:
            with LineItemStorage() as storage:
                if not storage.database_url:
                    raise RuntimeError("DATABASE_URL is not configured")
                if is_deprecated_report(storage, entry["pdf_hash"]):
                    entry.update(status="DEPRECATED", skip_reason="Already Deprecated")
                    skipped_count += 1
                    print(f"Skipping Deprecated PDF: {destination}", flush=True)
                    entry["updated_at"] = datetime.now(timezone.utc).isoformat()
                    save_download_log(log_path, log)
                    continue
                if deprecate_non_statement_report(
                    storage, entry, destination, url, local_stock_code,
                    reporting_date, effective_pdf_creation_time,
                ):
                    entry.update(status="DEPRECATED", skip_reason="No extractable financial statements")
                    skipped_count += 1
                    print(f"Deprecated non-statement PDF: {destination}", flush=True)
                    entry["updated_at"] = datetime.now(timezone.utc).isoformat()
                    save_download_log(log_path, log)
                    continue
                storage.store_downloaded_report(
                    entry["pdf_hash"], url, entry["local_path"],
                    stock_code=local_stock_code, reporting_date=reporting_date,
                    pdf_creation_date=effective_pdf_creation_time,
                    download_report=json.dumps(entry, ensure_ascii=False, sort_keys=True),
                )
                duplicate_groups = (
                    storage.find_duplicate_date_reports(local_stock_code)
                    if local_stock_code and reporting_date else []
                )
                if not isinstance(duplicate_groups, list):
                    duplicate_groups = []
                conflict = next((group for group in duplicate_groups
                                 if entry["pdf_hash"] in group["pdf_hashes"]), None)
                if conflict:
                    failed = True
                    failed_count += 1
                    entry.update(status="ERROR", error_stage="DuplicateDate")
                    involved = ", ".join(
                        f"{path or pdf_hash} ({pdf_hash})"
                        for path, pdf_hash in zip(conflict["local_paths"], conflict["pdf_hashes"])
                    )
                    entry["error"] = (
                        f"Duplicate stock_code/reporting_date {local_stock_code}/"
                        f"{reporting_date}: {involved}"
                    )
                    print(entry["error"], file=sys.stderr, flush=True)
                    entry["updated_at"] = datetime.now(timezone.utc).isoformat()
                    save_download_log(log_path, log)
                    continue
                if not local_stock_code or not reporting_date:
                    storage.update_report_digestion_stage(entry["pdf_hash"], "FileErr")
            entry["status"] = "DONE"
            entry.pop("error", None)
            entry.pop("error_stage", None)
            if needs_fetch:
                downloaded_count += 1
        except Exception as error:
            failed = True
            failed_count += 1
            entry.update(status="ERROR", error_stage="enrollment", error=str(error))
            print(f"Unable to enroll {destination}: {error}", file=sys.stderr, flush=True)
        entry["updated_at"] = datetime.now(timezone.utc).isoformat()
        save_download_log(log_path, log)
    log["listing_complete"] = True
    log["listing_since"] = "2016-12-31"
    duplicate_count = remove_duplicate_pdfs(directory, entries)
    save_download_log(log_path, log)
    print(
        f"Summary: {downloaded_count} downloaded, "
        f"{skipped_count} skipped, {failed_count} failed, "
        f"{duplicate_count} duplicate files removed",
        flush=True,
    )
    return int(failed)


def enroll_local_reports(stock_code, output_dir=DEFAULT_REPORTS_DIR):
    """Enroll PDFs already listed locally, without contacting CNInfo or fetching URLs."""
    directory = Path(output_dir) / stock_code
    log_path = directory / "download_reports.json"
    if not log_path.is_file():
        raise ValueError(f"Download report log not found: {log_path}")
    log = json.loads(log_path.read_text(encoding="utf-8"))
    if (not isinstance(log, dict) or log.get("stock_code") != stock_code
            or not isinstance(log.get("downloads"), dict)):
        raise ValueError(f"Invalid download report log: {log_path}")

    duplicate_count = remove_duplicate_pdfs(directory, log["downloads"])
    save_download_log(log_path, log)
    failed = False
    enrolled_count = 0
    failed_count = 0
    with LineItemStorage() as storage:
        if not storage.database_url:
            raise RuntimeError("DATABASE_URL is not configured")
        for url, entry in log["downloads"].items():
            if not isinstance(entry, dict):
                failed = True
                failed_count += 1
                print(f"Unable to enroll {url}: invalid download report entry", file=sys.stderr, flush=True)
                continue
            if entry.get("status") == "DUPLICATE":
                continue
            filename = entry.get("file")
            if (not isinstance(filename, str) or Path(filename).name != filename
                    or any(char in filename for char in ("/", "\\", "\x00"))
                    or not filename.endswith(".pdf")):
                failed = True
                failed_count += 1
                print(f"Unable to enroll {url}: invalid PDF filename", file=sys.stderr, flush=True)
                continue
            destination = directory / filename
            # Deprecated reports may have been deleted from disk after being
            # enrolled. Check their logged hash before treating a missing PDF
            # as an enrollment failure.
            if (entry.get("status") == "DEPRECATED"
                    or (isinstance(entry.get("pdf_hash"), str)
                        and is_deprecated_report(storage, entry["pdf_hash"]))):
                entry.update(status="DEPRECATED", skip_reason="Already Deprecated")
                print(f"Skipping Deprecated PDF: {destination}", flush=True)
                entry["updated_at"] = datetime.now(timezone.utc).isoformat()
                save_download_log(log_path, log)
                continue
            if not destination.is_file():
                failed = True
                failed_count += 1
                print(f"Unable to enroll {destination}: file not found", file=sys.stderr, flush=True)
                continue
            try:
                local_stock_code, reporting_date, pdf_creation_time, warnings = populate_local_report_metadata(
                    entry, destination,
                )
                effective_pdf_creation_time = entry["pdf_creation_time"]
                if warnings:
                    for warning in warnings:
                        print(f"Warning: {destination}: {warning}", flush=True)
                if is_deprecated_report(storage, entry["pdf_hash"]):
                    entry.update(status="DEPRECATED", skip_reason="Already Deprecated")
                    print(f"Skipping Deprecated PDF: {destination}", flush=True)
                    entry["updated_at"] = datetime.now(timezone.utc).isoformat()
                    save_download_log(log_path, log)
                    continue
                if deprecate_non_statement_report(
                    storage, entry, destination, entry.get("download_url", url),
                    local_stock_code, reporting_date, effective_pdf_creation_time,
                ):
                    entry.update(status="DEPRECATED", skip_reason="No extractable financial statements")
                    enrolled_count += 0
                    print(f"Deprecated non-statement PDF: {destination}", flush=True)
                    entry["updated_at"] = datetime.now(timezone.utc).isoformat()
                    save_download_log(log_path, log)
                    continue
                storage.store_downloaded_report(
                    entry["pdf_hash"], entry.get("download_url", url), entry["local_path"],
                    stock_code=local_stock_code, reporting_date=reporting_date,
                    pdf_creation_date=effective_pdf_creation_time,
                    download_report=json.dumps(entry, ensure_ascii=False, sort_keys=True),
                )
                if local_stock_code and reporting_date:
                    duplicate_groups = storage.find_duplicate_date_reports(local_stock_code)
                    if not isinstance(duplicate_groups, list):
                        duplicate_groups = []
                    conflict = next((group for group in duplicate_groups
                                     if entry["pdf_hash"] in group["pdf_hashes"]), None)
                    if conflict:
                        involved = ", ".join(
                            f"{path or pdf_hash} ({pdf_hash})"
                            for path, pdf_hash in zip(conflict["local_paths"], conflict["pdf_hashes"])
                        )
                        raise ValueError(
                            f"Duplicate stock_code/reporting_date {local_stock_code}/"
                            f"{reporting_date}: {involved}"
                        )
                if not local_stock_code or not reporting_date:
                    storage.update_report_digestion_stage(entry["pdf_hash"], "FileErr")
                entry["status"] = "DONE"
                entry.pop("error", None)
                entry.pop("error_stage", None)
                enrolled_count += 1
                print(f"Enrolled local PDF: {destination}", flush=True)
            except Exception as error:
                failed = True
                failed_count += 1
                entry.update(status="ERROR", error_stage="enrollment", error=str(error))
                print(f"Unable to enroll {destination}: {error}", file=sys.stderr, flush=True)
            entry["updated_at"] = datetime.now(timezone.utc).isoformat()
            save_download_log(log_path, log)
    print(
        f"Summary: {enrolled_count} enrolled, {failed_count} failed, "
        f"{duplicate_count} duplicate files removed",
        flush=True,
    )
    return int(failed)


def enroll_unlogged_local_reports(stock_code, output_dir=DEFAULT_REPORTS_DIR):
    """Enroll PDF files present locally but absent from the download log."""
    directory = Path(output_dir) / stock_code
    if not directory.is_dir():
        return 0
    log_path = directory / "download_reports.json"
    if log_path.is_file():
        log = json.loads(log_path.read_text(encoding="utf-8"))
    else:
        log = {"stock_code": stock_code, "downloads": {}}
    if (not isinstance(log, dict) or log.get("stock_code") != stock_code
            or not isinstance(log.get("downloads"), dict)):
        raise ValueError(f"Invalid download report log: {log_path}")
    entries = log["downloads"]
    logged_files = {
        entry.get("file") for entry in entries.values()
        if isinstance(entry, dict) and isinstance(entry.get("file"), str)
    }
    candidates = sorted(
        (path for path in directory.glob("*.pdf") if path.name not in logged_files),
        key=lambda path: path.name.casefold(),
    )
    if not candidates:
        return 0

    failed_count = 0
    enrolled_count = 0
    with LineItemStorage() as storage:
        if not storage.database_url:
            raise RuntimeError("DATABASE_URL is not configured")
        for destination in candidates:
            local_url = f"local://{stock_code}/{destination.name}"
            entry = {
                "title": destination.stem,
                "download_url": local_url,
                "file": destination.name,
                "attempts": 0,
                "local_only": True,
            }
            entries[local_url] = entry
            entry["status"] = "DOWNLOADED"
            try:
                local_stock_code, reporting_date, pdf_creation_time, _ = populate_local_report_metadata(
                    entry, destination,
                )
                if is_deprecated_report(storage, entry["pdf_hash"]):
                    entry.update(status="DEPRECATED", skip_reason="Already Deprecated")
                    print(f"Skipping Deprecated local PDF: {destination}", flush=True)
                else:
                    storage.store_downloaded_report(
                        entry["pdf_hash"], local_url, entry["local_path"],
                        stock_code=local_stock_code, reporting_date=reporting_date,
                        pdf_creation_date=pdf_creation_time or reporting_date,
                        download_report=json.dumps(entry, ensure_ascii=False, sort_keys=True),
                    )
                    if local_stock_code and reporting_date:
                        duplicate_groups = storage.find_duplicate_date_reports(local_stock_code)
                        if not isinstance(duplicate_groups, list):
                            duplicate_groups = []
                        conflict = next((group for group in duplicate_groups
                                         if entry["pdf_hash"] in group["pdf_hashes"]), None)
                        if conflict:
                            involved = ", ".join(
                                f"{path or pdf_hash} ({pdf_hash})"
                                for path, pdf_hash in zip(conflict["local_paths"], conflict["pdf_hashes"])
                            )
                            raise ValueError(
                                f"Duplicate stock_code/reporting_date {local_stock_code}/"
                                f"{reporting_date}: {involved}"
                            )
                    entry["status"] = "DONE"
                    enrolled_count += 1
                    print(f"Enrolling local PDF: {destination}", flush=True)
            except Exception as error:
                failed_count += 1
                entry.update(status="ERROR", error_stage="enrollment", error=str(error))
                print(f"Unable to enroll local PDF {destination}: {error}", file=sys.stderr, flush=True)
            entry["updated_at"] = datetime.now(timezone.utc).isoformat()
            save_download_log(log_path, log)
    print(f"Local enrollment: {enrolled_count} enrolled, {failed_count} failed", flush=True)
    return int(failed_count)


def enroll_existing_local_reports(stock_code, output_dir=DEFAULT_REPORTS_DIR):
    """Reconcile the local log and enroll PDFs without contacting CNInfo."""
    directory = Path(output_dir) / stock_code
    if not directory.is_dir():
        print("Summary: 0 enrolled, 0 failed, 0 duplicate files removed", flush=True)
        return 0
    log_path = directory / "download_reports.json"
    failed = enroll_local_reports(stock_code, output_dir) if log_path.is_file() else 0
    # Reconcile files absent from the download log even if an older logged
    # entry failed, so one stale/missing PDF cannot hide newly added PDFs.
    unlogged_failed = enroll_unlogged_local_reports(stock_code, output_dir)
    return int(bool(failed or unlogged_failed))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stock_code", help="Six-digit stock code, e.g. 300750")
    parser.add_argument("--org-id", help="Override CNInfo's automatically resolved organization ID")
    parser.add_argument("--column", help="Override CNInfo's market column (default: infer Shanghai/Shenzhen)")
    parser.add_argument("--delay", type=parse_delay, default=(1, 5), metavar="MIN,MAX",
                        help="Random seconds before each PDF fetch (default: 1,5)")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_REPORTS_DIR,
                        help="Download root; a stock-code subfolder is created")
    parser.add_argument("--urls-only", action="store_true", help="Print titles and URLs without downloading")
    parser.add_argument("--fetch", action="store_true", help="Fetch the latest CNInfo listing and download PDFs")
    args = parser.parse_args(argv)
    try:
        if not re.fullmatch(r"\d{6}", args.stock_code):
            raise ValueError("Stock code must contain exactly six digits")
        if not args.fetch and not args.urls_only:
            return enroll_existing_local_reports(args.stock_code, args.output_dir)
        if not args.urls_only and enroll_unlogged_local_reports(args.stock_code, args.output_dir):
            return 1
        if args.fetch and not args.urls_only:
            cached = completed_downloads(args.stock_code, args.output_dir)
            if cached is not None:
                print(f"All logged reports are downloaded for {args.stock_code}; using completed-download cache.",
                      file=sys.stderr)
                print(f"Summary: 0 downloaded, {len(cached)} skipped, 0 failed, 0 duplicate files removed",
                      flush=True)
                return 0
        reports = cninfo_pdf_urls(args.stock_code, args.org_id, column=args.column)
        if args.urls_only:
            count = 0
            for report in reports:
                print(f"{report['title']}\t{report['download_url']}", flush=True)
                count += 1
            print(f"Summary: {count} URLs, 0 failed", flush=True)
        else:
            return download_reports(args.stock_code, reports, args.output_dir, delay=args.delay)
    except (OSError, ValueError, RuntimeError) as error:
        print(f"Unable to process CNInfo PDFs: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
