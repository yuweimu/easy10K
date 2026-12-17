#!/usr/bin/env python3
"""Export the full text of one registered PDF as plain text and Markdown."""

import argparse
from pathlib import Path
import sys
import pymupdf

from line_item_storage import LineItemStorage  # noqa: E402

PROJECT_DIR = Path(__file__).resolve().parent


def _get_report_path(pdf_hash: str) -> Path:
    storage = LineItemStorage()
    record = storage.get_report_by_hash(pdf_hash)
    if record is None:
        raise ValueError(f"No registered report found for hash {pdf_hash}")
    raw_path = record.get("local_path")
    if not raw_path:
        raise ValueError(f"Report {pdf_hash} has no registered PDF path")
    path = Path(raw_path).expanduser()
    if not path.is_absolute():
        path = PROJECT_DIR / path
    path = path.resolve()
    if not path.is_file():
        raise FileNotFoundError(f"PDF for {pdf_hash} not found: {path}")
    return path


def _render_exports(pdf_path: Path, pdf_hash: str) -> tuple[str, str]:
    """Extract every page, preserving page boundaries in both export formats."""
    text_sections = []
    markdown_sections = [f"# PDF report {pdf_hash}", f"Source: `{pdf_path}`"]
    with pymupdf.open(pdf_path) as document:
        if not document.page_count:
            raise ValueError(f"PDF {pdf_path} has no pages")
        for page_number, page in enumerate(document, start=1):
            page_text = page.get_text("text", sort=True).rstrip()
            text_sections.append(f"===== Page {page_number} =====\n{page_text}")
            markdown_sections.extend((f"## Page {page_number}", page_text or "*(No extractable text on this page.)*"))
    return "\n\n".join(text_sections) + "\n", "\n\n".join(markdown_sections) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("hash", help="PDF report hash registered in the database")
    parser.add_argument("--output-dir", type=Path, default=Path.cwd(),
                        help="Directory for {hash}.txt and {hash}.md (default: current directory)")
    args = parser.parse_args()
    if Path(args.hash).name != args.hash or args.hash in {".", ".."}:
        parser.error("hash must be a filename-safe identifier")

    try:
        pdf_path = _get_report_path(args.hash)
        text_content, markdown_content = _render_exports(pdf_path, args.hash)
        args.output_dir.mkdir(parents=True, exist_ok=True)
        text_path = args.output_dir / f"{args.hash}.pdf.txt"
        markdown_path = args.output_dir / f"{args.hash}.pdf.md"
        text_path.write_text(text_content, encoding="utf-8")
        markdown_path.write_text(markdown_content, encoding="utf-8")
    except Exception as error:
        print(f"inspect: {error}", file=sys.stderr)
        return 1

    print(f"Wrote {text_path.resolve()}")
    print(f"Wrote {markdown_path.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

