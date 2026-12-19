"""Audit completed database extractions or a PDF corpus, saving audit.json.

This is a screening tool, not a cell-by-cell certification of financial data.
"""
import argparse
import ast
from collections import Counter, defaultdict, deque
from dataclasses import asdict, dataclass
from functools import partial
from itertools import combinations
import json
from pathlib import Path
import re
import sys
import textwrap
import unicodedata

from extract import (BALANCE_SHEET_SECTION_LABELS, CHINESE_NOTE_SUFFIX, COMBINED_AMOUNT,
                     EXPLICIT_BANK_STATEMENT_TITLES, GROUP_AND_BANK_SCOPE, STATEMENTS, STATEMENT_FIELDS,
                     ReportExtraction, Statement,
                     _bank_statement_item_names, _join_label_across_amounts, _split_trailing_statement_values,
                     _statement_item_names, extract_report)
from line_item_storage import LineItemStorage
from exported_markdown import load_exported_statement_markdown
from report_metadata import match_filename_reporting_date
from statement_parsing import (
    clean_cell_text, format_statement_markdown_row, normalize_markdown_row_caption, normalize_statement_label,
    split_cells, strip_statement_label_numbering, strip_statement_label_role, table_width_issues,
)

PROJECT_DIR = Path(__file__).resolve().parent
NUMBER = re.compile(r"(?<![\d.])[-−]?\d[\d,]*\.\d{2,}(?!\d)")
PAGE_REPORT_HEADER = re.compile(r"(?:[^\d]*公司\s*)?20\d{2}\s*年.*报告(?:全文)?")
PAGE_FRACTION = re.compile(r"\d+\s*[/／]\s*\d+")
MAX_AMOUNT_WARNING_LINES = 3


def _is_page_furniture(lines: list[str], index: int) -> bool:
    line = lines[index].strip()
    if PAGE_FRACTION.fullmatch(line) or PAGE_REPORT_HEADER.fullmatch(line):
        return True
    if not re.fullmatch(r"\d{1,4}", line):
        return False
    # A bare integer can be a financial amount. Only skip it as a page
    # number when the next nonblank line confirms a page break.
    for following_index in range(index + 1, len(lines)):
        if following := lines[following_index].strip():
            return PAGE_REPORT_HEADER.fullmatch(following) is not None
    return False


def audit_report(report: ReportExtraction, pdf_path: Path, *,
                 flagged: dict[str, tuple[set[int], Counter[str]]] | None = None) -> dict:
    """Check metadata, statement structure, boundaries, and amount coverage."""
    entry = {"file": str(pdf_path), "issues": [], "warnings": [], "statements": {}}
    amount_diagnostics: list[str] = []
    amount_gap_lines: set[tuple[str, int]] = set()
    amount_flags: dict[str, tuple[set[int], Counter[str]]] = {}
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
        source_rows = _statement_source_amount_rows(statement, key)
        fragment_matches: set[int] = set()
        amount_gaps = _source_amount_gaps(statement, key, source_rows, fragment_matches=fragment_matches)
        missing_source_amounts = Counter(value for gap in amount_gaps for value in gap.missing)
        missing_numbers = Counter(value for value in missing_source_amounts.elements()
                                  if NUMBER.fullmatch(value.strip("()")))
        total_sum = sum(NUMBER.fullmatch(value.strip("()")) is not None
                        for row in source_rows for value in _amount_values(row.cells[1:]))
        missing_sum = sum(missing_numbers.values())
        entry["statements"][key] = {
            "pages": statement.pages, "rows": len(statement.rows),
            "column_counts": sorted(set(map(len, statement.rows))),
            "source_decimal_sum": total_sum, "missing_decimal_sum": missing_sum,
            "missing_decimal_examples": list(missing_numbers)[:8],
            "missing_numeric_amount_sum": sum(missing_source_amounts.values()),
            "missing_numeric_amount_examples": list(missing_source_amounts)[:8],
        }
        if len(statement.rows) < 10:
            entry["issues"].append(f"{key}{statement.pages}: too few rows ({len(statement.rows)})")
        if len(statement.pages) > 10:
            entry["issues"].append(f"{key}{statement.pages}: unusually long")
        width_issues = table_width_issues(statement.rows)
        for gap in amount_gaps:
            if gap.missing and gap.source_index is not None:
                amount_gap_lines.add((key, gap.source_index))
                labels = _markdown_amount_candidates(statement, key, gap)
                markdown_hint = f" [Markdown: {'; '.join(labels)}]" if labels else ""
                amount_diagnostics.append(
                    f"{key}{statement.pages}: source numeric amounts missing or out of order in Markdown "
                    f"({len(gap.missing)}) — {gap.label}{markdown_hint} (.text line {gap.source_index + 1}): "
                    f"{Counter(gap.missing)}"
                )
        for row_number, expected_width, actual_width in width_issues:
            row = format_statement_markdown_row(statement.rows[row_number - 1])
            entry["issues"].append(
                f"{key}{statement.pages}: row {row_number} has {actual_width} columns; "
                f"expected {expected_width}({row})"
            )
        source_lines = statement.text.splitlines()
        # Any source label absent from the Markdown is a blocking audit issue,
        # including label-only rows that the renderer previously treated as
        # non-blocking review warnings.
        missing_label_lines = _missing_source_label_lines(
            statement, key, source_lines, include_label_only=True, source_rows=source_rows,
            fragment_matches=fragment_matches,
        )
        if missing_label_lines:
            examples = [re.sub(r"\s+", " ", source_lines[number]).strip()
                        for number in sorted(missing_label_lines)[:8]]
            remaining = len(missing_label_lines) - len(examples)
            suffix = f" (+{remaining} more)" if remaining else ""
            entry["issues"].append(
                f"{key}{statement.pages}: source labels missing from Markdown: "
                f"{examples}{suffix}"
            )
        if flagged is not None:
            evidence = ({number for number, _, _ in width_issues}, missing_source_amounts)
            if len(entry["issues"]) > issue_count:
                flagged[key] = evidence
            if missing_source_amounts:
                amount_flags[key] = evidence
    # Count affected source lines across the report, not individual amount cells.
    if len(amount_gap_lines) <= MAX_AMOUNT_WARNING_LINES:
        entry["warnings"].extend(amount_diagnostics)
    else:
        entry["issues"].extend(amount_diagnostics)
        if flagged is not None:
            flagged.update(amount_flags)
    return entry


def _amount_values(cells: list[str]) -> list[str]:
    return [value for cell in cells if COMBINED_AMOUNT.fullmatch(value := cell.strip())
            and re.search(r"\d", value)]


def _split_noted_source_row(line: str) -> list[str]:
    """Split an explicit note and trailing amount cells even across single spaces."""
    prefix, values = _split_trailing_statement_values(line)
    if not values:
        return []
    note = CHINESE_NOTE_SUFFIX.search(prefix)
    if not note or not re.search(r"[\u3400-\u9fff]", label := prefix[:note.start()].strip()):
        return []
    return [label, note[1], *values]


def _amounts_missing_in_order(source: list[str], markdown: list[str]) -> list[str]:
    """Return source amounts outside the longest in-order match."""
    lengths = [[0] * (len(markdown) + 1) for _ in range(len(source) + 1)]
    for i in range(len(source) - 1, -1, -1):
        for j in range(len(markdown) - 1, -1, -1):
            if source[i] == markdown[j]:
                lengths[i][j] = 1 + lengths[i + 1][j + 1]
            else:
                lengths[i][j] = max(lengths[i + 1][j], lengths[i][j + 1])
    missing = []
    i = j = 0
    while i < len(source) and j < len(markdown):
        if source[i] == markdown[j]:
            i += 1
            j += 1
        elif lengths[i + 1][j] >= lengths[i][j + 1]:
            missing.append(source[i])
            i += 1
        else:
            j += 1
    return missing + source[i:]


@dataclass
class _SourceAmountRow:
    cells: list[str]
    index: int
    wrapped_label_indices: tuple[int, ...] = ()


@dataclass
class _AmountGap:
    source_index: int | None
    label: str
    markdown_row: int | None
    missing: list[str]
    wrapped_label_indices: tuple[int, ...] = ()
    source_amounts: tuple[str, ...] = ()


def _markdown_amount_candidates(statement: Statement, family: str, gap: _AmountGap) -> list[str]:
    """Rank rows containing the flagged amounts without changing audit matching."""
    source_amounts = Counter(gap.source_amounts)
    missing_amounts = Counter(gap.missing)
    source_label = _audit_label(gap.label, family)
    candidates = []
    for label, *cells in filter(None, statement.rows):
        amounts = Counter(_amount_values(cells))
        if not label or not missing_amounts <= amounts:
            continue
        normalized = _audit_label(label, family)
        rank = (amounts == source_amounts, source_amounts <= amounts,
                normalized == source_label, normalized.startswith(source_label))
        candidates.append((rank, label))
    if not candidates:
        return []
    best_rank = max(rank for rank, _ in candidates)
    return list(dict.fromkeys(label for rank, label in candidates if rank == best_rank))


def _source_amount_gaps(statement: Statement, family: str,
                        source_rows: list[_SourceAmountRow], *,
                        fragment_matches: set[int] | None = None) -> list[_AmountGap]:
    """Match exact captions in order, then check fragments against unused rows."""
    by_label: dict[str, deque[tuple[int, str, list[str]]]] = defaultdict(deque)
    for row_number, row in enumerate(statement.rows, 1):
        if (row and not re.fullmatch(r"项\s*目|科\s*目|附\s*注", row[0].strip())
                and (label := _audit_label(row[0], family))):
            by_label[label].append((row_number, row[0], _amount_values(row[1:])))

    labeled_source = [(row, _audit_label(row.cells[0], family)) for row in source_rows]
    remaining_source = Counter(label for _, label in labeled_source)
    gaps = []
    for row, label in labeled_source:
        cells = row.cells
        if not label:
            continue
        counterparts = by_label[label]
        source = _amount_values(cells[1:])
        # Bare labels in the PDF text have no amount row. Their empty Markdown
        # placeholders should not shift the pairing of later occurrences.
        if source:
            while len(counterparts) > remaining_source[label] and not counterparts[0][2]:
                counterparts.popleft()
        matched_row, _, markdown = counterparts.popleft() if counterparts else (None, "", [])
        remaining_source[label] -= 1
        missing = _amounts_missing_in_order(source, markdown)
        extra = bool(Counter(markdown) - Counter(source))
        if missing or extra:
            gaps.append(_AmountGap(row.index, cells[0], matched_row, missing, row.wrapped_label_indices,
                                   source_amounts=tuple(source)))
    # Exact matches have already claimed their rows. Never use an amount
    # found in a different row to repair an existing caption match.
    unused_rows = {row_number: (label, tuple(values))
                   for counterparts in by_label.values()
                   for row_number, label, values in counterparts if values}
    complete_labels = _audit_statement_labels(statement, family) if unused_rows and gaps else set()
    unmatched = []
    for gap in gaps:
        if gap.markdown_row is not None or _audit_label(gap.label, family) in complete_labels:
            unmatched.append(gap)
            continue
        fragment = clean_cell_text(gap.label)
        candidates = [row_number for row_number, (caption, values) in unused_rows.items()
                      if gap.source_amounts == values and fragment and fragment in clean_cell_text(caption)]
        if len(candidates) == 1:
            del unused_rows[candidates[0]]
            if fragment_matches is not None and gap.source_index is not None:
                fragment_matches.update((gap.source_index, *gap.wrapped_label_indices))
        else:
            unmatched.append(gap)
    if statement.text.strip():
        unmatched.extend(_AmountGap(None, label, row_number, [])
                         for row_number, (label, _) in unused_rows.items())
    return unmatched


def _parenthesis_balance(text: str) -> int:
    return text.count("(") + text.count("（") - text.count(")") - text.count("）")


def _raw_caption_key(caption: str) -> str:
    """Ignore row markers without rewriting the words of an unfinished caption."""
    return strip_statement_label_role(strip_statement_label_numbering(clean_cell_text(caption)))


def _can_complete_caption(caption, complete_labels, raw_labels, label_key):
    """Check both spellings because normalization can rewrite complete words."""
    normalized = label_key(caption)
    raw = _raw_caption_key(caption)
    return ((normalized and any(name.startswith(normalized) for name in complete_labels))
            or (raw and any(name.startswith(raw) for name in raw_labels)))


def _following_caption(prefix, lines, index, complete_labels, raw_labels, label_key):
    """Join consecutive label-only fragments if they complete a chart caption."""
    fragments = []
    fragment_indices = []
    open_parentheses = _parenthesis_balance(prefix)
    for following_index in range(index + 1, len(lines)):
        fragment = lines[following_index].strip()
        if not fragment or _is_page_furniture(lines, following_index):
            continue
        balance_change = _parenthesis_balance(fragment)
        if re.search(r"\s{2,}", fragment) or not re.search(r"[\u3400-\u9fff]", fragment):
            break
        raw_label = _raw_caption_key(prefix + "".join(fragments) + fragment)
        # A fragment may normalize to a standalone heading, even though its
        # original wording only matches the end of the complete chart caption.
        if (label_key(fragment) in complete_labels and balance_change <= 0
                and (raw_label not in raw_labels or _raw_caption_key(fragment) in raw_labels)):
            break
        fragments.append(fragment)
        fragment_indices.append(following_index)
        open_parentheses += balance_change
        suffix = "".join(fragments)
        caption = _join_label_across_amounts(prefix, suffix, complete_labels, label_key=label_key)
        if caption and open_parentheses == 0:
            return caption, tuple(fragment_indices)
        if not _can_complete_caption(prefix + suffix, complete_labels, raw_labels, label_key):
            break
    return None


def _statement_source_amount_rows(statement: Statement, family: str) -> list[_SourceAmountRow]:
    """Extract labeled numeric rows solely from the saved statement text."""
    label_key = partial(_audit_label, family=family)
    chart_captions = _audit_chart_captions(statement, family)
    complete_labels = {label_key(caption) for caption in chart_captions}
    raw_labels = {_raw_caption_key(caption) for caption in chart_captions}
    text_rows: list[_SourceAmountRow] = []
    used_label_lines: set[int] = set()
    text_lines = statement.text.splitlines()
    for line_index, line in enumerate(text_lines):
        # A footer such as "13 / 18" also ends in a parseable number.
        # Exclude page furniture before interpreting any financial cells.
        if _is_page_furniture(text_lines, line_index):
            continue
        # An amounts-only line can sit between the two pieces of a label.
        fields = line.split()
        if fields and all(COMBINED_AMOUNT.fullmatch(field) for field in fields):
            before = next((i for i in range(line_index - 1, -1, -1) if text_lines[i].strip()), None)
            after = next((i for i in range(line_index + 1, len(text_lines)) if text_lines[i].strip()), None)
            if (before is not None and after is not None
                    and before not in used_label_lines and after not in used_label_lines):
                prefix, suffix = text_lines[before].strip(), text_lines[after].strip()
                if not any(re.search(r"\s{2,}", part) for part in (prefix, suffix)):
                    label = _join_label_across_amounts(prefix, suffix, complete_labels, label_key=label_key)
                    if label:
                        text_rows.append(_SourceAmountRow([label, *fields], line_index, (before, after)))
                        used_label_lines.update((before, after))
            continue
        wrapped_indices = ()
        cells = _split_noted_source_row(line) or [match.group().strip() for match in re.finditer(
            r"\S.*?(?=\s{2,}|$)", line.rstrip(),
        )]
        if len(cells) == 1:
            fields = cells[0].split()
            end = len(fields)
            while end and COMBINED_AMOUNT.fullmatch(fields[end - 1]):
                end -= 1
            if 0 < end < len(fields):
                cells = [" ".join(fields[:end]), *fields[end:]]
        if len(cells) < 2:
            continue
        # Some adjacent amount cells are separated by just one space, even
        # when the note and label columns use wider gaps.
        expanded = cells[:1]
        for cell in cells[1:]:
            fields = cell.split()
            if fields and all(COMBINED_AMOUNT.fullmatch(field) for field in fields):
                expanded.extend(fields)
            else:
                expanded.append(cell)
        cells = expanded
        # A wrapped label can have several label-only lines before the one
        # that carries the amounts. Require a complete chart label to join.
        prefix_indices = []
        label = cells[0]
        for previous_index in range(line_index - 1, -1, -1):
            if previous_index in used_label_lines:
                break  # This fragment already completed an earlier row.
            previous = text_lines[previous_index].strip()
            if not previous or _is_page_furniture(text_lines, previous_index):
                continue
            previous_cells = [match.group().strip() for match in re.finditer(
                r"\S.*?(?=\s{2,}|$)", previous,
            )]
            if len(previous_cells) != 1 or not re.search(r"[\u3400-\u9fff]", previous_cells[0]):
                break
            prefix = previous_cells[0]
            if COMBINED_AMOUNT.fullmatch(cells[0]):
                last_amount = max(index for index, cell in enumerate(cells)
                                  if COMBINED_AMOUNT.fullmatch(cell))
                suffix = "".join(cells[last_amount + 1:])
                joined = prefix + suffix
                if suffix and _audit_label(joined, family) in complete_labels:
                    cells = [joined, *cells[:last_amount + 1]]
                    wrapped_indices = (previous_index,)
                break
            if _starts_separate_balance_sheet_row(prefix, label, family, complete_labels):
                break
            prefix_indices.append(previous_index)
            if joined := _join_label_across_amounts(prefix, label, complete_labels, label_key=label_key):
                cells[0] = joined
                wrapped_indices = tuple(reversed(prefix_indices))
            label = prefix + label
            if _audit_label(prefix, family) in complete_labels:
                break
            # An amount-bearing line can sit in the middle of its caption.
            if not wrapped_indices and _can_complete_caption(label, complete_labels, raw_labels, label_key):
                if following := _following_caption(
                    label, text_lines, line_index, complete_labels, raw_labels, label_key,
                ):
                    cells[0], suffix_indices = following
                    wrapped_indices = (*reversed(prefix_indices), *suffix_indices)
                    break
        if (not re.search(r"[\u3400-\u9fff]", cells[0])
                or re.fullmatch(r"项\s*目|科\s*目|附\s*注", cells[0])
                or cells[0].startswith(("编制单位", "金额单位", "单位", "币种"))
                or re.match(r"\d{4}\s*年", cells[0])):
            continue
        numeric_indexes = [
            index for index, cell in enumerate(cells)
            if index and COMBINED_AMOUNT.fullmatch(cell)
        ]
        if numeric_indexes:
            trailing_label = "".join(cells[numeric_indexes[-1] + 1:])
            joined_label = _audit_label(cells[0] + trailing_label, family)
            if trailing_label and joined_label in complete_labels:
                cells[0] += trailing_label
                cells = cells[:numeric_indexes[-1] + 1]
            elif not wrapped_indices:
                # Join source fragments before comparing with Markdown, even
                # when Markdown omits the complete caption or its amounts.
                if following := _following_caption(
                    cells[0], text_lines, line_index, complete_labels, raw_labels, label_key,
                ):
                    cells[0], wrapped_indices = following
            # Paired statements may reprint the previous page's last subtotal
            # above the new page's rows. The extractor keeps only one copy.
            if (text_rows and cells == text_rows[-1].cells
                    and len(_amount_values(cells[1:])) == 4):
                between = [line.strip() for line in text_lines[text_rows[-1].index + 1:line_index] if line.strip()]
                page_footer = next((index for index, line in enumerate(between)
                                    if re.fullmatch(r"第\s*\d+\s*页", line)), None)
                if (between and between[0].startswith("刊载于") and page_footer is not None
                        and any(GROUP_AND_BANK_SCOPE.fullmatch(line) for line in between[page_footer + 1:])):
                    continue
            text_rows.append(_SourceAmountRow(cells, line_index, wrapped_indices))
            used_label_lines.update(wrapped_indices)
    return text_rows


def _audit_label(value: str, family: str) -> str:
    # A standalone note reference has no item label, even if stripping its
    # section marker would leave a number that looks like a caption.
    if CHINESE_NOTE_SUFFIX.fullmatch(" " + clean_cell_text(value)):
        return ""
    label = normalize_statement_label(value.replace("＊", "*"))
    raw = re.sub(r"\s+", "", value).rstrip("*＊:：")
    # Source column annotations may be appended repeatedly to a caption.
    # Ignore them for suffix checks without normalizing away 净额 itself.
    raw = re.sub(r"(?:\([^()]*\)|（[^（）]*）)+$", "", raw).rstrip("*＊:：")
    # General chart normalization drops 合计 from equity labels. Keep it
    # here so a blank equity section heading cannot consume the total's row.
    if (family == "balance_sheet" and label == "所有者权益"
            and raw.endswith("权益合计")):
        return label + "合计"
    # A cash-flow heading cannot stand in for a total ending in 净额.
    if (family == "cash_flow_statement" and label.endswith("现金流量")
            and raw.endswith("净额")):
        return label + "净额"
    return label


def _audit_chart_captions(statement: Statement, family: str) -> list[str]:
    names = _statement_item_names(family)
    if family in {"cash_flow_statement", "income_statement"} and (
        statement.title in EXPLICIT_BANK_STATEMENT_TITLES
        or any(GROUP_AND_BANK_SCOPE.fullmatch(line.strip()) for line in statement.text.splitlines())
    ):
        names.extend(_bank_statement_item_names(family))
    return names


def _audit_statement_labels(statement: Statement, family: str) -> set[str]:
    return {_audit_label(name, family) for name in _audit_chart_captions(statement, family)}


def _starts_separate_balance_sheet_row(prefix: str, label: str, family: str, complete_labels: set[str]) -> bool:
    """A section heading followed by a complete account is not a wrapped label."""
    return (family == "balance_sheet"
            and _audit_label(prefix, family) in BALANCE_SHEET_SECTION_LABELS
            and _audit_label(label, family) in complete_labels)


def _missing_source_label_lines(statement: Statement, family: str, lines: list[str], *,
                                include_label_only: bool = False,
                                source_rows: list[_SourceAmountRow] | None = None,
                                fragment_matches: set[int] | None = None) -> set[int]:
    """Locate source-text labels absent from the extracted table's label column."""
    def normalized_label(value: str) -> str:
        return _audit_label(value, family)

    markdown_labels = {normalized_label(row[0]) for row in statement.rows if row}
    markdown_captions = {clean_cell_text(row[0]) for row in statement.rows if row}
    chart_captions = _audit_chart_captions(statement, family)
    known_labels = {normalized_label(caption) for caption in chart_captions}
    raw_labels = {_raw_caption_key(caption) for caption in chart_captions}
    # Chart labels define valid complete labels. A coincidental Markdown row
    # such as the fragment "税后净额" must not count as the source label.
    complete_labels = known_labels
    wrapped_labels: dict[str, set[str]] = {}
    continuation_lines = set(fragment_matches or ())
    missing_lines = set()
    if source_rows is None:
        source_rows = _statement_source_amount_rows(statement, family)
    for row in source_rows:
        if row.wrapped_label_indices and row.index not in continuation_lines:
            evidence = (row.index, *row.wrapped_label_indices)
            if normalized_label(row.cells[0]) in markdown_labels:
                continuation_lines.update(evidence)
            elif len(row.wrapped_label_indices) >= 2:
                continuation_lines.update(evidence)
                missing_lines.update(evidence)
    for index, line in enumerate(lines):
        if index in continuation_lines:
            continue
        label_text = line.strip()
        label = normalized_label(label_text)
        if not label:
            continue
        # Prefer the first aligned text cell when the line has numeric table
        # cells after it. This avoids trailing page-column text (for example a
        # stray character at the far right) blocking label detection.
        aligned_cells = [cell.strip() for cell in re.split(r"\s{2,}", label_text)
                         if cell.strip()]
        has_aligned_amounts = (len(aligned_cells) > 1 and any(
            COMBINED_AMOUNT.fullmatch(cell) for cell in aligned_cells[1:]
        ))
        if has_aligned_amounts:
            label_text = aligned_cells[0]
            numeric_indexes = [
                cell_index for cell_index, cell in enumerate(aligned_cells[1:], start=1)
                if COMBINED_AMOUNT.fullmatch(cell)
            ]
            if numeric_indexes and numeric_indexes[-1] + 1 < len(aligned_cells):
                suffix = "".join(aligned_cells[numeric_indexes[-1] + 1:])
                joined_label = normalized_label(label_text + suffix)
                if (joined_label in complete_labels
                        or any(name.startswith(joined_label) for name in complete_labels)):
                    label_text += suffix
        # Otherwise, strip trailing values and note references before matching.
        if label not in wrapped_labels:
            if not has_aligned_amounts:
                fields = label_text.split()
                end = len(fields)
                while end and COMBINED_AMOUNT.fullmatch(fields[end - 1]):
                    end -= 1
                if end == len(fields):
                    # A label-only fragment is covered by a longer Markdown
                    # caption, even if the fragment is itself a chart caption.
                    # This does not establish a match for any amounts.
                    fragment = clean_cell_text(label_text)
                    if (fragment and not _amount_values(fields)
                            and any(fragment in caption for caption in markdown_captions)):
                        continue
                    if len(aligned_cells) == 1 and (following := _following_caption(
                        label_text, lines, index, known_labels, raw_labels, normalized_label,
                    )):
                        caption, fragment_indices = following
                        continuation_lines.update(fragment_indices)
                        if include_label_only and normalized_label(caption) not in markdown_labels:
                            missing_lines.add(index)
                        continue
                    # Look for a chart-recognized continuation first: a
                    # prefix can itself match a chart heading in Markdown.
                    suffix = ""
                    joined_candidate = ""
                    for next_index in range(index + 1, len(lines)):
                        following = lines[next_index].strip()
                        if not following or _is_page_furniture(lines, next_index):
                            continue
                        following_cells = [
                            cell.strip() for cell in re.split(r"\s{2,}", following)
                            if cell.strip()
                        ]
                        numeric_indexes = [
                            cell_index for cell_index, cell in enumerate(following_cells)
                            if COMBINED_AMOUNT.fullmatch(cell)
                        ]
                        if (numeric_indexes and numeric_indexes[0] > 0
                                and re.search(r"[\u3400-\u9fff]", following_cells[0])):
                            suffix = following_cells[0]
                            joined_candidate = normalized_label(label_text + suffix)
                        elif numeric_indexes and numeric_indexes[0] == 0:
                            suffix = "".join(following_cells[numeric_indexes[-1] + 1:])
                            joined_candidate = normalized_label(label_text + suffix)
                        elif (not numeric_indexes and len(aligned_cells) == len(following_cells) == 1
                              and re.search(r"[\u3400-\u9fff]", following)):
                            # Both fragments can be label-only when the source
                            # leaves the row's amount cells blank.
                            joined = normalized_label(label_text + following)
                            if joined in known_labels and joined not in (label, normalized_label(following)):
                                suffix = following
                                joined_candidate = joined
                        if _starts_separate_balance_sheet_row(label_text, suffix, family, known_labels):
                            joined_candidate = ""
                        if suffix and joined_candidate in known_labels:
                            continuation_lines.add(next_index)
                            if joined_candidate not in markdown_labels:
                                if numeric_indexes or include_label_only:
                                    missing_lines.add(index)
                                if numeric_indexes:
                                    missing_lines.add(next_index)
                        break
                    if suffix and joined_candidate in known_labels:
                        continue
                    if (include_label_only and label not in markdown_labels
                            and (label in known_labels or (
                                re.match(r"^\s*其中\s*[：:]", line)
                                and re.search(r"[\u3400-\u9fff]", label_text)
                            ))):
                        missing_lines.add(index)
                    continue
                label_text = " ".join(fields[:end])
            label_text = CHINESE_NOTE_SUFFIX.sub("", label_text).strip()
            if not has_aligned_amounts:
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
                    if not fragment or _is_page_furniture(lines, next_index):
                        continue
                    joined = normalized_label(label_text + fragment)
                    if joined in complete_labels:
                        label = joined
                        continuation_lines.add(next_index)
                    break
        if label and label not in markdown_labels and not (wrapped_labels.get(label, set()) & markdown_labels):
            missing_lines.add(index)
    return missing_lines


def _source_line_as_markdown_row(line: str,
                                column_offsets: list[int] | None = None, *,
                                leading_label: str | None = None) -> str:
    """Render aligned source-text columns as a compact Markdown-style row."""
    if leading_label is None:
        cells = _split_noted_source_row(line)
        if cells and (not column_offsets or len(cells) == len(column_offsets)):
            return "|" + "  |  ".join(cell.replace("|", "\\|") for cell in cells) + "|"
    if column_offsets:
        body = line.rstrip("\r\n")
        spans = list(re.finditer(r"\S.*?(?=\s{2,}|$)", body))
        if spans and len(spans) + (leading_label is not None) <= len(column_offsets):
            def display_offset(text: str) -> int:
                return sum(
                    0 if unicodedata.combining(character)
                    else 2 if unicodedata.east_asian_width(character) in "WF"
                    else 1
                    for character in text
                )

            cells = [span.group().strip().replace("|", "\\|") for span in spans]
            # A label copied from another line reserves column zero, but it
            # must not contribute to any offset measured on the values line.
            if leading_label is None:
                label, *values = cells
                value_spans = spans[1:]
            else:
                label, values = leading_label.replace("|", "\\|"), cells
                value_spans = spans
            actual_offsets = [display_offset(body[:span.end() - 1]) for span in value_spans]
            value_columns = min(
                combinations(range(1, len(column_offsets)), len(values)),
                key=lambda indexes: sum(
                    abs(actual - column_offsets[column])
                    for actual, column in zip(actual_offsets, indexes)
                ),
            )
            cells = [label] + [""] * (len(column_offsets) - 1)
            for cell, column in zip(values, value_columns):
                cells[column] = cell
            rendered = "|" + cells[0]
            for previous, cell in zip(cells, cells[1:]):
                rendered += ("|  " if not previous else "  |  ") + cell
            return rendered + "|"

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
    if leading_label is not None:
        fields.insert(0, leading_label.replace("|", "\\|"))
    return "|" + "  |  ".join(fields) + "|"


def _print_flagged_markdown(report: ReportExtraction,
                            flagged: dict[str, tuple[set[int], Counter[str]]], *,
                            verbose: bool = False) -> None:
    use_color = sys.stdout.isatty()

    def highlight(line: str, color: str = "96") -> str:
        return f"\033[{color}m{line}\033[0m" if use_color else line

    def highlight_inserted_markdown(line: str) -> str:
        line = normalize_markdown_row_caption(line)
        return f"\033[38;5;208m{line}\033[0m" if use_color else line

    numeric_cell = re.compile(
        r"(?:[+\-−]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|"
        r"\([+\-−]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?\))"
    )
    ansi_color = re.compile(r"\033\[[0-9;]*m")

    def cell_spans(line: str) -> list[re.Match[str]]:
        """Find whitespace-aligned source columns without losing offsets."""
        return list(re.finditer(r"\S.*?(?=\s{2,}|$)", line.rstrip("\r\n")))

    def display_offset(text: str) -> int:
        """Return terminal columns occupied by text (including wide CJK glyphs)."""
        offset = 0
        for character in text:
            if unicodedata.combining(character):
                continue
            offset += 2 if unicodedata.east_asian_width(character) in "WF" else 1
        return offset

    def average_column_offsets(source_lines: list[str], column_count: int) -> list[int] | None:
        """Calculate columns' average last-character positions from full rows."""
        offsets: list[list[int]] = [[] for _ in range(column_count)]
        for line in source_lines:
            body = line.rstrip("\r\n")
            spans = cell_spans(body)
            cells = [match.group() for match in spans]
            if (len(cells) != column_count or not all(cell.strip() for cell in cells)
                    or not all(numeric_cell.fullmatch(cell.strip()) for cell in cells[-2:])):
                continue
            for index, match in enumerate(spans):
                offsets[index].append(display_offset(body[:match.end() - 1]))
        if not offsets or not all(offsets):
            return None
        return [round(sum(column) / len(column)) for column in offsets]

    def column_offset_marker(positions: list[int] | None) -> str | None:
        """Place one green star at each column's average last-character position."""
        if not positions:
            return None
        ruler = [" "] * (max(positions) + 1)
        for position in positions:
            ruler[position] = "★" if ruler[position] == " " else ruler[position] + "★"
        marker = "".join(ruler).rstrip()
        return f"\033[92m{marker}\033[0m" if use_color else marker

    def mark_complete_numeric_rows(line: str, expected_cell_count: int) -> str:
        """Star full-width source rows whose final two cells are numeric."""
        body = line.rstrip("\r\n")
        ending = line[len(body):]
        plain_body = ansi_color.sub("", body)
        cells = [cell.strip() for cell in re.split(r"\s{2,}", plain_body.strip())]
        if (len(cells) == expected_cell_count and all(cells)
                and all(numeric_cell.fullmatch(cell) for cell in cells[-2:])):
            star = "★"
            if use_color:
                star = f"\033[92m{star}\033[0m"
            body += " " + star
        return body + ending

    def wrapped_label_details(source_lines: list[str], source_index: int,
                              family: str) -> tuple[str, int | None]:
        """Join label fragments and return an optional following values-line index."""
        current_line = source_lines[source_index]
        first_spans = cell_spans(current_line)
        if not first_spans:
            return "", None
        label_prefix = first_spans[0].group().strip()
        complete_labels = {
            normalize_statement_label(name) for name in _statement_item_names(family)
        }
        numeric_indexes = [
            index for index, span in enumerate(first_spans)
            if COMBINED_AMOUNT.fullmatch(span.group().strip())
        ]
        if numeric_indexes and numeric_indexes[-1] + 1 < len(first_spans):
            same_line_suffix = "".join(
                span.group().strip()
                for span in first_spans[numeric_indexes[-1] + 1:]
            )
            candidate = normalize_statement_label(label_prefix + same_line_suffix)
            if candidate in complete_labels:
                return same_line_suffix, None

        # Only a label-only line can borrow values from the next line.
        # Otherwise normalization can hide a distinct second label and let
        # its amounts replace the current row's amounts.
        if not numeric_indexes:
            for following_index in range(source_index + 1, len(source_lines)):
                following = source_lines[following_index].strip()
                if not following or _is_page_furniture(source_lines, following_index):
                    continue
                spans = cell_spans(following)
                following_amounts = [
                    index for index, span in enumerate(spans)
                    if COMBINED_AMOUNT.fullmatch(span.group().strip())
                ]
                if following_amounts:
                    if following_amounts[0] > 0:
                        suffix = spans[0].group().strip()
                        if not re.search(r"[\u3400-\u9fff]", suffix):
                            break
                    else:
                        suffix = "".join(
                            span.group().strip() for span in spans[following_amounts[-1] + 1:]
                        )
                        if not suffix:
                            # A vertically centered values row can separate
                            # the prefix from its label-only continuation.
                            for suffix_index in range(following_index + 1, len(source_lines)):
                                fragment = source_lines[suffix_index].strip()
                                if not fragment or _is_page_furniture(source_lines, suffix_index):
                                    continue
                                if (len(cell_spans(fragment)) == 1
                                        and re.search(r"[\u3400-\u9fff]", fragment)
                                        and normalize_statement_label(label_prefix + fragment) in complete_labels):
                                    suffix = fragment
                                break
                    if (suffix and normalize_statement_label(label_prefix + suffix) in complete_labels
                            and not _starts_separate_balance_sheet_row(label_prefix, suffix, family, complete_labels)):
                        return suffix, following_index
                break

        suffix = ""
        for following_index in range(source_index + 1, len(source_lines)):
            fragment_line = source_lines[following_index].strip()
            if not fragment_line or _is_page_furniture(source_lines, following_index):
                continue
            spans = cell_spans(fragment_line)
            if len(spans) != 1:
                break
            fragment = spans[0].group().strip()
            if (not re.search(r"[\u3400-\u9fff]", fragment)
                    or COMBINED_AMOUNT.fullmatch(fragment)):
                break
            suffix += fragment
            candidate = normalize_statement_label(label_prefix + suffix)
            if candidate in complete_labels:
                return suffix, None
            if not any(name.startswith(candidate) for name in complete_labels):
                break
        return "", None

    for key in dict.fromkeys(STATEMENTS.values()):
        statement = getattr(report, key)
        if statement is None:
            if verbose:
                print(f"Saved PDF text ({key}.text): unavailable in extraction_report", flush=True)
            continue
        width_rows, _ = flagged.get(key, (set(), Counter()))
        source_rows = _statement_source_amount_rows(statement, key)
        fragment_matches: set[int] = set()
        amount_gaps = _source_amount_gaps(statement, key, source_rows, fragment_matches=fragment_matches)
        missing_labels = _missing_source_label_lines(
            statement, key, statement.text.splitlines(), include_label_only=True, source_rows=source_rows,
            fragment_matches=fragment_matches,
        )
        if not (verbose or key in flagged or missing_labels or amount_gaps):
            continue
        amount_rows = {gap.markdown_row for gap in amount_gaps if gap.markdown_row is not None}
        affected_rows = width_rows | amount_rows
        # Show the same cell counts that the audit measures, not a padded table.
        markdown = statement.markdown(pad_rows=False).rstrip("\n")
        if affected_rows:
            # The Markdown renderer inserts one separator after its first row.
            lines = markdown.splitlines()
            row_start = len(lines) - len(statement.rows) - 1
            for number in affected_rows:
                index = row_start + number - 1 + (number > 1)
                # Structural column-count errors are blocking and red; amount
                # coverage/order discrepancies remain cyan.
                color = "91" if number in width_rows else "96"
                lines[index] = highlight(lines[index], color)
            markdown = "\n".join(lines)
        lines = []
        for source_line in statement.text.splitlines(keepends=True):
            body = source_line.rstrip("\r\n")
            lines.append(body.rstrip(" \t") + source_line[len(body):])
        original_source_lines = [line.rstrip("\r\n") for line in lines]
        populated_numeric_widths = [
            len(spans)
            for line in lines
            if (spans := cell_spans(line)) and len(spans) > 1
            and all(numeric_cell.fullmatch(span.group().strip()) for span in spans[-2:])
        ]
        # Some rows omit a note number, making their non-empty-cell count one
        # less than the statement's real width. Always use the widest row
        # with numeric final cells; narrower rows must not lower the width.
        text_column_count = max(populated_numeric_widths, default=0)
        column_offsets = average_column_offsets(lines, text_column_count)
        column_marker = column_offset_marker(column_offsets)
        amount_issue_lines = {
            index for gap in amount_gaps
            for index in (gap.source_index, *gap.wrapped_label_indices)
            if index is not None
        }
        for index, line in enumerate(lines):
            body = line.rstrip("\r\n")
            line_ending = line[len(body):]
            if index in missing_labels:
                lines[index] = highlight(body, "91") + line_ending
            elif index in amount_issue_lines:
                lines[index] = highlight(body) + line_ending
        inserted_markdown_rows = []
        consumed_continuations: set[int] = set()
        split_rows = {min(row.index, *row.wrapped_label_indices): row for row in source_rows
                      if len(row.wrapped_label_indices) >= 2}
        for index in sorted(missing_labels):
            # All fragments can be highlighted, but together they suggest one row.
            if index in consumed_continuations:
                continue
            if split_row := split_rows.get(index):
                values_line = original_source_lines[split_row.index]
                replacement_position = None
                replacement_label = ""
                replacement_amounts = Counter()
                spans = cell_spans(values_line)
                if spans and not COMBINED_AMOUNT.fullmatch(spans[0].group().strip()):
                    # The amounts line already has a label fragment.
                    # Replace that fragment without shifting the amount columns.
                    fragment = spans[0].group().strip()
                    replacement_position = split_row.index
                    replacement_label = normalize_statement_label(fragment)
                    replacement_amounts = Counter(_amount_values(split_row.cells[1:]))
                    markdown_row = _source_line_as_markdown_row(values_line, column_offsets).replace(
                        fragment.replace("|", "\\|"), split_row.cells[0].replace("|", "\\|"), 1,
                    )
                else:
                    markdown_row = _source_line_as_markdown_row(
                        values_line, column_offsets, leading_label=split_row.cells[0],
                    )
                inserted_markdown_rows.append((index, markdown_row, replacement_position,
                                               replacement_label, replacement_amounts))
                consumed_continuations.update((split_row.index, *split_row.wrapped_label_indices))
                continue
            source_line = original_source_lines[index]
            suffix, continuation_index = wrapped_label_details(
                original_source_lines, index, key,
            )
            if continuation_index is not None:
                continuation_line = original_source_lines[continuation_index]
                continuation_spans = cell_spans(continuation_line)
                numeric_indexes = [
                    span_index for span_index, span in enumerate(continuation_spans)
                    if COMBINED_AMOUNT.fullmatch(span.group().strip())
                ]
                if (numeric_indexes and numeric_indexes[0] > 0 and continuation_spans
                        and normalize_statement_label(
                            continuation_spans[0].group().strip()
                        ) == normalize_statement_label(suffix)):
                    last_numeric = numeric_indexes[-1]
                    # Align the amounts before expanding the short label so
                    # the continuation's original column offsets still apply.
                    values_line = continuation_line[:continuation_spans[last_numeric].end()]
                    markdown_row = _source_line_as_markdown_row(values_line, column_offsets)
                    prefix = cell_spans(source_line)[0].group().strip().replace("|", "\\|")
                    markdown_row = "|" + prefix + markdown_row[1:]
                    replacement_label = normalize_statement_label(
                        continuation_spans[0].group().strip()
                    )
                    replacement_amounts = Counter(
                        span.group().strip() for span in continuation_spans[1:last_numeric + 1]
                        if numeric_cell.fullmatch(span.group().strip())
                    )
                    inserted_markdown_rows.append((
                        index, markdown_row, continuation_index,
                        replacement_label, replacement_amounts,
                    ))
                    consumed_continuations.add(continuation_index)
                    continue
            row_source_line = source_line
            if continuation_index is not None:
                continuation_line = original_source_lines[continuation_index]
                continuation_spans = cell_spans(continuation_line)
                numeric_ends = [
                    span.end() for span in continuation_spans
                    if COMBINED_AMOUNT.fullmatch(span.group().strip())
                ]
                if numeric_ends:
                    label = cell_spans(source_line)[0].group().strip() + suffix
                    markdown_row = _source_line_as_markdown_row(
                        continuation_line[:max(numeric_ends)], column_offsets, leading_label=label,
                    )
                    inserted_markdown_rows.append((index, markdown_row, None, "", Counter()))
                    consumed_continuations.add(continuation_index)
                    continue
            elif suffix and (spans := cell_spans(source_line)):
                numeric_ends = [
                    span.end() for span in spans
                    if COMBINED_AMOUNT.fullmatch(span.group().strip())
                ]
                if numeric_ends:
                    row_source_line = source_line[:max(numeric_ends)]
            markdown_row = _source_line_as_markdown_row(row_source_line, column_offsets)
            if suffix and (spans := cell_spans(source_line)):
                first_cell = spans[0].group().strip().replace("|", "\\|")
                markdown_row = markdown_row.replace(first_cell, first_cell + suffix, 1)
            inserted_markdown_rows.append((index, markdown_row, None, "", Counter()))
        if inserted_markdown_rows:
            markdown_lines = markdown.splitlines()
            table_start = len(markdown_lines) - len(statement.rows) - 1
            table_prefix = markdown_lines[:table_start + 2]
            markdown_rows = markdown_lines[table_start + 2:]

            source_positions: dict[str, list[int]] = {}
            for source_index, source_line in enumerate(original_source_lines):
                if spans := cell_spans(source_line):
                    label = normalize_statement_label(spans[0].group().strip())
                    if label:
                        source_positions.setdefault(label, []).append(source_index)
            used_positions: dict[str, set[int]] = {}
            entries = []
            for row_index, markdown_row in enumerate(markdown_rows, start=1):
                markdown_cells = (
                    statement.rows[row_index]
                    if row_index < len(statement.rows) and statement.rows[row_index]
                    else []
                )
                label = normalize_statement_label(markdown_cells[0]) if markdown_cells else ""
                candidates = source_positions.get(label, [])
                available = [position for position in candidates
                             if position not in used_positions.get(label, set())]
                markdown_amounts = {
                    cell.strip() for cell in markdown_cells[1:]
                    if numeric_cell.fullmatch(cell.strip())
                }
                if available and markdown_amounts:
                    def source_amount_overlap(position: int) -> int:
                        spans = cell_spans(original_source_lines[position])
                        source_amounts = {
                            span.group().strip() for span in spans[1:]
                            if numeric_cell.fullmatch(span.group().strip())
                        }
                        return len(markdown_amounts & source_amounts)

                    best_position = max(available, key=source_amount_overlap)
                    source_index = (best_position if source_amount_overlap(best_position)
                                    else available[0])
                else:
                    source_index = available[0] if available else None
                if source_index is not None:
                    used_positions.setdefault(label, set()).add(source_index)
                entries.append((source_index, markdown_row))

            for (source_index, markdown_row, replace_position,
                 replace_label, replace_amounts) in sorted(inserted_markdown_rows):
                if replace_position is not None:
                    replacement_index = next(
                        (index for index, (position, _) in enumerate(entries)
                         if position == replace_position),
                        None,
                    )
                    if replacement_index is None and replace_label and replace_amounts:
                        for candidate_index, (_, candidate_row) in enumerate(entries):
                            candidate_cells = split_cells(ansi_color.sub("", candidate_row))
                            if (not candidate_cells
                                    or normalize_statement_label(candidate_cells[0]) != replace_label):
                                continue
                            candidate_amounts = Counter(
                                cell.strip() for cell in candidate_cells[1:]
                                if numeric_cell.fullmatch(cell.strip())
                            )
                            if candidate_amounts == replace_amounts:
                                replacement_index = candidate_index
                                break
                    if replacement_index is not None:
                        current_position = entries[replacement_index][0]
                        entries[replacement_index] = (
                            current_position, highlight_inserted_markdown(markdown_row),
                        )
                        continue
                insertion_index = next(
                    (index for index, (position, _) in enumerate(entries)
                     if position is not None and position > source_index),
                    len(entries),
                )
                entries.insert(
                    insertion_index,
                    (source_index, highlight_inserted_markdown(markdown_row)),
                )
            markdown = "\n".join(table_prefix + [row for _, row in entries])
        markdown_lines = markdown.splitlines()
        line_number_width = len(str(len(markdown_lines)))

        def numbered_line(line_number: int, line: str) -> str:
            number = " " * line_number_width if ansi_color.search(line) else str(line_number).rjust(line_number_width)
            return f"{highlight(number, '90')} {line}"

        numbered_markdown = "\n".join(
            numbered_line(line_number, line)
            for line_number, line in enumerate(markdown_lines, 1)
        )
        print(f"--------------------   Extracted Markdown {report.pdf_hash} {key}:\n"
              f"{numbered_markdown}", flush=True)
        lines = [mark_complete_numeric_rows(line, text_column_count) for line in lines]
        source_text = "".join(lines)
        marker_prefix = f"{column_marker}\n" if column_marker else ""
        print(f"Saved PDF text {report.pdf_hash} ({key}.text):\n{marker_prefix}{source_text}",
              end="" if source_text.endswith("\n") else "\n", flush=True)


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
            amount_unit=original.amount_unit if original else None,
            reporting_date=original.reporting_date if original else None,
        ))
    return report


def write_json(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _format_audit_issues(issues: list[str], *, warnings: list[str] | None = None,
                         width: int = 100) -> str:
    """Render audit issues as compact, readable per-line diagnostics."""
    lines = [] if issues else ["PASS with warnings" if warnings else "PASS"]
    missing_prefix = ": source labels missing from Markdown: "
    for issue in issues:
        if missing_prefix in issue:
            heading, details = issue.split(missing_prefix, 1)
            suffix = ""
            match = re.search(r"\s(\(\+\d+ more\))$", details)
            if match:
                suffix = match.group(1)
                details = details[:match.start()]
            try:
                labels = ast.literal_eval(details)
            except (SyntaxError, ValueError):
                labels = None
            if isinstance(labels, list):
                lines.append(f"  - {heading}: source labels missing from Markdown")
                for label in labels:
                    lines.extend(textwrap.wrap(
                        f"    • {label}", width=width, subsequent_indent="      ",
                        break_long_words=False, break_on_hyphens=False,
                    ))
                if suffix:
                    lines.append(f"    {suffix}")
                continue
        if "(|" in issue and issue.endswith("|)"):
            # A Markdown row must stay on one line to show its cell boundaries.
            lines.append(f"  - {issue}")
            continue
        lines.extend(textwrap.wrap(
            f"  - {issue}", width=width, subsequent_indent="    ",
            break_long_words=False, break_on_hyphens=False,
        ))
    for warning in warnings or []:
        lines.extend(textwrap.wrap(
            f"  - WARNING: {warning}", width=width, subsequent_indent="    ",
            break_long_words=False, break_on_hyphens=False,
        ))
    return "\n".join(lines)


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


def _print_statement_audit_summary(pdf_hash: str, report: ReportExtraction | None,
                                  pdf_path: str | Path | None,
                                  flagged: dict[str, tuple[set[int], Counter[str]]]) -> None:
    """Print one colored PASS/FAIL summary line with the absolute report path."""
    statuses = []
    for key in dict.fromkeys(STATEMENTS.values()):
        passed = report is not None and getattr(report, key) is not None and key not in flagged
        status = f"{key}: PASS" if passed else f"{key}:FAIL"
        if sys.stdout.isatty():
            color = "92" if passed else "91"
            status = f"\033[{color}m{status}\033[0m"
        statuses.append(status)
    path = Path(pdf_path or (report.pdf_file if report else "-")).expanduser()
    if not path.is_absolute():
        path = PROJECT_DIR / path
    print(f"{pdf_hash} audit " + ",  ".join(statuses) + f", {path.resolve()}", flush=True)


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
                markdowns = load_exported_statement_markdown(row)
                database_statements = [key for key in STATEMENT_FIELDS if key not in markdowns]
                source = "in-database"
                if markdowns:
                    source = "mixed" if database_statements else "manual-edited"
                print(f"Audit {row['pdf_hash']} {row['stock_code']} {row['reporting_date']}: Markdown source: "
                      f"{source}", flush=True)
                report = load_report_json(row["extraction_report"])
                path = Path(row["local_path"] or report.pdf_file)
                if markdowns:
                    report = _report_with_exported_markdown(report, markdowns)
                if verbose:
                    print(f"  Per-statement Markdown source: exported={list(markdowns)}, "
                          f"database={database_statements}", flush=True)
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
            storage.store_extraction_audit(row["pdf_hash"], entry["issues"], entry["statements"],
                                           warnings=entry.get("warnings"))
            print(f"{index}/{len(rows)} {row['pdf_hash']} {row['local_path']}:\n"
                  f"{_format_audit_issues(entry['issues'], warnings=entry.get('warnings'))}", flush=True)
            if report is not None:
                _print_flagged_markdown(report, flagged, verbose=verbose)
            _print_statement_audit_summary(
                row["pdf_hash"], report, row["local_path"], flagged,
            )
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
        print(f"{index}/{len(files)} {path.name}:\n"
              f"{_format_audit_issues(entry['issues'], warnings=entry.get('warnings'))}", flush=True)
        if report is not None:
            _print_flagged_markdown(report, flagged, verbose=verbose)
        _print_statement_audit_summary(
            report.pdf_hash if report else "", report, relative_path, flagged,
        )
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
