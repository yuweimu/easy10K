"""Shared Markdown table preparation for statement digesters."""

import re


AMOUNT_UNIT_PATTERN = re.compile(
    r"(?:(?<!编制)(?:金额)?单位(?:[：:]?\s*(?:均为|为))?\s*"
    r"[：:（(]?\s*(?:人民币\s*)?|人民币\s*)"
    r"(百万元|亿元|万元|千元|元)"
)


def split_cells(line: str) -> list[str]:
    return [cell.strip() for cell in re.split(r"(?<!\\)\|", line.strip().strip("|"))]


def table_width_issues(rows: list[list[str]]) -> list[tuple[int, int, int]]:
    """Return rows whose width differs from their table segment's width.

    Extraction keeps the raw rows from each detected table.  A statement may
    contain multiple tables with different note-column layouts, so the width
    is reset whenever another ``项目``/``科目`` header appears. Some PDF
    extractors omit a repeated header between adjacent statement tables; treat
    a sustained run of at least three rows with a different width as a new
    segment, while still flagging isolated width mismatches. If a table has
    no recognizable header, its first row establishes the expected width. The
    returned row numbers are one-based.
    """
    expected_width = None
    issues = []
    index = 0
    while index < len(rows):
        row_number, row = index + 1, rows[index]
        label = row[0].strip() if row else ""
        if label in ("项目", "科目"):
            expected_width = len(row)
            index += 1
            continue
        if expected_width is None:
            expected_width = len(row)
            index += 1
            continue
        if len(row) != expected_width:
            width = len(row)
            run_end = index
            while run_end < len(rows):
                candidate = rows[run_end]
                candidate_label = candidate[0].strip() if candidate else ""
                if candidate_label in ("项目", "科目") or len(candidate) != width:
                    break
                run_end += 1
            if run_end - index >= 3:
                expected_width = width
            else:
                issues.append((row_number, expected_width, width))
        index += 1
    return issues
