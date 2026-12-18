"""Helpers for manually exported statement Markdown files."""

from pathlib import Path
import re


PROJECT_DIR = Path(__file__).resolve().parent
STATEMENT_SUFFIXES = {
    "balance_sheet": "bs",
    "income_statement": "is",
    "cash_flow_statement": "cf",
}


def _paths_for_stem(stock_code: str, reporting_date: str, pdf_hash: str,
                    stem_code: str) -> dict[str, Path]:
    directory = _stock_export_dir(stock_code)
    stem = f"{stem_code}.{reporting_date}.{pdf_hash}"
    return {
        statement: directory / f"{stem}.{suffix}.md"
        for statement, suffix in STATEMENT_SUFFIXES.items()
    }


def _stock_export_dir(stock_code: str) -> Path:
    """Return the export directory, grouping six-digit codes by their suffix."""
    export_root = PROJECT_DIR / "manual-edit"
    if re.fullmatch(r"\d{6}", stock_code):
        return (export_root / stock_code[-2:] / stock_code).resolve()
    return (export_root / stock_code).resolve()


def exported_markdown_paths(stock_code: str | None, reporting_date: str | None,
                            pdf_hash: str) -> dict[str, Path] | None:
    """Return the canonical export paths when report metadata is usable."""
    if (not stock_code or not re.fullmatch(r"[A-Za-z0-9_-]+", str(stock_code))
            or not reporting_date or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(reporting_date))
            or not re.fullmatch(r"[A-Fa-f0-9]+", pdf_hash)):
        return None
    directory = _stock_export_dir(str(stock_code))
    export_root = (PROJECT_DIR / "manual-edit").resolve()
    if not directory.is_relative_to(export_root):
        return None
    return _paths_for_stem(str(stock_code), str(reporting_date), pdf_hash,
                           str(stock_code))


def _alternate_exported_markdown_paths(report: dict) -> dict[str, Path] | None:
    """Recognize complete exports using the prior extra-leading-zero convention."""
    stock_code = report.get("stock_code")
    reporting_date = report.get("reporting_date")
    pdf_hash = report.get("pdf_hash", "")
    if (not stock_code or not reporting_date
            or not re.fullmatch(r"[A-Za-z0-9_-]+", str(stock_code))
            or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(reporting_date))
            or not re.fullmatch(r"[A-Fa-f0-9]+", pdf_hash)):
        return None
    return _paths_for_stem(str(stock_code), str(reporting_date), pdf_hash,
                           f"0{stock_code}")


def load_exported_markdown(report: dict) -> dict[str, str] | None:
    """Read all three exported files, returning None unless the set is complete."""
    paths = exported_markdown_paths(
        report.get("stock_code"), report.get("reporting_date"), report.get("pdf_hash", ""))
    if paths is None or not all(path.is_file() for path in paths.values()):
        paths = _alternate_exported_markdown_paths(report)
        if paths is None or not all(path.is_file() for path in paths.values()):
            return None
    return {statement: path.read_text(encoding="utf-8") for statement, path in paths.items()}


def load_exported_statement_markdown(report: dict, *statements: str) -> dict[str, str]:
    """Read available exports for the requested statements, or all by default."""
    paths = exported_markdown_paths(
        report.get("stock_code"), report.get("reporting_date"), report.get("pdf_hash", ""))
    if paths is None:
        return {}
    alternate_paths = _alternate_exported_markdown_paths(report) or {}
    markdowns = {}
    for statement in statements or tuple(paths):
        path = paths[statement]
        if path.is_file():
            markdowns[statement] = path.read_text(encoding="utf-8")
        elif (alternate := alternate_paths.get(statement)) and alternate.is_file():
            markdowns[statement] = alternate.read_text(encoding="utf-8")
    return markdowns


def has_exported_markdown(report: dict) -> bool:
    """Whether all three manually exported statement files are present."""
    paths = exported_markdown_paths(
        report.get("stock_code"), report.get("reporting_date"), report.get("pdf_hash", ""))
    if paths and all(path.is_file() for path in paths.values()):
        return True
    paths = _alternate_exported_markdown_paths(report)
    return bool(paths and all(path.is_file() for path in paths.values()))


def markdown_source(report: dict) -> str:
    """Describe whether the pipeline uses manual exports or stored extraction data."""
    if has_exported_markdown(report):
        return "manual-edited"
    return "in-database"
