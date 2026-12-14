"""Shared, side-effect-free report identifier detection."""

import re


def extract_pdf_metadata(text: str) -> dict[str, str]:
    """Read source PDF metadata from the Markdown's hidden comments."""
    fields = {
        "pdf_hash": "ORIGINAL_PDF_FILE_HASH",
        "pdf_creation_time": "ORIGINAL_PDF_FILE_CREATION_DATE",
        "pdf_local_path": "ORIGINAL_PDF_FILE",
        "pdf_download_url": "ORIGINAL_PDF_FILE_DOWNLOAD_URL",
    }
    metadata = {}
    for field, marker in fields.items():
        match = re.search(rf"(?m)^[ \t]*<!--[ \t]*{marker}:[ \t]*([^\r\n]*?)[ \t]*-->[ \t]*$", text)
        metadata[field] = match.group(1).strip() if match else ""
    return metadata


def match_stock_code(line: str) -> str | None:
    if sum(not character.isspace() for character in line) > 28:
        return None
    match = re.search(
        r"(?:证券|公司|股票|[Aa]\s*股)\s*代码\s*[：:|]?\s*(\d{6})(?!\d|\.[A-Za-z])",
        line.replace("*", ""),
    )
    return match.group(1) if match else None


def is_balance_sheet_title(line: str) -> bool:
    title = re.sub(r"[ #_\*0-9,、]", "", line)
    return (
        "合并资产负债表" in title
        and len(title) < len("合并资产负债表") + 3
    ) or "合并及银行资产负债表" in title or title.startswith((
        "合并资产负债表及资产负债表", "合并资产负债表和资产负债表",
    ))


def match_dates(line: str) -> list[str]:
    return [
        f"{year}-{month.zfill(2)}-{day.zfill(2)}"
        for year, month, day in re.findall(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日", line)
    ]


def match_reporting_dates(line: str) -> list[str]:
    """Return only quarter-end dates that can represent statement periods.

    Dates such as an annual report's signature date are not reporting dates.
    """
    return [date for date in match_dates(line) if date.endswith((
        "-03-31", "-06-30", "-09-30", "-12-31",
    ))]


def match_filename_reporting_date(text: str) -> str | None:
    """Read a report period from title text, allowing whitespace and Markdown bold."""
    # Local report filenames often separate the year and period with an
    # underscore, e.g. ``600436_2020年_第三季度报告``. Preserve underscores
    # before the year (which separate it from the stock code), but allow one
    # between the year and period.
    compact = re.sub(r"[\s*]+", "", text)
    quarter_match = re.search(r"(?<!\d)(20\d{2})[-_]?q([1-4])(?!\d)", compact, re.I)
    if quarter_match:
        quarter_end = {"1": "03-31", "2": "06-30", "3": "09-30", "4": "12-31"}
        return f"{quarter_match.group(1)}-{quarter_end[quarter_match.group(2)]}"
    match = re.search(r"(?<!\d)(20\d{2})年?[_-]*(年度半年度|年度|年|第一季度|一季度|一季|第三季度|三季度|三季|半年度|半年|中期)(?:财务)?(?:报告|报)", compact)
    if not match:
        return None
    suffix = {
        "年度半年度": "06-30", "年度": "12-31", "年": "12-31", "第一季度": "03-31", "一季度": "03-31", "一季": "03-31",
        "第三季度": "09-30", "三季度": "09-30", "三季": "09-30", "半年度": "06-30", "半年": "06-30",
        "中期": "06-30",
    }
    return f"{match.group(1)}-{suffix[match.group(2)]}"

def match_title_reporting_date(text: str) -> str | None:
    """Read the main cover title's report period, allowing headers before it."""
    compact = re.sub(r"[\s*]+", "", text)
    matches = list(re.finditer(
        r"(?<!\d)(20\d{2})年(年度|第一季度|第三季度|半年度)报告", compact
    ))
    if not matches:
        return None
    # PDF text often starts with a running header that contains an obsolete
    # reporting period, followed by the actual report title on the cover.
    match = matches[-1]
    suffix = {
        "年度": "12-31", "第一季度": "03-31", "第三季度": "09-30", "半年度": "06-30",
    }
    return f"{match.group(1)}-{suffix[match.group(2)]}"


def extract_report_identifiers(text: str) -> tuple[str, str]:
    """Use the digest's first-stock-code and balance-sheet-date rules."""
    stock_code = ""
    reporting_date = ""
    in_balance_sheet = False
    for line in text.splitlines():
        if not stock_code:
            stock_code = match_stock_code(line) or ""
            if stock_code:
                continue
        if not in_balance_sheet:
            in_balance_sheet = is_balance_sheet_title(line)
        elif not reporting_date:
            dates = match_reporting_dates(line)
            if dates and dates.count(dates[0]) >= 1:
                reporting_date = dates[0]
        if stock_code and reporting_date:
            break
    return stock_code, reporting_date
