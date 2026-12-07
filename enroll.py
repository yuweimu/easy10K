"""Download Sina financial reports serially and record their source metadata.

Usage: python enroll.py 600519
English-version and H-share announcements are excluded. Pagination is not followed.
PDF requests are separated by a configurable random delay (default: 1–5 seconds).
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
from html.parser import HTMLParser
from http.client import IncompleteRead
import json
import math
from pathlib import Path
import random
import re
import sys
import time
from urllib.error import URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen

from dotenv import load_dotenv

from line_item_storage import LineItemStorage
from report_download_common import (
    deprecate_non_statement_report,
    download_pdf as _download_pdf,
    extract_local_report_metadata as _extract_local_report_metadata,
    extract_pdf_creation_time as _extract_pdf_creation_time,
    is_deprecated_report as _is_deprecated_report,
    is_non_statement_report as _is_non_statement_report,
    parse_delay as _parse_delay,
    pdf_hashes as _pdf_hashes,
    populate_local_report_metadata,
    remove_duplicate_pdfs as _remove_duplicate_pdfs,
    report_filename as _report_filename,
    save_download_log as _save_download_log,
    stock_download_dir as _stock_download_dir,
    validate_delay_range as _validate_delay_range,
)


# Load project configuration even when launched from another working directory.
load_dotenv(Path(__file__).resolve().with_name(".env"), override=False)


BASE_URL = "https://vip.stock.finance.sina.com.cn"
DEFAULT_REPORTS_DIR = Path(__file__).resolve().parent / "reports" / "download"
REPORT_PAGES = {
    "annual": ("vCB_Bulletin", "ndbg"),
    "half_year": ("vCB_BulletinZhong", "zqbg"),
    "first_quarter": ("vCB_BulletinYi", "yjdbg"),
    "third_quarter": ("vCB_BulletinSan", "sjdbg"),
}
REVISION_FILENAME_MARKERS = (
    "修订版", "修订后", "修订稿", "更新版", "更新后", "更正版", "更正后", "修正版", "修正后",
)


def _red(message: str) -> str:
    """Color terminal output without adding escape codes to stored errors."""
    return f"\033[31m{message}\033[0m"


class DatelistParser(HTMLParser):
    """Collect anchors inside any div with the datelist class, in source order."""

    def __init__(self, page_url: str):
        super().__init__(convert_charrefs=True)
        self.page_url = page_url
        self.links: list[dict[str, str]] = []
        self.found = False
        self.div_depth = 0
        self.href: str | None = None
        self.text: list[str] = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "div":
            if self.div_depth:
                self.div_depth += 1
            elif "datelist" in (attributes.get("class") or "").split():
                self.found = True
                self.div_depth = 1
        if tag == "a" and self.div_depth:
            self.href = attributes.get("href")
            self.text = []

    def handle_data(self, data):
        if self.href is not None:
            self.text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.href is not None:
            href = self.href.strip()
            url = urljoin(self.page_url, href)
            if href and urlsplit(url).scheme in {"http", "https"}:
                self.links.append({"title": " ".join("".join(self.text).split()), "url": url})
            self.href = None
            self.text = []
        if tag == "div" and self.div_depth:
            self.div_depth -= 1
            if not self.div_depth:
                self.href = None
                self.text = []


def parse_datelist(html: str, page_url: str) -> list[dict[str, str]]:
    parser = DatelistParser(page_url)
    parser.feed(html)
    parser.close()
    if not parser.found:
        raise ValueError(f"No div.datelist found on {page_url}")
    return parser.links


def decode_html(content: bytes, charset: str | None = None) -> str:
    """Honor HTTP/meta encodings; Sina's legacy pages declare GB2312."""
    if not charset:
        match = re.search(br"<meta\b[^>]*charset\s*=\s*[\"']?\s*([\w-]+)", content[:8192], re.I)
        charset = match.group(1).decode("ascii") if match else "gb18030"
    if charset.lower().replace("-", "") in {"gb2312", "gbk"}:
        charset = "gb18030"
    return content.decode(charset)


def fetch_html(page_url: str, timeout: float = 30) -> tuple[str, str]:
    request = Request(page_url, headers={"User-Agent": "Mozilla/5.0", "Accept": "text/html"})
    try:
        with urlopen(request, timeout=timeout) as response:
            html = decode_html(response.read(), response.headers.get_content_charset())
            return html, response.geturl()
    except (OSError, ValueError, LookupError) as error:
        raise RuntimeError(f"Failed to fetch or parse {page_url}: {error}") from error


def fetch_page_links(page_url: str, timeout: float = 30) -> list[dict[str, str]]:
    html, final_url = fetch_html(page_url, timeout)
    return parse_datelist(html, final_url)


class DownloadLinkParser(HTMLParser):
    """Match anchor text even when it contains nested tags or whitespace."""

    def __init__(self, page_url: str):
        super().__init__(convert_charrefs=True)
        self.page_url = page_url
        self.download_url: str | None = None
        self.href: str | None = None
        self.text: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.href = dict(attrs).get("href")
            self.text = []

    def handle_data(self, data):
        if self.href is not None:
            self.text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.href is not None:
            if not self.download_url and re.sub(r"\s+", "", "".join(self.text)) == "下载公告":
                href = self.href.strip()
                url = urljoin(self.page_url, href)
                if href and urlsplit(url).scheme in {"http", "https"}:
                    self.download_url = url
            self.href = None
            self.text = []


def parse_download_link(html: str, page_url: str) -> str:
    parser = DownloadLinkParser(page_url)
    parser.feed(html)
    parser.close()
    if not parser.download_url:
        raise ValueError(f"No 下载公告 link found on {page_url}")
    return parser.download_url


class MissingDownloadLinkError(RuntimeError):
    """An announcement has no downloadable attachment (an expected skip)."""


def is_expected_missing_download(entry: dict) -> bool:
    # Recognize older logs as well as the structured reason on new results.
    return (entry.get("skip_reason") == "NO_DOWNLOAD_LINK"
            or "No 下载公告 link found" in entry.get("error", ""))


def fetch_download_link(page_url: str, timeout: float = 30) -> str:
    html, final_url = fetch_html(page_url, timeout)
    try:
        return parse_download_link(html, final_url)
    except ValueError as error:
        raise MissingDownloadLinkError(f"Failed to parse {page_url}: {error}") from error


def fetch_report_links(stock_code: str, timeout: float = 30) -> dict[str, list[dict[str, str]]]:
    """Return titles and absolute URLs grouped by the four report categories.

    Stock codes must be six-digit strings (preserving leading zeros). A failed
    page raises an error instead of returning an apparently complete result.
    """
    if not isinstance(stock_code, str) or not re.fullmatch(r"[0-9]{6}", stock_code):
        raise ValueError("stock_code must be a six-digit string, e.g. '600519'")
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be a positive finite number")
    urls = [f"{BASE_URL}/corp/go.php/{endpoint}/stockid/{stock_code}/page_type/{page_type}.phtml"
            for endpoint, page_type in REPORT_PAGES.values()]
    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = [executor.submit(fetch_page_links, url, timeout) for url in urls]
        return {category: future.result() for category, future in zip(REPORT_PAGES, futures)}


def excluded_title(title: str) -> bool:
    normalized = re.sub(r"\s+", "", title).upper()
    return any(label in normalized for label in ("英文", "H股", "正文","港股", "偿付能力"))


def fetch_report_download_links(stock_code: str, timeout: float = 30) -> dict[str, list[dict[str, str]]]:
    """Exclude English/H-share announcements; preserve categories and order.

    Each result has title, url (announcement), and download_url. Duplicate detail
    URLs are fetched only once. Unresolvable detail pages remain in the results
    with an empty download_url and an error; other announcements still proceed.
    """
    listings = fetch_report_links(stock_code, timeout)
    filtered = {category: [link for link in links if not excluded_title(link["title"])]
                for category, links in listings.items()}
    urls = dict.fromkeys(link["url"] for links in filtered.values() for link in links)
    with ThreadPoolExecutor(max_workers=4) as executor:
        pending = {url: executor.submit(fetch_download_link, url, timeout) for url in urls}
        downloads = {}
        for url, future in pending.items():
            try:
                downloads[url] = {"download_url": future.result()}
            except MissingDownloadLinkError as error:
                downloads[url] = {"download_url": "", "skip_reason": "NO_DOWNLOAD_LINK", "warning": str(error)}
                print(f"Warning: {error}", file=sys.stderr, flush=True)
            except RuntimeError as error:
                downloads[url] = {"download_url": "", "error": str(error)}
                print(f"Warning: {error}", file=sys.stderr, flush=True)
    return {category: [{**link, **downloads[link["url"]]} for link in links]
            for category, links in filtered.items()}


def download_pdf(download_url: str, destination: Path, timeout: float = 30,
                 referer: str = BASE_URL) -> dict:
    """Use the shared atomic PDF transfer implementation with Sina as referer."""
    return _download_pdf(download_url, destination, timeout, referer, opener=urlopen)


def save_download_log(path: Path, metadata: dict) -> None:
    return _save_download_log(path, metadata)


def report_filename(title: str) -> str:
    return _report_filename(title)


def validate_delay_range(delay_min: float, delay_max: float) -> None:
    return _validate_delay_range(delay_min, delay_max)


def parse_delay(value: str) -> tuple[float, float]:
    return _parse_delay(value)


def record_download(destination: Path, download_url: str) -> str:
    """Hash the completed PDF and enroll it without changing an existing row."""
    pdf_hash, _ = _pdf_hashes(destination)
    with LineItemStorage() as storage:
        storage.store_downloaded_report(pdf_hash, download_url, str(destination.resolve()))
    return pdf_hash


def extract_local_report_metadata(local_path: Path) -> tuple[str | None, str | None]:
    return _extract_local_report_metadata(local_path)


def extract_pdf_creation_time(local_path: Path) -> str | None:
    return _extract_pdf_creation_time(local_path)


def is_non_statement_report(local_path: Path) -> bool:
    return _is_non_statement_report(local_path)


def remove_duplicate_pdfs(directory: Path, entries: list[dict]) -> int:
    return _remove_duplicate_pdfs(directory, entries)


def is_deprecated_report(storage: LineItemStorage, pdf_hash: str) -> bool:
    return _is_deprecated_report(storage, pdf_hash)


def register_local_pdf(storage: LineItemStorage, entry: dict, destination: Path,
                       download_url: str, *, reenroll: bool = False) -> bool:
    """Hash, validate, and enroll a completed or pre-existing local PDF."""
    was_existing = entry.get("status") == "SKIPPED"
    logged_reporting_date = entry.get("reporting_date")
    local_stock_code, reporting_date, _, warnings = populate_local_report_metadata(entry, destination)
    reporting_date = reporting_date or logged_reporting_date
    entry["reporting_date"] = reporting_date
    if logged_reporting_date and reporting_date:
        warnings = [warning for warning in warnings
                    if warning != "reporting_date unavailable from local file name"]
    for warning in warnings:
        print(_red(f"Warning: {destination}: {warning}"), flush=True)

    if not reenroll and storage.get_report_digestion_stage(entry["pdf_hash"]) == "CashFlowOK":
        entry.update(status="SKIPPED", skip_reason="Already CashFlowOK")
        return False

    if is_deprecated_report(storage, entry["pdf_hash"]):
        entry.update(status="DEPRECATED", skip_reason="Already Deprecated")
        return False
    if deprecate_non_statement_report(
        storage, entry, destination, download_url, local_stock_code,
        reporting_date, entry["pdf_creation_time"],
    ):
        entry.update(status="DEPRECATED", skip_reason="No extractable financial statements")
        return False

    storage.store_downloaded_report(
        entry["pdf_hash"], download_url, entry["local_path"],
        stock_code=local_stock_code, reporting_date=reporting_date,
        pdf_creation_date=entry["pdf_creation_time"],
        download_report=json.dumps(entry, ensure_ascii=False, sort_keys=True),
    )
    if local_stock_code and reporting_date:
        groups = storage.find_duplicate_date_reports(local_stock_code)
        conflict = next((group for group in groups if entry["pdf_hash"] in group["pdf_hashes"]), None)
        if conflict:
            creation_dates = conflict.get("pdf_creation_dates", [])
            filenames = [Path(path).name if path else "" for path in conflict["local_paths"]]
            normalized_creation_dates = [
                value if isinstance(value, datetime) else datetime.min.replace(tzinfo=timezone.utc)
                for value in creation_dates
            ]
            if normalized_creation_dates:
                latest_creation_date = max(normalized_creation_dates)
                latest_revision_indexes = [
                    index for index, (creation_date, filename) in enumerate(
                        zip(normalized_creation_dates, filenames)
                    )
                    if creation_date == latest_creation_date
                    and any(marker in filename for marker in REVISION_FILENAME_MARKERS)
                ]
            else:
                latest_revision_indexes = []
            if latest_revision_indexes:
                preferred_index = min(
                    latest_revision_indexes,
                    key=lambda index: filenames[index].casefold(),
                )
                preferred_hash = conflict["pdf_hashes"][preferred_index]
                storage.resolve_duplicate_date_revision(
                    local_stock_code, reporting_date, preferred_hash,
                )
                if preferred_hash == entry["pdf_hash"]:
                    entry["status"] = "SKIPPED" if was_existing else "DONE"
                    entry.pop("error", None)
                    entry.pop("error_stage", None)
                    return True
                entry.update(
                    status="DEPRECATED",
                    skip_reason=f"Superseded by revision report {filenames[preferred_index]}",
                )
                return False
            involved = ", ".join(
                f"{path or pdf_hash} ({pdf_hash})"
                for path, pdf_hash in zip(conflict["local_paths"], conflict["pdf_hashes"])
            )
            entry.update(status="ERROR", error_stage="DuplicateDate")
            entry["error"] = (
                f"Duplicate stock_code/reporting_date {local_stock_code}/"
                f"{reporting_date}: {involved}"
            )
            return False
    if not local_stock_code or not reporting_date:
        storage.update_report_digestion_stage(entry["pdf_hash"], "FileErr")
    entry["status"] = "SKIPPED" if was_existing else "DONE"
    entry.pop("error", None)
    entry.pop("error_stage", None)
    return True


def download_reports(stock_code: str, listings: dict[str, list[dict[str, str]]],
                     output_dir: Path | None = None, timeout: float = 30,
                     *, delay_min: float = 1, delay_max: float = 5,
                     reenroll: bool = False) -> dict:
    """Download unique PDFs serially, preserve existing files, and log attempts.

    downloads.json is updated after each file; previous runs are retained. A
    failed file is recorded and the batch continues. Timestamps are UTC ISO 8601.
    """
    if not isinstance(stock_code, str) or not re.fullmatch(r"[0-9]{6}", stock_code):
        raise ValueError("stock_code must be a six-digit string")
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be a positive finite number")
    validate_delay_range(delay_min, delay_max)
    directory = _stock_download_dir(
        Path(output_dir) if output_dir is not None else DEFAULT_REPORTS_DIR,
        stock_code,
    )
    directory.mkdir(parents=True, exist_ok=True)
    log_path = directory / "downloads.json"
    metadata = json.loads(log_path.read_text(encoding="utf-8")) if log_path.exists() else {"stock_code": stock_code, "downloads": []}
    if not isinstance(metadata, dict) or metadata.get("stock_code") != stock_code or not isinstance(metadata.get("downloads"), list):
        raise ValueError(f"Invalid existing download log: {log_path}")
    metadata["listing_complete"] = False
    save_download_log(log_path, metadata)
    attempted = False
    downloaded_count = skipped_count = failed_count = 0
    seen = set()
    owners = {entry["file"].casefold(): entry["download_url"] for entry in metadata["downloads"]
              if "file" in entry and "download_url" in entry}
    for category, links in listings.items():
        for link in links:
            if excluded_title(link["title"]):
                continue
            url = link.get("download_url", "")
            if is_expected_missing_download(link):
                skipped_count += 1
                now = datetime.now(timezone.utc).isoformat()
                metadata["downloads"].append({
                    **link, "category": category, "status": "SKIPPED",
                    "skip_reason": "NO_DOWNLOAD_LINK", "started_at": now, "finished_at": now,
                })
                save_download_log(log_path, metadata)
                continue
            if not url or link.get("error"):
                failed_count += 1
                now = datetime.now(timezone.utc).isoformat()
                metadata["downloads"].append({
                    **link, "category": category, "status": "ERROR",
                    "error": link.get("error") or "No download URL available",
                    "started_at": now, "finished_at": now,
                })
                save_download_log(log_path, metadata)
                continue
            if url in seen:
                continue
            seen.add(url)
            filename = report_filename(link["title"])
            # Add a suffix only when another URL has claimed the same title.
            if filename.casefold() in owners and owners[filename.casefold()] != url:
                filename = f"{filename[:-4]}-{hashlib.sha256(url.encode()).hexdigest()[:12]}.pdf"
            owners[filename.casefold()] = url
            destination = directory / filename
            entry = {**link, "category": category, "file": filename,
                     "started_at": datetime.now(timezone.utc).isoformat()}
            if destination.exists():
                skipped_count += 1
                entry["status"] = "SKIPPED"
            else:
                if attempted:
                    delay = random.uniform(delay_min, delay_max)
                    print(f"Waiting {delay:.1f}s before next PDF", file=sys.stderr, flush=True)
                    time.sleep(delay)
                attempted = True
                entry["started_at"] = datetime.now(timezone.utc).isoformat()
                print(f"Downloading: {destination}", file=sys.stderr, flush=True)
                try:
                    entry.update(download_pdf(url, destination, timeout, referer=link["url"]))
                    entry["status"] = "DONE"
                    entry["downloaded_at"] = datetime.now(timezone.utc).isoformat()
                    downloaded_count += 1
                except (OSError, ValueError, IncompleteRead) as error:
                    failed_count += 1
                    entry["status"] = "ERROR"
                    entry["error"] = str(error)
                    print(f"Failed: {url}: {error}", file=sys.stderr, flush=True)
            # Register both reused files and newly downloaded PDFs so a database
            # failure can be retried without fetching the file again.
            if entry["status"] in {"DONE", "SKIPPED"}:
                try:
                    with LineItemStorage() as storage:
                        if not storage.database_url:
                            raise RuntimeError("DATABASE_URL is not configured")
                        register_local_pdf(storage, entry, destination, url, reenroll=reenroll)
                    if entry.get("status") == "ERROR":
                        failed_count += 1
                        print(_red(entry["error"]), file=sys.stderr, flush=True)
                    elif entry.get("status") == "DEPRECATED":
                        if entry.get("downloaded_at"):
                            skipped_count += 1
                        print(f"Skipping Deprecated PDF: {destination}", flush=True)
                    elif entry.get("skip_reason") == "Already CashFlowOK":
                        skipped_count += 1
                        print(f"Skipping already completed CashFlowOK PDF: {destination}", flush=True)
                except Exception as error:
                    entry["status"] = "ERROR"
                    entry["error_stage"] = "enrollment"
                    entry["error"] = f"Unable to enroll downloaded PDF: {error}"
                    failed_count += 1
                    print(_red(f"Failed: {destination}: {entry['error']}"), file=sys.stderr, flush=True)
            entry["finished_at"] = datetime.now(timezone.utc).isoformat()
            metadata["downloads"].append(entry)
            save_download_log(log_path, metadata)
    if not log_path.exists():
        save_download_log(log_path, metadata)
    duplicate_count = remove_duplicate_pdfs(directory, metadata["downloads"])
    metadata["listing_complete"] = failed_count == 0
    save_download_log(log_path, metadata)
    failed_summary = f"{failed_count} failed"
    print(
        f"Summary: {downloaded_count} downloaded, {skipped_count} skipped, "
        f"{_red(failed_summary) if failed_count else failed_summary}, "
        f"{duplicate_count} duplicate files removed",
        flush=True,
    )
    return metadata


def completed_downloads(stock_code: str, output_dir: Path | None = None) -> list[dict] | None:
    """Return a completed cached listing when every downloaded PDF is present."""
    directory = _stock_download_dir(
        Path(output_dir) if output_dir is not None else DEFAULT_REPORTS_DIR,
        stock_code,
    )
    log_path = directory / "downloads.json"
    if not log_path.is_file():
        return None
    metadata = json.loads(log_path.read_text(encoding="utf-8"))
    if not isinstance(metadata, dict):
        return None
    entries = metadata.get("downloads")
    if (metadata.get("stock_code") != stock_code or metadata.get("listing_complete") is not True
            or not isinstance(entries, list) or not entries):
        return None
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("status") not in {"DONE", "SKIPPED", "DEPRECATED"}:
            return None
        filename = entry.get("file")
        if filename is not None and (
            not isinstance(filename, str) or Path(filename).name != filename
            or not filename.endswith(".pdf") or not (directory / filename).is_file()
        ):
            return None
    return entries


def enroll_local_reports(stock_code: str, output_dir: Path | None = None, *,
                         reenroll: bool = False) -> int:
    """Enroll/reconcile existing files without contacting Sina."""
    if not re.fullmatch(r"\d{6}", stock_code):
        raise ValueError("Stock code must contain exactly six digits")
    directory = _stock_download_dir(
        Path(output_dir) if output_dir is not None else DEFAULT_REPORTS_DIR,
        stock_code,
    )
    if not directory.is_dir():
        print("Summary: 0 enrolled, 0 failed, 0 duplicate files removed", flush=True)
        return 0
    log_path = directory / "downloads.json"
    metadata = json.loads(log_path.read_text(encoding="utf-8")) if log_path.is_file() else {
        "stock_code": stock_code, "downloads": [],
    }
    if (not isinstance(metadata, dict) or metadata.get("stock_code") != stock_code
            or not isinstance(metadata.get("downloads"), list)):
        raise ValueError(f"Invalid existing download log: {log_path}")
    entries = metadata["downloads"]
    removed = remove_duplicate_pdfs(directory, entries)
    by_filename = {entry.get("file"): entry for entry in entries if isinstance(entry, dict)}
    failed_count = enrolled_count = 0
    with LineItemStorage() as storage:
        if not storage.database_url:
            raise RuntimeError("DATABASE_URL is not configured")
        for destination in sorted(directory.glob("*.pdf"), key=lambda path: path.name.casefold()):
            entry = by_filename.get(destination.name)
            if entry is None:
                local_url = f"local://{stock_code}/{destination.name}"
                entry = {"title": destination.stem, "download_url": local_url,
                         "file": destination.name, "category": "local", "local_only": True}
                entries.append(entry)
                by_filename[destination.name] = entry
            if entry.get("status") == "DUPLICATE":
                continue
            try:
                url = entry.get("download_url") or f"local://{stock_code}/{destination.name}"
                if register_local_pdf(storage, entry, destination, url, reenroll=reenroll):
                    enrolled_count += 1
                    print(f"Enrolled local PDF: {destination}", flush=True)
                elif entry.get("skip_reason") == "Already CashFlowOK":
                    print(f"Skipping already completed CashFlowOK PDF: {destination}", flush=True)
                elif entry.get("status") == "ERROR":
                    failed_count += 1
                    print(_red(entry.get("error", f"Unable to enroll {destination}")),
                          file=sys.stderr, flush=True)
                entry["updated_at"] = datetime.now(timezone.utc).isoformat()
                save_download_log(log_path, metadata)
            except Exception as error:
                failed_count += 1
                entry.update(status="ERROR", error_stage="enrollment", error=str(error))
                print(_red(f"Unable to enroll {destination}: {error}"), file=sys.stderr, flush=True)
                save_download_log(log_path, metadata)
    failed_summary = f"{failed_count} failed"
    print(
        f"Summary: {enrolled_count} enrolled, "
        f"{_red(failed_summary) if failed_count else failed_summary}, "
        f"{removed} duplicate files removed",
        flush=True,
    )
    return int(failed_count > 0)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stock_code", help="Six-digit stock code")
    parser.add_argument("--timeout", type=float, default=30, help="Per-page timeout in seconds")
    parser.add_argument("--delay", type=parse_delay, default=(1, 5), metavar="MIN,MAX",
                        help="Random delay between PDFs in seconds (default: 1,5)")
    parser.add_argument("--output-dir", type=Path, help="PDF root directory (default: project reports/download/)")
    parser.add_argument("--links-only", action="store_true", help="List download URLs without downloading PDFs")
    parser.add_argument("--fetch", action="store_true", help="Fetch the latest Sina listing and download PDFs")
    parser.add_argument("--reenroll", action="store_true",
                        help="Re-enroll reports already at CashFlowOK, resetting them to FileOK")
    args = parser.parse_args(argv)
    try:
        if not re.fullmatch(r"\d{6}", args.stock_code):
            raise ValueError("Stock code must contain exactly six digits")
        if not args.fetch and not args.links_only:
            parser.exit(enroll_local_reports(args.stock_code, args.output_dir, reenroll=args.reenroll))
        local_directory = _stock_download_dir(args.output_dir or DEFAULT_REPORTS_DIR, args.stock_code)
        local_log = local_directory / "downloads.json"
        if args.fetch and local_directory.is_dir():
            logged_files = set()
            if local_log.is_file():
                existing_log = json.loads(local_log.read_text(encoding="utf-8"))
                if (isinstance(existing_log, dict) and existing_log.get("stock_code") == args.stock_code
                        and isinstance(existing_log.get("downloads"), list)):
                    logged_files = {entry.get("file") for entry in existing_log["downloads"]
                                    if isinstance(entry, dict)}
            if any(path.name not in logged_files for path in local_directory.glob("*.pdf")):
                if enroll_local_reports(args.stock_code, args.output_dir, reenroll=args.reenroll):
                    parser.exit(1, _red("Error: unable to enroll one or more existing local PDFs") + "\n")
        if args.fetch and not args.links_only and not args.reenroll:
            cached = completed_downloads(args.stock_code, args.output_dir)
            if cached is not None:
                print(f"All logged reports are downloaded for {args.stock_code}; using completed-download cache.",
                      file=sys.stderr)
                print(f"Summary: 0 downloaded, {len(cached)} skipped, 0 failed, 0 duplicate files removed",
                      flush=True)
                return
        result = fetch_report_download_links(args.stock_code, args.timeout)
        if args.fetch and not args.links_only:
            result = download_reports(args.stock_code, result, args.output_dir, args.timeout,
                                      delay_min=args.delay[0], delay_max=args.delay[1],
                                      reenroll=args.reenroll)
    except (OSError, ValueError, RuntimeError, URLError) as error:
        parser.exit(1, _red(f"Error: {error}") + "\n")
    # print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
