"""Shared PDF download, logging, and local-report utilities."""

import argparse
from hashlib import md5, sha256
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.request import Request, urlopen
from urllib.parse import urlsplit

import pymupdf

from report_metadata import match_filename_reporting_date


SINA_REFERER = "https://vip.stock.finance.sina.com.cn"


def stock_download_dir(output_dir: Path, stock_code: str) -> Path:
    """Return a stock's download directory grouped by its final two digits."""
    if not isinstance(stock_code, str) or not re.fullmatch(r"\d{6}", stock_code):
        raise ValueError("stock_code must be a six-digit string")
    return Path(output_dir) / stock_code[-2:] / stock_code


def download_pdf(download_url: str, destination: Path, timeout: float = 30,
                 referer: str = SINA_REFERER, *, opener=urlopen) -> dict:
    """Fetch and atomically publish a complete PDF."""
    if urlsplit(download_url).scheme not in {"http", "https"}:
        raise ValueError(f"Unsupported download URL: {download_url}")
    request = Request(download_url, headers={"User-Agent": "Mozilla/5.0", "Referer": referer})
    temporary = None
    try:
        with opener(request, timeout=timeout) as response:
            with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=f".{destination.name}.",
                                             suffix=".part", delete=False) as output:
                temporary = Path(output.name)
                size = 0
                header = b""
                tail = b""
                while chunk := response.read(1024 * 1024):
                    output.write(chunk)
                    size += len(chunk)
                    tail = (tail + chunk)[-4096:]
                    if len(header) < 1024:
                        header += chunk[:1024 - len(header)]
                expected = response.headers.get("Content-Length")
                if expected is not None and size != int(expected):
                    raise ValueError(f"Incomplete download: expected {expected} bytes, received {size}")
                if b"%PDF-" not in header:
                    raise ValueError("Response is not a PDF")
                if not re.search(rb"%%EOF\s*$", tail):
                    raise ValueError("Incomplete PDF: missing final %%EOF marker")
                output.flush()
                os.fsync(output.fileno())
            info = {"resolved_url": response.geturl(), "size_bytes": size}
        os.replace(temporary, destination)
        return info
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def save_download_log(path: Path, metadata: dict) -> None:
    """Write a JSON log atomically beside its destination."""
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".downloads-", suffix=".json.tmp", delete=False) as output:
            temporary = Path(output.name)
            json.dump(metadata, output, ensure_ascii=False, indent=2)
            output.write("\n")
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def report_filename(title: str) -> str:
    """Keep readable titles while removing path separators and unsafe characters."""
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", title).strip(" .")
    if stem.lower().endswith(".pdf"):
        stem = stem[:-4]
    stem = stem.encode("utf-8")[:180].decode("utf-8", errors="ignore").rstrip(" .") or "report"
    if re.fullmatch(r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", stem, re.I):
        stem = "_" + stem
    return stem + ".pdf"


def validate_delay_range(delay_min: float, delay_max: float) -> None:
    if not math.isfinite(delay_min) or not math.isfinite(delay_max) or not 0 <= delay_min <= delay_max:
        raise ValueError("delay range must be finite and satisfy 0 <= MIN <= MAX")


def parse_delay(value: str) -> tuple[float, float]:
    """Parse the shared --delay MIN,MAX argument before any network requests."""
    try:
        low, high = value.split(",")
        bounds = (float(low), float(high))
        validate_delay_range(*bounds)
        return bounds
    except ValueError as error:
        raise argparse.ArgumentTypeError("expected MIN,MAX with finite 0 <= MIN <= MAX, e.g. 1,5") from error


def extract_local_report_metadata(local_path: Path) -> tuple[str | None, str | None]:
    """Read stock code from a parent directory and period from the filename."""
    path = Path(local_path).resolve()
    stock_code = next((part for part in reversed(path.parts[:-1])
                       if re.fullmatch(r"\d{6}", part)), None)
    reporting_date = match_filename_reporting_date(path.stem)
    if reporting_date is None:
        match = re.search(r"(?<!\d)(20\d{2})[-_.](0[1-9]|1[0-2])[-_.](0[1-9]|[12]\d|3[01])(?!\d)", path.stem)
        reporting_date = "-".join(match.groups()) if match else None
    return stock_code, reporting_date


def extract_pdf_creation_time(local_path: Path) -> str | None:
    try:
        with pymupdf.open(local_path) as document:
            return (document.metadata or {}).get("creationDate") or None
    except (OSError, RuntimeError, ValueError):
        return None


def pdf_hashes(local_path: Path) -> tuple[str, str]:
    """Compute both identifiers in one streaming read of the PDF."""
    md5_digest = md5(usedforsecurity=False)
    sha256_digest = sha256()
    with Path(local_path).open("rb") as pdf:
        while chunk := pdf.read(1024 * 1024):
            md5_digest.update(chunk)
            sha256_digest.update(chunk)
    return md5_digest.hexdigest(), sha256_digest.hexdigest()


def populate_local_report_metadata(entry: dict, local_path: Path):
    """Populate the shared identifiers, PDF hashes, and warnings on a log row."""
    path = Path(local_path)
    stock_code, reporting_date = extract_local_report_metadata(path)
    creation_time = extract_pdf_creation_time(path)
    warnings = metadata_warnings(stock_code, reporting_date, creation_time)
    entry.update(
        stock_code=stock_code,
        reporting_date=reporting_date,
        pdf_creation_time=creation_time or reporting_date,
        local_path=str(path.resolve()),
    )
    entry["pdf_hash"], entry["sha256_hash"] = pdf_hashes(path)
    if warnings:
        entry["warnings"] = warnings
    else:
        entry.pop("warnings", None)
    return stock_code, reporting_date, creation_time, warnings


def is_non_statement_report(local_path: Path) -> bool:
    """Recognize short report正文/摘要 PDFs containing only analysis tables."""
    try:
        with pymupdf.open(local_path) as document:
            # This heuristic targets short summaries, not full annual reports.
            # Avoid forcing MuPDF through hundreds of pages (and malformed xrefs)
            # merely to establish that a long report is not a short summary.
            if document.page_count > 30:
                return False
            text = "\n".join(page.get_text("text") for page in document)
    except (OSError, RuntimeError, ValueError):
        return False
    compact_lines = [re.sub(r"\s+", "", line) for line in text.splitlines()]
    if not any("报告正文" in line or "报告摘要" in line for line in compact_lines):
        return False
    statement_heading = re.compile(
        r"^(?:\d+[、.]*)?(?:合并(?:及(?:母公司|公司))?|中期合并|"
        r"合并年初(?:到|至)报告期末)?(?:资产负债表|利润表|现金流量表)"
        r"(?:（未经审计）)?$"
    )
    return not any(statement_heading.fullmatch(line) for line in compact_lines)


def metadata_warnings(stock_code, reporting_date, pdf_creation_time) -> list[str]:
    warnings = []
    if not stock_code:
        warnings.append("stock_code unavailable from local file path")
    if not reporting_date:
        warnings.append("reporting_date unavailable from local file name")
    if not pdf_creation_time:
        if reporting_date:
            warnings.append("pdf_creation_time unavailable from PDF metadata; using reporting_date as fallback")
        else:
            warnings.append("pdf_creation_time unavailable from PDF metadata")
    return warnings


def is_deprecated_report(storage, pdf_hash: str) -> bool:
    return storage.get_report_digestion_stage(pdf_hash) == "Deprecated"


def deprecate_non_statement_report(storage, entry, destination, download_url,
                                   stock_code, reporting_date, pdf_creation_time) -> bool:
    """Persist and permanently exclude an analysis-only PDF from extraction."""
    pdf_hash = entry["pdf_hash"]
    if is_deprecated_report(storage, pdf_hash):
        return True
    if not is_non_statement_report(destination):
        return False
    storage.store_downloaded_report(
        pdf_hash, download_url, entry["local_path"],
        stock_code=stock_code, reporting_date=reporting_date,
        pdf_creation_date=pdf_creation_time,
        download_report=json.dumps(entry, ensure_ascii=False, sort_keys=True),
    )
    storage.update_report_digestion_stage(pdf_hash, "Deprecated")
    return True


def remove_duplicate_pdfs(directory: Path, entries) -> int:
    """Remove byte-identical PDFs, retaining the one with the oldest mtime."""
    groups = {}
    for path in Path(directory).glob("*.pdf"):
        try:
            hashes = pdf_hashes(path)
            groups.setdefault(hashes, []).append((path.stat().st_mtime_ns, path))
        except OSError as error:
            print(f"Unable to check duplicate PDF {path}: {error}", file=sys.stderr, flush=True)

    records = entries.values() if isinstance(entries, dict) else entries
    removed = 0
    for matches in groups.values():
        if len(matches) < 2:
            continue
        matches.sort(key=lambda item: (item[0], item[1].name.casefold()))
        oldest = matches[0][1]
        for _, duplicate in matches[1:]:
            duplicate.unlink()
            removed += 1
            for entry in records:
                if isinstance(entry, dict) and entry.get("file") == duplicate.name:
                    entry.update(status="DUPLICATE", duplicate_of=oldest.name)
            records = entries.values() if isinstance(entries, dict) else entries
            print(f"Removed duplicate PDF: {duplicate} (oldest copy: {oldest})", flush=True)
    return removed
