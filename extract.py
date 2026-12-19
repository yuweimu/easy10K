"""Extract identifiers and consolidated financial statements from text PDFs.

Usage: python extract.py
Processes registered reports at the FileOK stage using their local_path.
Stores extraction results in the database and prints a statement summary per PDF.
Amounts remain strings so their original precision and units are preserved.
"""

import argparse
from collections import Counter
from collections.abc import Callable
from contextlib import redirect_stdout
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import re
import sys
from types import SimpleNamespace
from typing import get_args

import pymupdf

from report_metadata import (
    match_dates,
    match_dates, match_reporting_dates, match_stock_code, match_title_reporting_date,
)
from line_item_chart import LineItemChart
from line_item_storage import LineItemStorage, ReportDigestionStage
from exported_markdown import has_exported_markdown, markdown_source
from report_sources import normalized_bbox, warm_statement_previews
from statement_parsing import AMOUNT_UNIT_PATTERN, format_statement_markdown_row, normalize_statement_label


GROUP_AND_BANK_PAIRED_TITLES = {
    f"合并{title}{conjunction}{title}": statement
    for title, statement in (
        ("资产负债表", "balance_sheet"),
        ("利润表", "income_statement"),
        ("现金流量表", "cash_flow_statement"),
    )
    for conjunction in ("及", "和")
}
EXPLICIT_BANK_STATEMENT_TITLES = {"合并及银行资产负债表", "合并及银行利润表", "合并及银行现金流量表"}
GROUP_AND_BANK_SCOPE = re.compile(r"(?P<note>附注\s+)?本集团\s+(?P<bank>本银行|本行)")
STATEMENT_HEADER_MARKER = re.compile(r"金额单位|人民币(?:元|千元|百万元)|本集团|本银行|本行|本公司|有限公司|20\d{2}年")
TABLE_CAPTION_LABELS = {"项目", "科目", "报表项目"}
GENERIC_GROUP_AND_BANK_TITLES = {"资产负债表", "利润表", "现金流量表"}
SPLIT_BALANCE_YEARS = re.compile(r"(20\d{2})\s*年\s+(20\d{2})\s*年")
SPLIT_BALANCE_DATES = re.compile(r"附注\s+(\d{1,2}\s*月\s*\d{1,2}\s*日)\s+(\d{1,2}\s*月\s*\d{1,2}\s*日)")
CHINESE_NOTE_SUFFIX = re.compile(
    r"\s+([一二三四五六七八九十]+(?:[、.．]\s*\d+(?:\.\d+)*(?:[（(]\s*\d+\s*[）)])?|"
    r"[（(]\s*\d+(?:\.\d+)*\s*[）)]))\s*$"
)
BALANCE_SHEET_SECTION_LABELS = {"资产", "流动资产", "非流动资产", "负债", "流动负债", "非流动负债"}
STATEMENTS = {
    **GROUP_AND_BANK_PAIRED_TITLES,
    "合并资产负债表": "balance_sheet",
    "合并利润表": "income_statement",
    "利润表": "income_statement",
    "合并现金流量表": "cash_flow_statement",
    "合并年初到报告期末利润表": "income_statement",
    "合并年初到报告期末现金流量表": "cash_flow_statement",
    "合并年初至报告期末利润表": "income_statement",
    "合并年初至报告期末现金流量表": "cash_flow_statement",
    "合并及公司资产负债表": "balance_sheet",
    # Company-only statements can follow the consolidated statement. Keeping
    # their heading recognizable lets extraction stop the consolidated table
    # instead of appending company-only rows as a continuation.
    "公司资产负债表": "balance_sheet",
    "合并及公司利润表": "income_statement",
    "合并及公司现金流量表": "cash_flow_statement",
    "合并及母公司资产负债表": "balance_sheet",
    "合并及银行资产负债表": "balance_sheet",
    "合并及银行利润表": "income_statement",
    "合并及银行现金流量表": "cash_flow_statement",
    "合并及母公司利润表": "income_statement",
    "合并及母公司现金流量表": "cash_flow_statement",
    "资产负债表": "balance_sheet",
    "现金流量表": "cash_flow_statement",
    "中期合并资产负债表": "balance_sheet",
    "中期合并利润表": "income_statement",
    "中期合并现金流量表": "cash_flow_statement",
}
STATEMENT_FIELDS = tuple(dict.fromkeys(STATEMENTS.values()))
MARKDOWN_COLORS = {
    "balance_sheet": "\033[38;2;255;204;153m",  # Light orange
    "income_statement": "\033[38;2;255;255;153m",  # Light yellow
    "cash_flow_statement": "\033[38;2;153;255;153m",  # Light green
}
PROJECT_DIR = Path(__file__).resolve().parent
_LINE_ITEM_CHART = LineItemChart()
STATEMENT_LOOKAHEAD_LINES = 64
MINIMUM_STATEMENT_CANDIDATE_SCORE = 3
STATEMENT_END_PATTERNS = {
    "balance_sheet": re.compile(r"负债[和及].{0,12}权益.{0,12}总计"),
    "income_statement": re.compile(r"稀释每股(?:[（(]亏损[）)]/)?收益"),
    "cash_flow_statement": re.compile(r"[期年].{0,3}末现金[及和]现金等价物(?:余额|(?=$|[\d(（]))"),
}
INCOME_ROW_LIMIT = 120
SIGNOFF_MARKERS = ("法定代表人", "公司负责人", "会计工作负责人", "会计机构负责人")
# The Hengli 2021 annual report's opening balance-sheet page lacks ToUnicode
# maps. The other subsets of these same fonts in this PDF use the same glyph
# IDs and provide the missing maps. Xrefs are valid only for this exact file.
SOURCE_FONT_UNICODE_REPAIRS = {
    "5fecc59511bb9c9996f3ef6055b501d1": {2648: 4806, 2649: 4815, 2650: 4811},
}
BALANCE_SHEET_TITLE_ANCHORS = {
    "货币资金", "结算备付金", "拆出资金", "贵金属", "交易性金融资产",
    "衍生金融资产", "应收票据", "应收账款", "存放同业款项",
    # 2018 financial statements combine these standard balance-sheet rows.
    "以公允价值计量且其变动计入当期损益的金融资产",
    "应收票据及应收账款",
}
PERIOD_END = r"截至20\d{2}年\d{1,2}月\d{1,2}日止(?:\d{1,2}|[一二三四五六七八九十两]{1,3})个月期间"
QUARTER_PERIOD = r"20\d{2}年第?[一二三四1-4]季度"
DATE_RANGE_PERIOD = r"20\d{2}年\d{1,2}月\d{1,2}日[至到](?:20\d{2}年)?\d{1,2}月\d{1,2}日止期间"
MONTH_RANGE_PERIOD = r"20\d{2}年\d{1,2}(?:月)?[—–－\-~～至到]\d{1,2}月"
COMPARATIVE_PERIOD = (
    r"(?:截至20\d{2}年\d{1,2}月\d{1,2}日[和及]20\d{2}年\d{1,2}月\d{1,2}日|"
    r"20\d{2}年\d{1,2}[—–－\-~～至到]\d{1,2}月[和及]20\d{2}年\d{1,2}[—–－\-~～至到]\d{1,2}月)的"
)
HEADING = re.compile(
    r"^(?:[\d一二三四五六七八九十]+(?:-[\d一二三四五六七八九十]+)*[、.．]|"
    r"[（(][\d一二三四五六七八九十]+[）)])?"
    rf"(?:{COMPARATIVE_PERIOD}|{PERIOD_END}|{DATE_RANGE_PERIOD}|20\d{{2}}年\d{{1,2}}月\d{{1,2}}日|20\d{{2}}年度|{QUARTER_PERIOD})?"
    r"(?:未经审计)?"
    rf"((?:{'|'.join(GROUP_AND_BANK_PAIRED_TITLES)}|合并及银行(?:资产负债表|利润表|现金流量表)|"
    r"(?:(?:中期)?合并(?:及(?:母公司|公司))?|合共及公司|母公司|公司)"
    r"(?:资产负债表|(?:年初[到至]报告期末)?利润表|"
    r"(?:年初[到至]报告期末)?现金流量表|所有者权益变动表|股东权益变动表)|"
    r"资产负债表|利润表|现金流量表))"
    r"(?:[（(]资产[）)])?(?:[（(]未经审计[）)])?(?:[（(]续[）)]|[-－—–]续)?$"
)
CONSOLIDATED_TITLES = sorted((title for title in STATEMENTS if title.startswith("合并")), key=len, reverse=True)
EMBEDDED_HEADING = re.compile(
    rf"^.*?({'|'.join(map(re.escape, CONSOLIDATED_TITLES))}|合并.{{0,10}}?(?:利润表|资产负债表|现金流量表)).*$"
)
CONTINUATION_HEADING = re.compile(r"(?:[（(]续[）)]|[-－—–]续)$")
QUARTER_ONLY_CAPTION = re.compile(
    r"(?:截至(?:20\d{2}年)?|自(?:20\d{2}年)?7月1日至)9月30日止"
    r"[3三]个月(?:[（(]7[-–—]9月[）)])?期间"
)


class DuplicateDateError(ValueError):
    """Raised when another registered PDF has the same stock and report date."""


def is_metadata_context_line(line: str) -> bool:
    """Ignore short, blank, and dot-only lines in the metadata lookahead."""
    text = line.strip()
    return len(text) >= 4 and bool(text.strip("."))


def is_statement_lookahead_line(line: str) -> bool:
    """Keep short wrapped label fragments for statement-title detection."""
    text = line.strip()
    return bool(text) and bool(text.strip("."))


def _statement_item_names(title: str) -> list[str]:
    return list(_LINE_ITEM_CHART.item_names(title, canonical_names_first=True))


def _compact_statement_item_names(statement: str) -> set[str]:
    return {re.sub(r"\s+", "", name) for name in _statement_item_names(statement)}


@lru_cache(maxsize=3)
def _bank_statement_item_names(statement: str) -> tuple[str, ...]:
    chart = LineItemChart(Path(__file__).with_name("item-charts") / "banking.txt")
    return tuple(chart.item_names(statement, canonical_names_first=True))


def normalize_item_name(label):
    label = re.sub(r"^(?:[一二三四五六七八九十\d]+[、.．])", "", label)
    label = re.sub(r"^(?:其中|加|减)[：:]", "", label)
    label = re.sub(r"（减少）", "", label)
    label = re.sub(r"（[^）]*(?:净亏损|亏损总额|亏损|损失)[^）]*）$", "", label)
    return label.rstrip("：:")


@lru_cache(maxsize=4096)
def _heading_item_key(label: str) -> str:
    # Some cash-flow statements repeat the verb before 同业; the chart omits it.
    return normalize_statement_label(label).replace("存放中央银行和存放同业", "存放中央银行和同业")


def _join_label_across_amounts(prefix: str, suffix: str, item_names: set[str], *,
                               label_key: Callable[[str], str] = _heading_item_key) -> str | None:
    """Join two label fragments around an amounts-only line if they form a chart item."""
    if not all(re.search(r"[\u3400-\u9fff]", part) for part in (prefix, suffix)):
        return None
    label = prefix + suffix
    key = label_key(label)
    if key in item_names and key not in (label_key(prefix), label_key(suffix)):
        return label
    return None


def _combine_split_item_names(
    blocks: list[str] | tuple[str, ...], normalized_names: dict[str, str],
) -> list[str]:
    """Join PDF text fragments when they form one chart item name.

    Some PDF tables place the numeric cells between two text fragments of the
    same label. Those numeric separators must not prevent us from recognizing
    the label as one chart item.
    """
    names = normalized_names.keys()
    normalized_keys = tuple(key for key in normalized_names.values() if key)
    numeric_block = re.compile(r"[-+−]?(?:\d[\d,]*(?:\.\d+)?|\.\d+)(?:\s+[-+−]?(?:\d[\d,]*(?:\.\d+)?|\.\d+))*")
    empty_amount = re.compile(r"^[-—–]+$")
    other_block = re.compile(r"^[一二三四五六七八九十\d、.．()（）\[\]【】\-－—–\s]+$")
    repeated_page_header = re.compile(r"(?:报告(?:全文)?|股份有限公司|集团有限公司)$")
    amount = r"(?:[-—–－]|[（(]?[-+−]?(?:\d[\d,]*(?:\.\d+)?|\.\d+)[）)]?)"
    amount_suffix = re.compile(rf"\s+{amount}(?:\s+{amount})*\s*$")
    note_suffix = re.compile(
        r"\s+[一二三四五六七八九十]+[、.．]\s*\d+"
        r"(?:[（(]\s*\d+\s*[）)])*\s*$"
    )

    def label_part(block: str) -> str:
        label = amount_suffix.sub("", block).strip()
        # Merged visual lines can place a note reference (七、78（1）)
        # between a wrapped label fragment and its numeric columns.
        return note_suffix.sub("", label).strip()

    def is_separator(block: str) -> bool:
        compact = re.sub(r"\s+", "", block)
        return (not block or numeric_block.fullmatch(block)
                or empty_amount.fullmatch(block) or other_block.fullmatch(block)
                or repeated_page_header.search(compact) is not None)

    combined = []
    index = 0
    while index < len(blocks):
        current = blocks[index].strip()
        label = label_part(current)
        candidate = re.sub(r"\s+", "", normalize_item_name(label))
        partial = candidate and candidate not in names and any(name.startswith(candidate) for name in names)
        if not partial and candidate and not any(candidate.startswith(name) for name in names):
            key = _heading_item_key(label)
            partial = key and key not in normalized_keys and any(name.startswith(key) for name in normalized_keys)
        if partial:
            current = label
            last_consumed = index
            for end in range(index + 1, min(index + 9, len(blocks))):
                fragment = blocks[end].strip()
                if STATEMENT_HEADER_MARKER.search(re.sub(r"\s+", "", fragment)):
                    break
                if is_separator(fragment):
                    continue
                joined = current + label_part(fragment)
                normalized = re.sub(r"\s+", "", normalize_item_name(joined))
                complete = any(normalized.startswith(name) for name in names)
                partial = bool(normalized) and any(name.startswith(normalized) for name in names)
                if not complete and not partial:
                    key = _heading_item_key(joined)
                    complete = any(key.startswith(name) for name in normalized_keys)
                    partial = bool(key) and any(name.startswith(key) for name in normalized_keys)
                if not complete and not partial:
                    break
                current = joined
                last_consumed = end
                if complete:
                    break
            index = last_consumed
        combined.append(current)
        index += 1
    return combined


def _recognized_item_row_indices(rows, item_names) -> set[int]:
    """Recognize complete labels and up to three-row wrapped captions."""
    names = {normalize_statement_label(name) for name in item_names}
    recognized = set()
    for start in range(len(rows)):
        label = ""
        populated = 0
        for end in range(start, min(start + 3, len(rows))):
            cells = rows[end]
            if not cells:
                break
            label += cells[0] or ""
            populated += any((cell or "").strip() for cell in cells[1:])
            if end > start and (populated > 1 or end in recognized):
                break
            if label and normalize_statement_label(label) in names:
                recognized.update(range(start, end + 1))
                break
    return recognized


def _format_bbox(bbox) -> str:
    return "(" + ", ".join(f"{value:.2f}" for value in bbox) + ")"


def _combine_continuation_rows(rows: list[list[str]], statement: str, *,
                               label_only_prefix: bool = False, trace: list[str] | None = None,
                               item_names: list[str] | None = None) -> list[list[str]]:
    """Merge nonnumeric label fragments without replacing the source wording."""
    if item_names is None:
        item_names = _statement_item_names(statement)
    compact_label = lambda value: re.sub(r"\s+", "", normalize_statement_label(value))
    # Keep brackets and wording intact for the primary match. Normalization
    # intentionally removes parenthetical qualifiers, which can hide that a
    # page-break fragment completes a source caption such as
    # ``所有者权益（或股东权益）合计``.
    compact_raw_label = lambda value: re.sub(
        r"\s+", "", value.replace("（", "(").replace("）", ")")
    )
    names = {compact_label(name) for name in item_names}
    raw_names = {compact_raw_label(name) for name in item_names}
    numeric_value = re.compile(
        r"(?<![\w.])[-+−]?\(?\d[\d,]*(?:\.\d+)?\)?(?![\w.])"
    )

    def can_be_item_name(label: str) -> bool:
        normalized = compact_label(label)
        return (normalized in names
                or any(name.startswith(normalized) for name in names)
                or statement == "balance_sheet"
                and re.fullmatch(r"负债.{0,6}权益.{0,8}总计", normalized) is not None)

    def can_be_raw_item_name(label: str) -> bool:
        raw = compact_raw_label(label)
        return raw in raw_names or any(name.startswith(raw) for name in raw_names)

    def is_nonnumeric_row(row: list[str]) -> bool:
        if not row or not row[0]:
            return False
        return not any(numeric_value.search(cell or "") for cell in row[1:])

    combined = []
    index = 0
    while index < len(rows):
        start = index
        current = list(rows[index])
        if current and current[0]:
            end = index + 1
            # A label-only prefix may be followed by its suffix and values.
            # Do not borrow values from an independently recognized row.
            if (end < len(rows) and all(not cell.strip() for cell in current[1:])
                    and rows[end] and rows[end][0]
                    and compact_label(rows[end][0]) not in names
                    and compact_label(current[0] + rows[end][0]) in names):
                current = [current[0] + rows[end][0], *rows[end][1:]]
                index = end
                end += 1
            # Text grids can place the amounts between the two visual lines
            # of a wrapped label. Require an exact chart match before joining.
            if (end + 1 < len(rows) and is_nonnumeric_row(current)
                    and rows[end] and not rows[end][0]
                    and any(numeric_value.search(cell or "")
                            or re.fullmatch(r"[-−－–—]", (cell or "").strip())
                            for cell in rows[end][1:])
                    and is_nonnumeric_row(rows[end + 1])):
                label = current[0] + rows[end + 1][0]
                if compact_label(label) in names or compact_raw_label(label) in raw_names:
                    current = [label, *rows[end][1:]]
                    index = end + 1
                    end = index + 1
            # Wrapped labels can split into fragments longer than a few
            # characters (e.g. ``4.现金流量套期`` + ``损益的有效部分``).
            # A synonym can span the line break, so the first fragment alone
            # need not prefix a normalized chart caption. An exact joined
            # match is sufficient; partial joins still require both prefixes.
            while (not label_only_prefix and end < len(rows)
                   and is_nonnumeric_row(rows[end])):
                continuation = rows[end]
                label = current[0]
                merged_label = label + continuation[0]
                raw_merged = compact_raw_label(merged_label)
                normalized = compact_label(merged_label)
                raw_match = raw_merged in raw_names
                if not raw_match and normalized == compact_label(label):
                    # A stripped qualifier is evidence of a join only when
                    # the next caption-only row closes an open parenthesis.
                    raw_label = compact_raw_label(label)
                    closes_qualifier = (
                        normalized in names and not any(cell.strip() for cell in continuation[1:])
                        and compact_label(continuation[0]) not in names
                        and raw_label.count("(") > raw_label.count(")")
                        and raw_merged.endswith(")") and raw_merged.count("(") == raw_merged.count(")")
                    )
                    if not closes_qualifier:
                        break
                if not raw_match and normalized not in names and not (
                        can_be_raw_item_name(label) and can_be_raw_item_name(merged_label)
                        or can_be_item_name(label) and can_be_item_name(merged_label)):
                    break
                current[0] = merged_label
                index = end
                end += 1
        if trace is not None and index > start:
            trace.append(f"joined neighboring rows {start + 1}–{index + 1} by chart label: "
                         f"{rows[start:index + 1]!r} -> {current!r}")
        combined.append(current)
        index += 1
    return combined


def _markdown_with_merge_diagnostics(statement: "Statement", family: str, *, row_color: str = "") -> str:
    """Annotate stdout only; retry neighboring joins without changing saved rows."""
    names = {normalize_statement_label(name) for name in _statement_item_names(family)}
    annotations = {}
    for index, row in enumerate(statement.rows):
        if (index == 0 or not row or not row[0].strip()
                or any(cell.strip() for cell in row[1:])
                or normalize_statement_label(row[0]) in names):
            continue
        details = [f"unrecognized label-only row; normalized={normalize_statement_label(row[0])!r}"]
        attempted = False
        for neighbor, direction in ((index - 1, "previous"), (index + 1, "next")):
            if neighbor <= 0 or neighbor >= len(statement.rows):
                details.append(f"{direction}: no merge attempted (no neighboring data row)")
                continue
            other = statement.rows[neighbor]
            if not other or not other[0].strip():
                details.append(f"{direction}: no pair merge attempted (neighbor has no label)")
                continue
            attempted = True
            pair = [other, row] if neighbor < index else [row, other]
            candidate = pair[0][0] + pair[1][0]
            retry = _combine_continuation_rows(pair, family)
            if len(retry) == 1:
                reason = "retry succeeded; original extraction left these rows separate"
            elif normalize_statement_label(candidate) not in names:
                reason = "failed: joined normalized label is not a chart item and continuation rules rejected it"
            else:
                reason = "failed: row/value safety guards rejected this join"
            details.append(f"{direction} diagnostic merge retry {candidate!r} "
                           f"(normalized={normalize_statement_label(candidate)!r}): {reason}")
        if not attempted:
            details.append("no neighboring-label merge attempt taken")
        annotations[index] = "; ".join(details)
    lines = statement.markdown().splitlines(keepends=True)
    row_index = -1
    for index, line in enumerate(lines):
        if not line.startswith("| ") or line.startswith("| ---"):
            continue
        row_index += 1
        if row_index in annotations:
            diagnostic = "  [merge diagnostic: " + annotations[row_index] + "]"
            if row_color:
                diagnostic = f"\033[39m{diagnostic}{row_color}"
            lines[index] = line.rstrip("\n") + diagnostic + "\n"
    return "".join(lines)


def _has_ordered_statement_rows(
    blocks: list[str] | tuple[str, ...], title: str, *, minimum_balance_sheet_anchors: int = 3,
) -> bool:
    qualified, _ = _ordered_statement_evidence(
        blocks, title, minimum_balance_sheet_anchors=minimum_balance_sheet_anchors,
    )
    return qualified


def _ordered_statement_evidence(
    blocks: list[str] | tuple[str, ...], title: str, *, minimum_balance_sheet_anchors: int,
    trace: list[str] | None = None,
) -> tuple[bool, int]:
    """Score chart matches in source row order, regardless of chart ordering."""
    names = _statement_item_names(title)
    family = STATEMENTS.get(title, title)
    if family in STATEMENT_FIELDS:
        names = list(dict.fromkeys((*names, *_bank_statement_item_names(family))))
    if not names:
        if trace is not None:
            trace.append("row matching: no chart labels for this heading")
        return False, 0
    normalized_names = {name: _heading_item_key(name) for name in names}
    blocks = _combine_split_item_names(blocks, normalized_names)
    numeric = r"[-+−]?(?:\d[\d,]*(?:\.\d+)?|\.\d+)"
    numeric_block = re.compile(rf"{numeric}(?:\s+{numeric})*")
    empty_amount = re.compile(r"^[-—–]+$")
    page_marker = re.compile(r"^\d+/\d+$")
    other_block = re.compile(r"^[一二三四五六七八九十\d、.．()（）\[\]【】\-－—–\s]+$")
    item_count = 0
    best_item_count = 0
    qualified_item_count = None
    unmatched_label_count = 0
    balance_sheet_anchor_items = set()
    income_statement_multi_period = (
        "利润表" in title
        and any("本期金额" in block for block in blocks)
        and any("上期金额" in block for block in blocks)
        and any("7-9" in block or "7—9" in block for block in blocks)
        and any("1-9" in block or "1—9" in block for block in blocks)
    )
    minimum_item_count = 3 if income_statement_multi_period else 5
    balance_sheet = "资产负债表" in title

    def trace_step(message: str, block: str) -> None:
        if trace is not None:
            score = f"run={item_count}/{minimum_item_count}, best={best_item_count}"
            if balance_sheet:
                score += f", anchors={len(balance_sheet_anchor_items)}/{minimum_balance_sheet_anchors}"
            score += f", unmatched labels={unmatched_label_count}"
            if qualified_item_count is not None:
                score += ", qualified=yes"
            trace.append(f"{message}: {block!r} (score: {score})")

    if trace is not None:
        anchors = f" and {minimum_balance_sheet_anchors} distinct anchors" if balance_sheet else ""
        trace.append(f"row scoring requires {minimum_item_count} matches{anchors}")
        if income_statement_multi_period:
            trace.extend(f"multi-period income caption lowers the row threshold: {line!r}" for line in blocks
                         if re.search(r"本期金额|上期金额|[17][-—]9", line))
    for raw_block in blocks:
        block = raw_block.strip()
        compact_block = re.sub(r"\s+", "", block)
        layout_line = (
            compact_block == "项目"
            or "编制单位" in compact_block
            or compact_block.startswith("单位")
            or "报告期末" in compact_block
            or STATEMENT_HEADER_MARKER.search(compact_block) is not None
            or re.fullmatch(r"[（(]1[-—]9月[）)]", compact_block) is not None
        )
        if ("报告" in compact_block or page_marker.fullmatch(compact_block)
                or layout_line):
            trace_step("layout line ignored", block)
            continue
        if (not block or numeric_block.fullmatch(block) or empty_amount.fullmatch(block)
                or other_block.fullmatch(block)
                or all(COMBINED_AMOUNT.fullmatch(cell) for cell in block.split())):
            trace_step("non-label line ignored", block)
            continue
        item_block = normalize_item_name(block)
        matching_names = [name for name in names if item_block.startswith(name)]
        if not matching_names and item_block:
            matching_names = [name for name in names if name.startswith(item_block)]
        if not matching_names:
            label, _ = _split_trailing_statement_values(block)
            key = _heading_item_key(label)
            if key:
                matching_names = [name for name, normalized in normalized_names.items() if normalized and (
                    key.startswith(normalized) or normalized.startswith(key)
                )]
                if trace is not None and matching_names:
                    trace.append(f"normalized prefix match: {block!r} → {key!r} (chart: {matching_names!r})")
                if not matching_names:
                    matching_names = [name for name, normalized in normalized_names.items()
                                      if normalized.endswith(key)]
                    if trace is not None and matching_names:
                        trace.append(f"normalized postfix match: {block!r} → {key!r} (chart: {matching_names!r})")

        if matching_names:
            anchor = None
            if balance_sheet:
                anchor = next((name for name in BALANCE_SHEET_TITLE_ANCHORS
                               if item_block.startswith(name)), None)
                if anchor:
                    balance_sheet_anchor_items.add(anchor)
            item_count += 1
            best_item_count = max(best_item_count, item_count)
            if (qualified_item_count is None and item_count >= minimum_item_count
                    and (not balance_sheet or len(balance_sheet_anchor_items) >= minimum_balance_sheet_anchors)):
                if trace is None:
                    return True, best_item_count
                # Keep explaining later rows without changing the heading's qualifying score.
                qualified_item_count = best_item_count
            if trace is not None:
                anchor_detail = f"; anchor {anchor!r} ({len(balance_sheet_anchor_items)} distinct)" if anchor else ""
                trace_step(f"matched row {item_count}{anchor_detail}", block)
            continue

        # A balance-sheet breakdown row is not a new section or an anchor.
        if item_count and balance_sheet and compact_block.startswith(("其中：", "其中:")):
            trace_step("balance-sheet breakdown ignored", block)
            continue

        unmatched_label_count += 1
        item_count = max(0, item_count - 1)
        trace_step("unmatched label (-1)", block)
    if qualified_item_count is not None:
        return True, qualified_item_count
    return False, best_item_count


def _has_bank_statement_rows(blocks: list[str] | tuple[str, ...], trace: list[str] | None = None) -> bool:
    """Recognize bank statement tables whose specialized rows are not in the chart.

    Bank reports use labels such as ``存放同业款项`` and ``贵金属`` that do not
    occur in the standard balance-sheet chart.  For this specific title, use
    the report's characteristic multi-column numeric rows as the table signal.
    """
    numeric = re.compile(r"^[（(]?[-+−]?(?:\d[\d,]*(?:\.\d+)?|\.\d+)[）)]?$")
    label_lines = 0
    numeric_lines = 0
    for raw_block in blocks:
        block = raw_block.strip()
        compact = re.sub(r"\s+", "", block)
        if not compact or compact == "项目" or "编制单位" in compact:
            continue
        if re.search(r"[\u3400-\u9fff]", compact):
            label_lines += 1
            if trace is not None:
                trace.append(f"bank fallback label {label_lines}: {block!r}")
        elif numeric.fullmatch(compact) or compact in {"—", "–", "-", "－"}:
            numeric_lines += 1
            if trace is not None:
                trace.append(f"bank fallback amount {numeric_lines}: {block!r}")
        if label_lines >= 5 and numeric_lines >= 10:
            return True
    return False


def _bank_statement_text_rows(lines, top: float, bottom: float, *,
                              balance_sheet: bool = False, table_width: int | None = None) -> list[list[str]]:
    """Recover bank statement rows from aligned text when PDF rules are absent."""
    grouped: list[list[tuple[float, float, str]]] = []
    for bbox, text in lines:
        if bbox[1] < top or bbox[1] >= bottom or not text.strip():
            continue
        y = (bbox[1] + bbox[3]) / 2
        if not grouped or abs(y - grouped[-1][0][0]) > 3.5:
            grouped.append([(y, bbox[0], text.strip())])
        else:
            grouped[-1].append((y, bbox[0], text.strip()))

    numeric = re.compile(r"^[（(]?[-+−]?(?:\d[\d,]*(?:\.\d+)?|\.\d+)[）)]?$")
    rows = []
    for group in grouped:
        cells = [text for _, _, text in sorted(group, key=lambda cell: cell[1])]
        label_cells = [cell for cell in cells if re.search(r"[\u3400-\u9fff]", cell)]
        amounts = [cell for cell in cells if numeric.fullmatch(re.sub(r"\s+", "", cell))
                   or re.sub(r"\s+", "", cell) in {"—", "–", "-", "－"}]
        if not label_cells:
            continue
        label = (" " if balance_sheet else "").join(label_cells)
        if any(marker in label for marker in ("项目", "年度", "月", "编制单位", "审计")):
            continue
        if len(amounts) < 2 and not (balance_sheet and label.rstrip(":：") in BALANCE_SHEET_SECTION_LABELS):
            continue
        note = CHINESE_NOTE_SUFFIX.search(label) if balance_sheet else None
        rows.append((label[:note.start()] if note else label, note[1] if note else "", amounts))
    if not balance_sheet:
        return [[label, *amounts] for label, _, amounts in rows]
    include_note = table_width == 6 or any(note for _, note, _ in rows)
    width = max((len(amounts) for _, _, amounts in rows), default=0)
    return [[label, *([note] if include_note else []), *amounts, *([""] * (width - len(amounts)))]
            for label, note, amounts in rows]


@dataclass(frozen=True)
class StatementHeading:
    title: str
    continuation: bool
    note_table: bool
    quarter_only: bool
    ordered_rows: bool
    metadata: bool
    comparative_columns: bool
    matched_rows: int
    standalone: bool = True

    def rank(self) -> tuple[int, ...]:
        return (
            self.title != "公司资产负债表", not self.note_table, not self.quarter_only, not self.continuation,
            self.ordered_rows, self.standalone, self.metadata, self.comparative_columns,
            self.matched_rows if not self.ordered_rows else 0, _statement_title_priority(self.title),
        )


HEADING_RANK_FIELDS = (
    "not company-only", "not a note table", "not quarter-only", "not a continuation",
    "qualified rows", "standalone heading", "metadata", "comparative columns", "partial row count", "title priority",
)


def _score_statement_heading(match: re.Match[str], following_lines: list[str] | tuple[str, ...], *,
                             trace: list[str] | None = None) -> StatementHeading:
    title = match.group(1)
    if match.re is EMBEDDED_HEADING and title not in STATEMENTS:
        title = next(f"合并{suffix}" for suffix in ("利润表", "资产负债表", "现金流量表") if title.endswith(suffix))
    statement = STATEMENTS.get(title)
    caption_lines = following_lines[:5]
    caption = re.sub(r"\s+", "", "".join(caption_lines))
    # Variance analyses and first-adoption tables reuse statement headings.
    # Prefer any regular statement over one of these, but keep them as fallbacks.
    variance = "项目" in caption and "原因" in caption and re.search(r"(?:增减幅度|变动幅度)", caption)
    adjustment = statement == "balance_sheet" and re.search(
        r"20\d{2}年12月31日20\d{2}年0?1月0?1日(?:调整数|调整金额)", caption,
    )
    balance_columns = ()
    if title == "合并资产负债表":
        regular_column_line = next((line for line in caption_lines if re.fullmatch(
            r"(?:项目|资产)\s+(?:附注\S*\s+)?期末余额\s+(?:年初|期初)余额", line.strip(),
        )), None)
        balance_columns = (regular_column_line,) if regular_column_line else next(
            ((years, dates) for years, dates in zip(caption_lines, caption_lines[1:])
             if SPLIT_BALANCE_YEARS.fullmatch(years.strip()) and SPLIT_BALANCE_DATES.fullmatch(dates.strip())),
            (),
        )
    bank_column_line = next((line for line in caption_lines if GROUP_AND_BANK_SCOPE.fullmatch(line.strip())), None)
    has_bank_balance_sheet_columns = statement == "balance_sheet" and bank_column_line is not None
    if trace is not None:
        if variance:
            trace.extend(f"variance-analysis caption lowers rank: {line!r}" for line in caption_lines
                         if re.search(r"项目|原因|增减幅度|变动幅度", re.sub(r"\s+", "", line)))
        if adjustment:
            evidence = _heading_match_lines(caption_lines, adjustment, r"\s+")
            trace.append(f"first-adoption adjustment caption lowers rank: {evidence}")
        if balance_columns or bank_column_line:
            evidence = (*balance_columns, *((bank_column_line,) if bank_column_line else ()))
            trace.append(f"comparative columns raise rank: {', '.join(map(repr, evidence))}")
        else:
            trace.append(f"comparative columns: no recognized caption in {list(caption_lines)!r}")
    has_statement_rows, matched_rows = _ordered_statement_evidence(
        following_lines, title,
        minimum_balance_sheet_anchors=2 if balance_columns or has_bank_balance_sheet_columns else 3,
        trace=trace,
    )
    if not has_statement_rows and statement == "balance_sheet":
        comparative_rows = _recover_two_column_statement("balance_sheet", following_lines)
        has_statement_rows = bool(comparative_rows)
        if trace is not None and comparative_rows:
            trace.append(f"split comparative caption qualifies rows: {list(following_lines[:3])!r}; "
                         f"closing row: {' | '.join(comparative_rows[-1])!r}")
    if not has_statement_rows and (
        title in GROUP_AND_BANK_PAIRED_TITLES
        or (title in GENERIC_GROUP_AND_BANK_TITLES and bank_column_line is not None)
    ):
        bank_rows = _recover_group_and_bank_rows(list(following_lines), include_scope_header=False)
        complete_rows = [row for row in bank_rows if all(row[-4:])]
        has_statement_rows = len(complete_rows) >= 5
        if trace is not None:
            trace.append(f"bank/group fallback: {len(complete_rows)} complete rows (requires 5)")
            trace.extend(f"bank/group fallback row: {' | '.join(row)!r}" for row in complete_rows[:5])
    bank_statement_context = next((line for line in following_lines[:8] if "银行" in line), None)
    if (not has_statement_rows and bank_statement_context
            and title in {"合并利润表", "利润表", "合并现金流量表",
                          "合并及银行资产负债表", "合并及银行现金流量表"}):
        if trace is not None:
            trace.append(f"bank fallback enabled by: {bank_statement_context!r}")
        has_statement_rows = _has_bank_statement_rows(following_lines, trace)
    quarter_only = bool(statement in ("income_statement", "cash_flow_statement") and following_lines
                        and QUARTER_ONLY_CAPTION.fullmatch(re.sub(r"\s+", "", following_lines[0])))
    if trace is not None:
        if quarter_only:
            trace.append(f"quarter-only period lowers rank: {following_lines[0]!r}")
        if not has_statement_rows:
            trace.append(f"rows did not qualify; best partial ordered run: {matched_rows}")
    return StatementHeading(
        title=title, continuation=bool(CONTINUATION_HEADING.search(match[0])),
        note_table=bool(variance or adjustment), quarter_only=quarter_only, ordered_rows=has_statement_rows,
        metadata=_has_statement_metadata(match, following_lines, trace),
        comparative_columns=bool(balance_columns or bank_column_line),
        matched_rows=matched_rows,
        standalone=match.re is not EMBEDDED_HEADING,
    )


def _heading_match_lines(lines, match: re.Match[str], ignored: str) -> str:
    """Map a match in concatenated caption text back to the contributing lines."""
    evidence = []
    offset = 0
    for line in lines:
        end = offset + len(re.sub(ignored, "", line))
        if offset < match.end() and match.start() < end and offset < end:
            evidence.append(repr(line))
        offset = end
    return ", ".join(evidence)


def _has_statement_metadata(match: re.Match[str], following_lines: list[str] | tuple[str, ...],
                            trace: list[str] | None = None) -> bool:
    title = match.group(1)
    context_lines = [line for line in following_lines if is_metadata_context_line(line)][:5]
    metadata_lines = []
    for line in context_lines:
        # Metadata after another heading belongs to that statement.
        if _match_statement_heading(line):
            break
        metadata_lines.append(line)
    context_lines = [match[0][:match.start(1)], *metadata_lines]
    context = re.sub(r"[\s*#]", "", "".join(context_lines))
    patterns = [
        ("comparative period", COMPARATIVE_PERIOD),
        ("issuer, currency or unit", r"(?:编制单位[：:]?.+?|币种[：:（(]?人民币|(?<!编制)单位[：:（(]?(?:人民币)?[十百千万亿]*元)"),
        ("amount unit", r"单位.{0,3}(?:人民币)?[\s千百万]{0,3}元|人民币[\s千百万]{0,3}元"),
        ("reporting period", r"截至.*?期间"),
        ("audit status", "审计"),
    ]
    if len(context) < 16:
        patterns.append(("short date caption", r"\d{1,2}月\d{1,2}日"))
    if "资产负债表" in title:
        patterns.append(("balance-sheet date", r"(?<!\d)20\d{2}(?:年\d{1,2}月\d{1,2}日|-\d{1,2}-\d{1,2})(?!\d)"))
    elif "利润表" in title or "现金流量表" in title:
        period = r"(?<!\d)20\d{2}年\d{1,2}月(?:\d{1,2}日)?\s*[—–－\-~～至到]\s*(?:\d{1,2}月)?(?:\d{1,2}日)?"
        patterns.extend(("flow reporting period", pattern) for pattern in (
            PERIOD_END, r"(?<!\d)20\d{2}年度", MONTH_RANGE_PERIOD, QUARTER_PERIOD, period,
        ))
    for reason, pattern in patterns:
        if evidence := re.search(pattern, context):
            if trace is not None:
                lines = _heading_match_lines(context_lines, evidence, r"[\s*#]")
                trace.append(f"metadata raises rank ({reason}): {lines}")
            return True
    if trace is not None:
        trace.append(f"metadata: no recognized caption in {metadata_lines!r} or heading prefix")
    return False


def detect_statement_title(text: str, following_lines: list[str] | tuple[str, ...] = ()) -> str | None:
    """Recognize a standalone heading, independently of its optional body evidence."""
    match = _match_statement_heading(text)
    return match[1] if match and not match[1].endswith("权益变动表") else None


def _match_statement_heading(text: str, *, allow_embedded: bool = False) -> re.Match[str] | None:
    if len(text.strip().splitlines()) != 1:
        return None
    heading = re.sub(r"[\s*#]", "", text)
    heading = heading.replace("合共及公司", "合并及公司").replace("中期合并及", "合并及")
    return HEADING.fullmatch(heading) or (EMBEDDED_HEADING.fullmatch(heading) if allow_embedded else None)


def _align_continuation_grid(rows: list[list[str | None]], width: int) -> list[list[str | None]]:
    """Align a grid only if its physical cells agree with the known width."""
    aligned_rows = []
    for row in rows:
        if len(row) <= width:
            aligned_rows.append(row)
            continue
        # None is an absent physical cell, not an intentionally blank cell.
        cells = [cell for cell in row if cell is not None]
        if row[0] is None:
            return rows
        if len(cells) == width:
            aligned_rows.append(cells)
        elif len(cells) == 1:
            # A caption merged across the row contributes no values.
            aligned_rows.append([cells[0], *([""] * (width - 1))])
        else:
            return rows  # The next page may really have a different layout.
    return aligned_rows


def clean_rows(rows: list[list[str | None]], *, statement: str | None = None,
               reporting_date: str | None = None,
               table_width: int | None = None) -> list[list[str]]:
    """Clean rows while preserving the statement table's caption width.

    ``find_tables`` may return a continuation fragment whose note column is
    entirely empty.  Once the first table establishes its caption width, keep
    all columns at that width instead of deleting that empty note column.
    Without an established width, retain the historical cleanup of detector-
    created empty columns.
    """
    if not rows:
        return []
    if table_width is not None:
        rows = _align_continuation_grid(rows, table_width)
    if statement == "balance_sheet":
        separated_rows = []
        for row in rows:
            label, _, detail = (row[0] or "").partition("\n") if row else ("", "", "")
            if (label.strip().rstrip(":：") in BALANCE_SHEET_SECTION_LABELS
                    and detail.strip()):
                separated_rows.append([label])
                row = [detail, *row[1:]]
            separated_rows.append(row)
        rows = separated_rows
    width = max(map(len, rows))
    def clean_cell_text(cell: str | None) -> str:
        text = re.sub(r"\s+", " ", cell or "").strip()
        # Some PDFs glue a footnote marker such as ``1-001`` to the end of
        # the preceding two-decimal amount (for example ``719.811-001``).
        # Keep the amount and discard only that trailing marker.
        return re.sub(
            r"(?P<amount>[+-]?(?:\d[\d,]*)?\.\d{2})\d-\d{3}$",
            r"\g<amount>",
            text,
        )

    cleaned = [
        [clean_cell_text(cell) for cell in row]
        + [""] * (width - len(row))
        for row in rows
    ]
    populated_columns = [i for i in range(width) if any(row[i] for row in cleaned)]
    if table_width is None:
        caption = next((row for row in cleaned
                        if row and row[0] in ("项目", "科目")), None)
        if caption is not None:
            table_width = len(caption)
            # Some ruled balance sheets have spurious grid columns. Compact
            # only a fully identified label/notes/two-dates caption, so actual
            # blank notes in continuation tables still retain their positions.
            if (statement == "balance_sheet" and len(populated_columns) == 4
                    and populated_columns[0] == 0
                    and caption[populated_columns[1]] == "附注"
                    and all(match_reporting_dates(caption[i]) for i in populated_columns[2:])):
                table_width = len(populated_columns)
    if table_width is not None and width == table_width:
        columns = list(range(width))
    else:
        columns = populated_columns
    result = [[row[i] for i in columns] for row in cleaned if any(row)]
    if statement:
        result = _combine_continuation_rows(result, statement)
    return result


@dataclass
class Statement:
    title: str
    pages: list[int] = field(default_factory=list)
    rows: list[list[str]] = field(default_factory=list)
    text: str = ""
    source_rows: list[dict] = field(default_factory=list)
    amount_unit: str | None = None
    reporting_date: str | None = None

    def markdown(self, *, pad_rows: bool = True) -> str:
        """Render captions and rows, optionally preserving uneven row widths."""
        heading_dates = match_reporting_dates(self.text.splitlines()[0]) if self.text else []
        compact_text = re.sub(r"\s+", "", self.text)
        # PDF text extraction can concatenate the caption and the whole table
        # into one line. Keep only caption values, never that complete line.
        # A dated statement heading is more reliable than flattened column
        # headers, which can join one column's year to another column's month.
        captions = heading_dates or match_reporting_dates(compact_text)
        # Later statement rows may contain their own units, such as
        # ``人民币元`` in an EPS label. The first unit caption belongs to
        # the statement header; adding every match makes the digesters see a
        # false conflict with the statement-wide unit.
        amount_unit = AMOUNT_UNIT_PATTERN.search(compact_text)
        if amount_unit:
            captions.append(amount_unit.group(0))
        if self.reporting_date:
            captions.insert(0, self.reporting_date)
        if self.amount_unit:
            captions.append(self.amount_unit)
        caption = "\n".join(dict.fromkeys(captions))
        parts = [f"# {self.title}", caption if self.rows else compact_text]
        if self.rows:
            rows = self.rows
            if pad_rows:
                width = max(map(len, rows))
                rows = [row + [""] * (width - len(row)) for row in rows]
            parts.extend([format_statement_markdown_row(rows[0]),
                          format_statement_markdown_row(["---"] * len(rows[0]))])
            parts.extend(format_statement_markdown_row(row) for row in rows[1:])
        return "\n\n".join(parts[:2]) + "\n\n" + "\n".join(parts[2:]) + "\n"


@dataclass
class ReportExtraction:
    pdf_file: str
    pdf_hash: str = ""
    stock_code: str = ""
    reporting_date: str = ""
    balance_sheet: Statement | None = None
    income_statement: Statement | None = None
    cash_flow_statement: Statement | None = None
    title_reporting_date: str = ""
    balance_sheet_reporting_date: str = ""
    balance_sheet_table_reporting_date: str = ""
    reporting_dates_match: bool | None = None
    warnings: list[str] = field(default_factory=list)


def _reconcile_income_tax_benefit(statement: Statement | None) -> None:
    """Make a printed tax benefit negative when statement totals prove it."""
    if statement is None or "利润表" not in statement.title:
        return

    def compact_label(row: list[str]) -> str:
        return normalize_statement_label(re.sub(r"\s+", "", row[0])) if row else ""

    def find_row(prefix: str) -> list[str] | None:
        return next((row for row in statement.rows
                     if compact_label(row).startswith(prefix)), None)

    pretax = find_row("利润总额")
    tax = find_row("所得税费用")
    net = find_row("净利润")
    if not pretax or not tax or not net:
        return

    def parse(value: str) -> Decimal | None:
        value = re.sub(r"\s+", "", value).replace(",", "")
        if not value:
            return None
        parenthesized = value.startswith(("(", "（")) and value.endswith((")", "）"))
        if parenthesized:
            value = value[1:-1]
        value = value.replace("−", "-").replace("－", "-")
        try:
            amount = Decimal(value)
        except InvalidOperation:
            return None
        return -amount if parenthesized else amount

    for column in range(1, min(len(pretax), len(tax), len(net))):
        pretax_value = parse(pretax[column])
        tax_value = parse(tax[column])
        net_value = parse(net[column])
        if (pretax_value is None or tax_value is None or net_value is None
                or tax_value <= 0):
            continue
        if net_value == pretax_value + tax_value:
            tax[column] = "-" + tax[column].strip()


def page_text_lines(page: pymupdf.Page) -> list[tuple[tuple[float, float, float, float], str]]:
    """Read text lines in the same visual order on each page."""
    lines = []
    for block in page.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT)["blocks"]:
        for line in block.get("lines", []):
            text = "".join(span["text"] for span in line["spans"])
            lines.append((line["bbox"], text))
    return sorted(lines, key=lambda item: (item[0][1], item[0][0]))


def _merge_visual_lines(lines, *, trace: list[str] | None = None) -> list[str]:
    """Join table-cell text fragments that share a visual baseline.

    Some PDFs expose each cell as a separate PyMuPDF text line.  Treating
    those fragments as independent lookahead rows makes statement-title
    validation stop before it has seen enough item labels.
    """
    merged = []
    for index, group in enumerate(_visual_line_groups(lines), 1):
        line = " ".join(text for _, _, text in group)
        merged.append(line)
        if trace is not None:
            fragments = ", ".join(f"{_format_bbox(bbox)} (mid-y={y:.2f})" for y, bbox, _ in group)
            trace.append(f"group/bank visual line {index}: anchor mid-y={group[0][0]:.2f}, "
                         f"3.50 pt tolerance; fragments={fragments}: {line!r}")
    return merged


def _visual_line_groups(lines):
    grouped = []
    for bbox, text in sorted(lines, key=lambda item: (item[0][1], item[0][0])):
        if not text.strip():
            continue
        y = (bbox[1] + bbox[3]) / 2
        if not grouped or abs(y - grouped[-1][0][0]) > 5.0:
            grouped.append([(y, bbox, text.strip())])
        else:
            grouped[-1].append((y, bbox, text.strip()))
    return [sorted(group, key=lambda part: part[1][0]) for group in grouped]


def _read_pdf_hash(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "md5").hexdigest()


def _rank_report_headings(page_lines, *, verbose: bool = False):
    """Score standalone and embedded headings before opening any table."""
    matches = [
        [(index, match) for index, (_, text) in enumerate(lines)
         if (match := _match_statement_heading(text, allow_embedded=True))]
        for lines in page_lines
    ]
    # Only standalone headings can cut off another standalone heading's lookahead.
    standalone_indices = [[index for index, match in page if match.re is HEADING] for page in matches]
    headings = []
    winners = {}
    winner_locations = {}
    if verbose:
        print("Statement heading ranking (compare scores left to right; higher wins):")
    for page, (lines, page_matches) in enumerate(zip(page_lines, matches)):
        page_headings = {}
        for offset, (index, match) in enumerate(page_matches):
            if match.re is HEADING:
                next_index = next((i for i in standalone_indices[page] if i > index), len(lines))
            else:
                # An embedded mention cannot borrow rows from a later heading.
                next_index = page_matches[offset + 1][0] if offset + 1 < len(page_matches) else len(lines)
            following = [line for line in _merge_visual_lines(lines[index + 1:next_index])
                         if is_statement_lookahead_line(line)][:STATEMENT_LOOKAHEAD_LINES]
            remaining = STATEMENT_LOOKAHEAD_LINES - len(following)
            if match.re is HEADING and next_index == len(lines) and remaining and page + 1 < len(page_lines):
                next_heading_index = next(iter(standalone_indices[page + 1]), None)
                next_prefix = page_lines[page + 1][:next_heading_index]
                following.extend([line for line in _merge_visual_lines(next_prefix)
                                  if is_statement_lookahead_line(line)][:remaining])
            trace = [] if verbose else None
            heading = _score_statement_heading(match, following, trace=trace)
            page_headings[index] = heading
            statement = STATEMENTS.get(heading.title)
            if trace is not None:
                location = f"page {page + 1}, text line {index + 1}: {lines[index][1].strip()!r}"
                print(f"  {statement or 'boundary only'} candidate at {location}")
                scores = ", ".join(f"{name}={int(value)}" for name, value in zip(HEADING_RANK_FIELDS, heading.rank()))
                print(f"    score: {scores}")
                for reason in trace:
                    print(f"    {reason}")
                if statement is None:
                    print("    used only as a table boundary, not eligible to win")
            if statement is None:
                continue
            if not heading.standalone and not (heading.ordered_rows and heading.metadata):
                if verbose:
                    print("    embedded candidate rejected: requires statement rows and caption evidence")
                continue
            if heading.matched_rows < MINIMUM_STATEMENT_CANDIDATE_SCORE:
                if verbose:
                    print(f"    \033[91m{statement} candidate rejected: row-matching-score={heading.matched_rows} "
                          f"< {MINIMUM_STATEMENT_CANDIDATE_SCORE}, even without another candidate\033[0m")
                continue
            # Replace only on stronger evidence. Equal candidates retain PDF order.
            winner = winners.get(statement)
            rank = heading.rank()
            winner_rank = winner.rank() if winner is not None else None
            if trace is not None:
                if winner_rank is None:
                    print("    first candidate; provisional leader")
                elif rank == winner_rank:
                    print(f"    equal score; earlier candidate stays ahead ({winner_locations[statement]})")
                else:
                    name, value, previous = next((name, value, previous)
                                                 for name, value, previous in zip(HEADING_RANK_FIELDS, rank, winner_rank)
                                                 if value != previous)
                    outcome = "takes the lead" if value > previous else "stays behind"
                    print(f"    {outcome}: {name}={int(value)} vs {int(previous)} ({winner_locations[statement]})")
            if winner_rank is None or rank > winner_rank:
                winners[statement] = heading
                if trace is not None:
                    winner_locations[statement] = location
        headings.append(page_headings)
    if verbose:
        print("Statement heading winners:")
        for statement in STATEMENT_FIELDS:
            print(f"  {statement}: {winner_locations.get(statement, 'no candidate')}")
    return headings, winners


@lru_cache(maxsize=1)
def _income_total_labels() -> frozenset[str]:
    charts = [_LINE_ITEM_CHART, *(LineItemChart(Path(__file__).with_name("item-charts") / filename)
                                 for filename in ("banking.txt", "insurance.txt"))]
    return frozenset(_heading_item_key(name) for chart in charts
                     for name, item in chart.item_names("income_statement").items()
                     if item.item_id == "is.TCI")


def _income_row_key(line: str) -> str:
    label, _ = _split_trailing_statement_values(line)
    if note := CHINESE_NOTE_SUFFIX.search(label):
        label = label[:note.start()]
    return _heading_item_key(label)


def _matches_total_comprehensive_income(line: str) -> bool:
    return _income_row_key(line) in _income_total_labels()


def _matches_diluted_eps(line: str) -> bool:
    return STATEMENT_END_PATTERNS["income_statement"].search(re.sub(r"\s+", "", line)) is not None


INCOME_END_MARKERS = (_matches_diluted_eps, _matches_total_comprehensive_income)


def _previous_income_end_markers(active: Statement) -> set[Callable[[str], bool]]:
    labels = [*active.text.splitlines(), *(row[0] for row in active.rows if row)]
    return {marker for marker in INCOME_END_MARKERS if any(marker(label) for label in labels)}


def _find_page_boundaries(lines, headings, winners, active: Statement | None, *, trace=None):
    boundaries = []
    current_title = active.title if active else None
    current_statement = STATEMENTS.get(current_title)
    previous_text = re.sub(r"\s+", "", active.text) if active else ""
    income_markers_seen = (
        _previous_income_end_markers(active) if active and current_statement == "income_statement" else set()
    )
    statement_end_seen = bool(current_statement and (
        len(income_markers_seen) == len(INCOME_END_MARKERS) if current_statement == "income_statement"
        else STATEMENT_END_PATTERNS[current_statement].search(previous_text)
    ))
    for index, (bbox, text) in enumerate(lines):
        compact = re.sub(r"\s+", "", text)
        if current_statement == "income_statement":
            income_markers_seen.update(marker for marker in INCOME_END_MARKERS if marker(text))
            statement_end_seen = len(income_markers_seen) == len(INCOME_END_MARKERS)
        elif current_statement and STATEMENT_END_PATTERNS[current_statement].search(compact):
            statement_end_seen = True
        if statement_end_seen and any(marker in compact for marker in SIGNOFF_MARKERS):
            if trace is not None:
                trace.append(f"close at sign-off {text!r}, bbox={_format_bbox(bbox)}")
            boundaries.append((bbox, None))
            current_title = current_statement = None
            statement_end_seen = False
            continue

        heading = headings.get(index)
        if heading is None:
            continue
        statement = STATEMENTS.get(heading.title)
        winner = winners.get(statement)
        tied_alternative = statement == current_statement and winner is not None and heading.rank() == winner.rank()
        separate_table = not heading.continuation and (heading.note_table or heading.quarter_only
                                                        or heading.ordered_rows or tied_alternative)
        if heading is winner:
            if trace is not None:
                trace.append(f"start selected heading {heading.title!r}, bbox={_format_bbox(bbox)}")
            boundaries.append((bbox, heading.title))
            current_title, current_statement = heading.title, statement
            statement_end_seen = False
            income_markers_seen.clear()
        elif (current_title == heading.title and heading.continuation
              and (not statement_end_seen or current_statement == "income_statement")
              and (heading.standalone or heading.metadata)):
            if trace is not None:
                trace.append(f"continue at heading {heading.title!r}, bbox={_format_bbox(bbox)}")
            boundaries.append((bbox, heading.title))
        elif (current_title and heading.standalone
              and (statement is None or heading.title == "公司资产负债表" or separate_table)):
            if trace is not None:
                trace.append(f"close at separate heading {heading.title!r}, bbox={_format_bbox(bbox)}")
            # A separate table may end the selected region without becoming an output.
            boundaries.append((bbox, None))
            current_title = current_statement = None
            statement_end_seen = False
        elif trace is not None:
            trace.append(f"ignore non-selected heading {heading.title!r}, bbox={_format_bbox(bbox)}")
    return boundaries


def _statement_ending(matches: Callable[[str], bool], lines, top: float, bottom: float, table_data):
    ending = min((bbox[3] for bbox, line in lines
                  if top <= bbox[1] and bbox[3] <= bottom
                  and matches(line)), default=None)
    for table, extracted in table_data:
        for row, cells in zip(table.rows, extracted):
            if top <= row.bbox[1] < bottom and matches(" ".join(cell or "" for cell in cells)):
                if ending is None or row.bbox[1] <= ending <= row.bbox[3]:
                    ending = row.bbox[3]
    return ending


def _income_statement_ending(active: Statement, lines, top: float, bottom: float, table_data) -> float | None:
    """Return the bottom of the row that completes the income statement."""
    earlier_markers = _previous_income_end_markers(active)
    marker_ends = []
    for marker in INCOME_END_MARKERS:
        if marker in earlier_markers:
            continue
        end = _statement_ending(marker, lines, top, bottom, table_data)
        if end is None:
            return None
        marker_ends.append(end)
    return max(marker_ends, default=top)


def _balance_sheet_caption_date(table_data) -> str | None:
    """Return the current-period date from a balance-sheet table header row."""
    for _, rows in table_data:
        for cells in rows[:8]:
            if not cells:
                continue
            first_cell = re.sub(r"\s+", "", cells[0] or "")
            if "项目" not in first_cell and "报表项目" not in first_cell:
                continue
            for cell in cells:
                dates = match_reporting_dates(cell or "")
                if dates:
                    return dates[0]
    return None


def _recover_blank_table_rows(statement: str, strict_data, relaxed_data, *, trace=None):
    """Recover empty or merged strict cells from overlapping relaxed rows."""
    names = _compact_statement_item_names(statement)
    recovered = []
    for strict_table, strict_rows in strict_data:
        relaxed_rows = []
        for relaxed_table, candidate_rows in relaxed_data:
            if not (strict_table.bbox[1] < relaxed_table.bbox[3]
                    and relaxed_table.bbox[1] < strict_table.bbox[3]):
                continue
            relaxed_rows.extend(zip(relaxed_table.rows, candidate_rows))
        merged_rows = []
        for strict_row, strict_cells in zip(strict_table.rows, strict_rows):
            cells = list(strict_cells)
            packed = _split_packed_strict_cell(cells)
            blank_item = _has_blank_item_cells(cells, names)
            if packed or blank_item:
                strict_label = re.sub(r"\s+", "", cells[0])
                if trace is not None and packed:
                    label, fields = packed
                    trace.append(f"strict first cell {cells[0]!r} splits into label={label!r}, "
                                 f"fields={fields!r}, bbox={_format_bbox(strict_row.bbox)}")
                for relaxed_row, relaxed_cells in relaxed_rows:
                    if not (strict_row.bbox[1] < relaxed_row.bbox[3]
                            and relaxed_row.bbox[1] < strict_row.bbox[3]):
                        continue
                    if not relaxed_cells or not relaxed_cells[0] or not any(relaxed_cells[1:]):
                        if trace is not None:
                            trace.append(f"skipped overlapping relaxed row {relaxed_cells!r}: missing label or values")
                        continue
                    relaxed_label = re.sub(r"\s+", "", relaxed_cells[0])
                    if blank_item and relaxed_label == strict_label:
                        candidate = list(relaxed_cells)
                        reason = "filled blank strict row from same-label relaxed row"
                    elif packed:
                        label, fields = packed
                        relaxed_fields = [" ".join(cell.split()) for cell in relaxed_cells[1:] if cell and cell.strip()]
                        if label in TABLE_CAPTION_LABELS:
                            # Use the relaxed grid to locate caption boundaries, not spaces inside a period name.
                            relaxed_fields = " ".join(relaxed_fields).split()
                        if relaxed_label != re.sub(r"\s+", "", label) or fields != relaxed_fields:
                            if trace is not None:
                                trace.append(f"rejected overlapping relaxed row {relaxed_cells!r}: "
                                             f"label or ordered fields do not match {label!r}, {fields!r}")
                            continue
                        candidate = list(relaxed_cells)
                        if len(candidate) > len(cells):
                            candidate = [cell for cell in candidate if cell is not None]
                        if len(candidate) != len(cells):
                            if trace is not None:
                                trace.append(f"rejected overlapping relaxed row {relaxed_cells!r}: "
                                             f"{len(candidate)} cells cannot align to the {len(cells)}-cell strict row")
                            continue
                        reason = "split packed strict cell using agreeing relaxed row"
                    else:
                        if trace is not None:
                            trace.append(f"rejected overlapping relaxed row {relaxed_cells!r}: "
                                         f"label differs from strict label {cells[0]!r}")
                        continue
                    cells = candidate
                    if trace is not None:
                        trace.append(f"{reason}: strict bbox={_format_bbox(strict_row.bbox)}, "
                                     f"relaxed bbox={_format_bbox(relaxed_row.bbox)}")
                    break
                else:
                    if trace is not None:
                        trace.append(f"kept strict row {cells!r}: no overlapping relaxed row passed validation")
            merged_rows.append(cells)
        recovered.append((strict_table, merged_rows))
    return recovered


def _split_packed_strict_cell(cells) -> tuple[str, list[str]] | None:
    if len(cells) < 2 or not cells[0] or any(cell and cell.strip() for cell in cells[1:]):
        return None
    words = cells[0].split()
    if len(words) > 1 and words[0] in TABLE_CAPTION_LABELS:
        return words[0], words[1:]
    label, values = _split_trailing_statement_values(cells[0])
    if label and values:
        return label, values
    return None


def _find_table_data(page, clip, strategy):
    tables = page.find_tables(clip=clip, strategy=strategy)
    return [(table, table.extract()) for table in tables.tables]


def _expand_balance_sheet_text_label_bounds(table_data, lines, top, bottom, *, trace=None):
    """Expand the first cell only where a PDF label crosses the inferred grid edge."""
    labels = [
        (bbox, text, re.sub(r"\s+", "", text))
        for bbox, line in lines
        if top <= bbox[1] < bottom and re.fullmatch(r"[\u3400-\u9fff\s：:]+", text := line.strip())
    ]
    expanded = []
    for table, extracted in table_data:
        rows = table.rows
        corrected_rows = list(rows)
        corrected_cells = list(extracted)
        left_edge = table.bbox[0]
        for index, (row, cells) in enumerate(zip(rows, extracted)):
            x0, y0, x1, y1 = row.bbox
            if x0 != table.bbox[0] or not top <= y0 < bottom or not cells or not (cells[0] or "").strip():
                continue
            fragment = re.sub(r"\s+", "", cells[0])
            matching = [
                (left, text) for (left, upper, right, lower), text, compact in labels
                if left < x0 < right and y0 <= (upper + lower) / 2 < y1
                and compact.endswith(fragment) and len(compact) > len(fragment)
            ]
            if len(matching) != 1:
                continue
            left, label = matching[0]
            corrected_rows[index] = SimpleNamespace(bbox=(left, y0, x1, y1), cells=getattr(row, "cells", ()))
            corrected_cells[index] = [label, *cells[1:]]
            left_edge = min(left_edge, left)
            if trace is not None:
                trace.append(f"text: expanded first-column bound x={x0:.2f} -> {left:.2f} "
                             f"at bbox={_format_bbox(row.bbox)}: {cells[0]!r} -> {label!r}; amounts unchanged")
        if left_edge < table.bbox[0]:
            table = SimpleNamespace(bbox=(left_edge, *table.bbox[1:]), rows=corrected_rows)
        expanded.append((table, corrected_cells))
    return expanded


def _has_blank_item_cells(cells, item_names):
    if len(cells) < 2 or not cells[0] or any(cells[1:]):
        return False
    label = re.sub(r"\s+", "", cells[0])
    return bool(label) and any(
        name.startswith(label) or label.startswith(name) for name in item_names
    )


def _has_prose_in_trailing_columns(rows: list[list[str | None]]) -> bool:
    """Identify commentary tables by a majority of long, digit-free cells."""
    populated_columns: dict[int, list[str]] = {}
    for row in rows:
        if not row or re.sub(r"\s+", "", row[0] or "") in {"项目", "科目", "报表项目"}:
            continue
        for index, cell in enumerate(row[1:], start=1):
            text = re.sub(r"\s+", "", cell or "")
            if text:
                populated_columns.setdefault(index, []).append(text)
    for index in sorted(populated_columns, reverse=True)[:2]:
        cells = populated_columns[index]
        prose_count = sum(len(text) >= 12 and not any(char.isdigit() for char in text)
                          and any(char.isalpha() for char in text) for text in cells)
        if prose_count * 2 > len(cells):
            return True
    return False


def _recover_leading_grid_rows(strict_data, relaxed_data, item_names, *, trace=None):
    """Prepend continuation rows when a relaxed grid extends the same strict grid."""
    recovered = []
    for table, rows in strict_data:
        for relaxed_table, relaxed_rows in relaxed_data:
            if (not rows or relaxed_table.bbox[1] >= table.bbox[1]
                    or any(abs(relaxed_table.bbox[i] - table.bbox[i]) > 3 for i in (0, 2))):
                continue
            first_box = table.rows[0].bbox
            first_label = re.sub(r"\s+", "", rows[0][0] or "")
            anchor = next((index for index, (row, cells) in enumerate(zip(relaxed_table.rows, relaxed_rows))
                           if cells and re.sub(r"\s+", "", cells[0] or "") == first_label
                           and row.bbox[1] < first_box[3] and first_box[1] < row.bbox[3]), None)
            if not anchor:
                continue
            leading_rows = relaxed_rows[:anchor]
            if (not all(len(cells) == len(rows[0]) for cells in leading_rows)
                    or not any(re.sub(r"\s+", "", cells[0] or "") in item_names
                               and any(re.search(r"\d", cell or "") for cell in cells[1:])
                               for cells in leading_rows)
                    or any(other is not table and relaxed_table.bbox[1] < other.bbox[3]
                           and other.bbox[1] < first_box[1] for other, _ in strict_data)):
                continue
            if trace is not None:
                trace.append(f"prepended {anchor} relaxed rows: matching width, recognized item with values, "
                             f"and first strict row overlaps matching label {first_label!r}")
            table = SimpleNamespace(rows=[*relaxed_table.rows[:anchor], *table.rows],
                                    bbox=(*relaxed_table.bbox[:2], *table.bbox[2:]))
            rows = [*leading_rows, *rows]
            break
        recovered.append((table, rows))
    return recovered


def _recover_truncated_grid_columns(strict_data, relaxed_data, expected_width, *, trace=None):
    """Replace narrow continuation fragments with a matching full-width grid."""
    for relaxed, rows in relaxed_data:
        if not rows or not all(len(cells) == expected_width for cells in rows):
            continue
        x0, y0, x1, y1 = relaxed.bbox
        overlaps = [(table, cells) for table, cells in strict_data
                    if x0 < table.bbox[2] and table.bbox[0] < x1
                    and y0 < table.bbox[3] and table.bbox[1] < y1]
        if not overlaps or not all(
            cells and max(map(len, cells)) < expected_width
            and x0 + 3 < table.bbox[0] and table.bbox[2] <= x1 + 3
            and y0 - 3 <= table.bbox[1] and table.bbox[3] <= y1 + 3
            for table, cells in overlaps
        ):
            continue
        # Confirm both grids contain the same amounts at the same heights.
        matching_rows = sum(
            any(row.bbox[1] < other.bbox[3] and other.bbox[1] < row.bbox[3]
                and any(cell and re.fullmatch(r"[+-]?\d[\d,]*(?:\.\d+)?", cell) and cell in full[1:]
                        for cell in fragment)
                for other, full in zip(relaxed.rows, rows))
            for table, cells in overlaps for row, fragment in zip(table.rows, cells)
        )
        if matching_rows >= 2:
            if trace is not None:
                trace.append(f"replaced {len(overlaps)} narrow grid(s) with {expected_width}-column "
                             f"relaxed grid bbox={_format_bbox(relaxed.bbox)}: {matching_rows} overlapping rows share amounts")
            replaced = {id(table) for table, _ in overlaps}
            strict_data = sorted(
                [(table, cells) for table, cells in strict_data if id(table) not in replaced] + [(relaxed, rows)],
                key=lambda entry: entry[0].bbox[1],
            )
    return strict_data


def _trace_rejected_rows(rows, reason: str, *, trace=None, counts=None):
    if trace is None and counts is None:
        return
    for row, cells in rows:
        if not any(cell and cell.strip() for cell in cells):
            continue
        if counts is not None:
            counts["rejected"] += 1
        if trace is not None:
            trace.append(f"rejected grid row ({reason}), bbox={_format_bbox(row.bbox)}: {cells!r}")


def _find_statement_tables(page, table_clip, statement: str, top: float, bottom: float,
                           *, rejected_boxes: list[tuple[float, float, float, float]] | None = None,
                           recover_leading_rows: bool = False, continuation_width: int | None = None,
                           trace: list[str] | None = None, counts: Counter | None = None, lines=(),
                           trace_cell_split: bool = False):
    """Try ruled tables first, then aligned text for sparse or unruled grids."""
    detected = []
    rejected = set()

    def record(message, failed=False):
        if trace is not None:
            trace.append(f"\033[91m{message}\033[0m" if failed else message)

    def detect(strategy):
        if trace is not None:
            clip_description = _format_bbox(table_clip) if table_clip is not None else "full page"
            record(f"running PyMuPDF {strategy} detector in clip={clip_description}")
        candidates = _find_table_data(page, table_clip, strategy)
        if strategy == "text" and statement == "balance_sheet" and lines:
            candidates = _expand_balance_sheet_text_label_bounds(candidates, lines, top, bottom, trace=trace)
        if counts is not None:
            counts["detected"] += sum(any(cell and cell.strip() for cell in cells)
                                      for _, rows in candidates for cells in rows)
        if trace is not None:
            # PyMuPDF creates fresh row wrappers on each table.rows access.
            # Keep stable, strategy-specific identities for the verbose trace.
            candidates = [(SimpleNamespace(bbox=table.bbox, rows=[
                SimpleNamespace(bbox=row.bbox, cell_boxes=getattr(row, "cells", ()) if trace_cell_split else ())
                for row in table.rows
            ]), rows) for table, rows in candidates]
            for table_index, (table, rows) in enumerate(candidates, 1):
                record(f"{strategy}: detected table bbox={_format_bbox(table.bbox)}, {len(rows)} rows")
                for index, (row, cells) in enumerate(zip(table.rows, rows), 1):
                    if any(cell and cell.strip() for cell in cells):
                        record(f"  detected row {index}, bbox={_format_bbox(row.bbox)}: {cells!r}")
                        if row.cell_boxes:
                            boxes = [None if box is None else _format_bbox(box) for box in row.cell_boxes]
                            record(f"    cell bounds by column (None = no cell): {boxes}")
                        detected.append((f"{strategy} table {table_index} row {index}", row, cells))
        data = without_prose(candidates, strategy)
        record(f"{strategy}: {len(data)} accepted tables, {sum(len(rows) for _, rows in data)} rows", not data)
        return data

    def without_prose(table_data, strategy):
        accepted = []
        for table, rows in table_data:
            if _has_prose_in_trailing_columns(rows):
                record(f"rejected table at {_format_bbox(table.bbox)}: prose in trailing columns", True)
                reject_rows(zip(table.rows, rows), f"{strategy} table has prose in trailing columns")
                if rejected_boxes is not None:
                    rejected_boxes.append(table.bbox)
            else:
                accepted.append((table, rows))
        return accepted

    def reject_rows(rows, reason):
        if trace is not None:
            rows = list(rows)
            rejected.update(id(row) for row, _ in rows)
        _trace_rejected_rows(rows, reason, trace=trace, counts=counts)

    def finish(selected, reason):
        if trace is not None:
            forwarded = {id(row): cells for table, rows in selected for row, cells in zip(table.rows, rows)}
            for candidate, row, original in detected:
                bbox = _format_bbox(row.bbox)
                if id(row) in forwarded:
                    cells = forwarded[id(row)]
                    detail = "cells unchanged" if cells == original else f"cells changed from {original!r} to {cells!r}"
                    record(f"forwarded {candidate}, bbox={bbox}: {detail}; pending region collection")
                elif id(row) not in rejected:
                    record(f"rejected {candidate}, bbox={bbox} ({reason}): {original!r}")
                    if counts is not None:
                        counts["rejected"] += 1
        return selected

    # PyMuPDF can print table warnings. Keep extraction stdout for CLI output.
    with redirect_stdout(sys.stderr):
        table_data = detect("lines_strict")
        item_names = _compact_statement_item_names(statement)
        has_narrow_grid = continuation_width is not None and any(
            rows and max(map(len, rows)) < continuation_width for _, rows in table_data
        )
        relaxed_reasons = []
        if recover_leading_rows:
            relaxed_reasons.append("balance-sheet continuation may have missing leading rows")
        if has_narrow_grid:
            relaxed_reasons.append(f"strict grid narrower than expected {continuation_width} columns")
        if not table_data:
            relaxed_reasons.append("no strict grid survived")
        if any(_has_blank_item_cells(cells, item_names) for _, rows in table_data for cells in rows):
            relaxed_reasons.append("recognized strict-grid label has no populated trailing cells")
        if any(_split_packed_strict_cell(cells) for _, rows in table_data for cells in rows):
            relaxed_reasons.append("strict grid packed a label and other fields into the first cell")
        if relaxed_reasons:
            record(f"trying relaxed grid: {'; '.join(relaxed_reasons)}")
            relaxed_data = detect("lines")
            if table_data:
                if has_narrow_grid and continuation_width is not None:
                    table_data = _recover_truncated_grid_columns(table_data, relaxed_data, continuation_width, trace=trace)
                table_data = _recover_blank_table_rows(statement, table_data, relaxed_data, trace=trace)
                if recover_leading_rows:
                    table_data = _recover_leading_grid_rows(table_data, relaxed_data, item_names, trace=trace)
            else:
                table_data = relaxed_data
                record("using relaxed grid candidates because no strict grid survived")
        else:
            record("skipped relaxed grid: strict grid did not trigger recovery")

        ruled_count = sum(len(rows) for _, rows in table_data)
        if ruled_count > 4:
            record(f"selected ruled grid: {ruled_count} rows exceeds four-row threshold")
            record("skipped text-column detector: ruled grid passed selection")
            return finish(table_data, "not used by ruled-grid selection or strict/relaxed recovery")

        record(f"ruled grid has {ruled_count} rows (at most four); trying text-column reconstruction")
        text_data = detect("text")
        if statement == "balance_sheet":
            recovered = _recover_balance_sheet_text_tables(
                text_data, table_data, item_names, top, bottom,
                continuation_width=continuation_width, trace=trace, reject_rows=reject_rows
            )
        else:
            recovered = _recover_flow_text_tables(statement, text_data, trace=trace, reject_rows=reject_rows)
        record(f"text-column reconstruction: {sum(len(rows) for _, rows in recovered)} rows", not recovered)
        return finish(recovered or table_data,
                      "not used by selected text-column reconstruction" if recovered
                      else "not used by ruled-grid selection or strict/relaxed recovery")


def _recover_flow_text_tables(statement: str, text_data, *, trace=None, reject_rows=_trace_rejected_rows):
    """Recover income and cash-flow tables whose labels span text columns."""
    names = {normalize_statement_label(name) for name in _statement_item_names(statement)}
    recovered = []
    for table, extracted in text_data:
        label_column = next(
            (index for cells in extracted[:8] for index, cell in enumerate(cells)
             if re.sub(r"\s+", "", cell or "") in ("项目", "科目")),
            None,
        )
        if label_column is None:
            # Continuation pages may omit the caption. Infer the label span
            # from recognized item names; prefer fewer columns on a tie.
            column_scores = Counter()
            for cells in extracted:
                label = ""
                for index, cell in enumerate(cells[:-1]):
                    label += cell or ""
                    if normalize_statement_label(label) in names:
                        column_scores[index] += 1
            label_column = max(column_scores, key=lambda index: (column_scores[index], -index), default=0)
            if trace is not None:
                trace.append(f"text flow table at {_format_bbox(table.bbox)}: no 项目/科目 caption; "
                             f"inferred label span through column {label_column + 1}")
        rows = [
            ["".join(cell or "" for cell in cells[:label_column + 1]), *cells[label_column + 1:]]
            for cells in extracted
        ]
        recognized_count = sum(normalize_statement_label(cells[0]) in names for cells in rows)
        if recognized_count >= 5:
            if trace is not None:
                trace.append(f"text flow table accepted: joined columns 1–{label_column + 1} as the label; "
                             f"{recognized_count} recognized item rows meet the five-row threshold")
            recovered.append((table, rows))
        else:
            reject_rows(zip(table.rows, extracted),
                        f"text flow table has {recognized_count} recognized item rows; at least 5 required")
    return recovered


def _recover_balance_sheet_text_tables(text_data, ruled_data, item_names, top: float, bottom: float, *, trace=None,
                                       reject_rows=_trace_rejected_rows, continuation_width: int | None = None):
    """Recover item rows when vertical rules alone make the grid too sparse."""
    candidates = []
    minimum_items = 1 if continuation_width is not None else 10
    for table, extracted in text_data:
        item_rows = []
        recognized_count = 0
        valid_rows = _recognized_item_row_indices(extracted, item_names)
        for index, (row, cells) in enumerate(zip(table.rows, extracted)):
            if index not in valid_rows and not top <= row.bbox[1] < bottom:
                reject_rows(((row, cells),),
                                     f"outside statement region [{top:.2f}, {bottom:.2f}); "
                                     f"row top={row.bbox[1]:.2f}; no valid item label after neighboring joins")
                continue
            if not any(cell and cell.strip() for cell in cells):
                continue
            item_rows.append((row, cells))
            label = re.sub(r"\s+", "", cells[0] or "")
            is_header = any("附注" in (cell or "") or re.search(r"20\d{2}年", cell or "")
                            for cell in cells[1:])
            if label in item_names and not is_header:
                recognized_count += 1
        if recognized_count >= minimum_items:
            candidates.append((table, item_rows, recognized_count))
        else:
            reject_rows(item_rows,
                                 f"text balance-sheet table has {recognized_count} recognized item rows; "
                                 f"at least {minimum_items} required "
                                 f"({'continuation' if continuation_width is not None else 'standalone'} table)")
    if not candidates:
        return []

    table, item_rows, recognized_count = max(candidates, key=lambda entry: entry[2])
    for other_table, other_rows, other_count in candidates:
        if other_table is not table:
            reject_rows(other_rows,
                        f"another text balance-sheet table was preferred ({recognized_count} vs {other_count} recognized rows)")
    if trace is not None:
        trace.append(f"text: selected balance-sheet table at {_format_bbox(table.bbox)}: "
                     f"{recognized_count} recognized item rows, {len(item_rows)} non-empty rows")
    # Prefer the grid header: text detection can split the caption columns.
    header = next(((grid.rows[0], rows[0]) for grid, rows in ruled_data if rows and grid.rows), None)
    recovered = ([header] if header and header not in item_rows else []) + item_rows
    return [(
        SimpleNamespace(rows=[row for row, _ in recovered], bbox=table.bbox),
        [cells for _, cells in recovered],
    )]


def _purple_cell_trace(message: str) -> str:
    plain = re.sub(r"\033\[[0-9;]*m", "", message)
    return f"\033[35m{plain}\033[0m"


def _collect_statement_region(page, page_number: int, lines, active: Statement | None,
                              result: ReportExtraction, top: float, bottom: float, *, verbose: bool = False,
                              trace_cell_split: bool = False,
                              continuation_heading_below: bool = False,
                              statement_boundary_below: bool = False) -> Statement | None:
    if active is None or bottom <= top:
        return active
    show_decisions = verbose or trace_cell_split
    trace = [] if show_decisions else None

    def print_decision(message: str, *, flush: bool = False) -> None:
        print(_purple_cell_trace(message) if trace_cell_split else message, flush=flush)

    counts = Counter() if show_decisions else None
    if show_decisions:
        heading = "Cell split trace" if trace_cell_split else "Table reconstruction"
        print_decision(f"{heading}: {active.title}, page {page_number}, y={top:.2f}–{bottom:.2f}")
    initial_row_count = len(active.rows)
    initial_source_count = len(active.source_rows)
    statement = STATEMENTS[active.title]

    def print_collection_summary():
        if counts is None:
            return
        collected = sum(any(cell.strip() for cell in row) for row in active.rows[initial_row_count:])
        total = sum(any(cell.strip() for cell in row) for row in active.rows)
        print_decision(f"  Statement row collection: hash={result.pdf_hash}, file={result.pdf_file!r}, "
              f"statement={statement}, title={active.title!r}, page={page_number}, y={top:.2f}–{bottom:.2f}; "
              f"non-empty rows: detected={counts['detected']} (grid candidates across strategies), "
              f"collected={collected}, rejected={counts['rejected']} (filters and source selection), "
              f"statement total collected={total}", flush=True)
    clip = pymupdf.Rect(0, top, page.rect.width, bottom)
    # A statement can continue at the very top of a page.  If the clip starts
    # exactly on the first row's upper border, PyMuPDF may keep that row label
    # but lose its numeric cells during table extraction.  Keep the text clip
    # unchanged, but give table detection a small amount of context above it.
    # Table extraction needs to see the complete grid.  A continuation table
    # may extend below this statement region; clipping it at ``bottom`` can
    # make PyMuPDF return blank cells for rows near the top of that grid.
    table_clip = pymupdf.Rect(0, max(0, top - 2), page.rect.width, page.rect.height)
    if show_decisions:
        print_decision(f"  table detection clip: {_format_bbox(table_clip)}")
    rejected_boxes = []
    continuation_width = len(active.rows[0]) if active.rows and top == 0 else None
    table_data = _find_statement_tables(page, table_clip, statement, top, bottom,
                                        rejected_boxes=rejected_boxes,
                                        recover_leading_rows=(statement == "balance_sheet"
                                                              and continuation_width is not None),
                                        continuation_width=continuation_width, trace=trace, counts=counts, lines=lines,
                                        trace_cell_split=trace_cell_split)
    detector_trace_count = len(trace) if trace is not None else 0
    if trace is not None:
        for message in trace:
            print_decision(f"  {message}")

    def outside_rejected_table(bbox):
        x = (bbox[0] + bbox[2]) / 2
        y = (bbox[1] + bbox[3]) / 2
        return not any(x0 <= x <= x1 and y0 <= y <= y1 for x0, y0, x1, y1 in rejected_boxes)

    if rejected_boxes:
        # An alternate detection strategy must not recover the rejected
        # table's numeric columns without its accompanying prose.
        lines = [(bbox, line) for bbox, line in lines if outside_rejected_table(bbox)]
    marker = STATEMENT_END_PATTERNS[statement]
    region_table_data = []
    for table, extracted in table_data:
        pairs = []
        valid_rows = _recognized_item_row_indices(extracted, _statement_item_names(statement))
        for index, (row, cells) in enumerate(zip(table.rows, extracted)):
            if not outside_rejected_table(row.bbox):
                reason = "inside rejected table"
            elif (statement_boundary_below or continuation_heading_below) and row.bbox[1] >= bottom:
                reason = f"row starts at or below the statement boundary y={bottom:.2f}"
            elif (continuation_heading_below and top == 0 and cells
                  and re.fullmatch(r".+(?:股份有限公司|集团有限公司)", (cells[0] or "").strip())
                  and not any((cell or "").strip() for cell in cells[1:])):
                reason = "company page header above the continuation heading"
            elif index not in valid_rows and not top <= row.bbox[1] < bottom:
                reason = (f"outside statement region [{top:.2f}, {bottom:.2f}); "
                          f"row top={row.bbox[1]:.2f}; "
                          f"{top:.2f} <= {row.bbox[1]:.2f} is {top <= row.bbox[1]}; "
                          f"{row.bbox[1]:.2f} < {bottom:.2f} is {row.bbox[1] < bottom}; "
                          "no valid item label after neighboring joins")
            else:
                pairs.append((row, cells))
                continue
            if show_decisions and any(cell and cell.strip() for cell in cells):
                counts["rejected"] += 1
                print_decision(f"  rejected grid row ({reason}), bbox={_format_bbox(row.bbox)}: {cells!r}")
        if pairs:
            region_table_data.append((
                SimpleNamespace(rows=[row for row, _ in pairs], bbox=table.bbox),
                [cells for _, cells in pairs],
            ))
    if statement == "income_statement":
        ending = _income_statement_ending(active, lines, top, bottom, region_table_data)
        if ending == top:
            return None  # Both terminal rows were already found in the previous region.
    else:
        ending = _statement_ending(lambda line: marker.search(re.sub(r"\s+", "", line)) is not None,
                                   lines, top, bottom, region_table_data)
    visual_lines = _merge_visual_lines([
        (bbox, line) for bbox, line in lines if top <= bbox[1] < bottom
    ])
    post_eps_income = statement == "income_statement" and _has_comprehensive_income_after_eps(visual_lines)
    if statement == "income_statement" and ending is not None:
        visual_lines = _merge_visual_lines([
            (bbox, line) for bbox, line in lines if top <= bbox[1] < ending
        ])
    comparative_rows = _recover_two_column_statement(statement, visual_lines)
    try_combined_flow = not comparative_rows and bool(visual_lines) and (not region_table_data or post_eps_income)
    combined_flow_rows = _recover_combined_flow_rows(statement, visual_lines) if try_combined_flow else []
    if show_decisions:
        print_decision(f"  comparative visual recovery: {len(comparative_rows)} rows "
              "(requires a split comparative caption and a closing row)")
        print_decision(f"  combined-flow visual recovery: tried={try_combined_flow}, rows={len(combined_flow_rows)}; "
              f"visual lines={len(visual_lines)}, grid available={bool(region_table_data)}, "
              f"comprehensive income after EPS={post_eps_income}, comparative selected={bool(comparative_rows)}")
    bank_rows = []
    bank_source = "group/bank"
    paired_title = (active.title in GROUP_AND_BANK_PAIRED_TITLES
                    or active.title in EXPLICIT_BANK_STATEMENT_TITLES
                    or active.title in {"合并及公司利润表", "合并及母公司利润表",
                                        "合并及公司现金流量表", "合并及母公司现金流量表"})
    if paired_title or active.title in GENERIC_GROUP_AND_BANK_TITLES:
        if show_decisions:
            print_decision(f"  trying group/bank visual recovery: title {active.title!r} supports paired scopes; "
                  f"body rows may establish the layout without a scope caption: {paired_title}")
        previous_header = active.rows[0] if active.rows else []
        previous_note = None
        if len(previous_header) > 1:
            previous_note = previous_header[1] == "附注" or len(previous_header) == 6
        bank_lines = _merge_visual_lines([
            (bbox, line) for bbox, line in lines if top <= bbox[1] < (ending if ending is not None else bottom)
        ], trace=trace)
        introduces_note = (statement == "cash_flow_statement" and len(previous_header) == 5
                           and not previous_note
                           and any(GROUP_AND_BANK_SCOPE.fullmatch(line) for line in bank_lines[:10])
                           and any("附注" in line.split() for line in bank_lines[:10]))
        bank_rows = _recover_group_and_bank_rows(
            bank_lines,
            include_scope_header=not active.rows,
            include_note_column=True if introduces_note else previous_note,
            expected_amount_columns=len(previous_header) - 1 - bool(previous_note) if previous_header else None,
            allow_headerless=paired_title,
            statement=statement,
            trace=trace,
        )
        if (bank_rows and region_table_data
                and not any(GROUP_AND_BANK_SCOPE.fullmatch(line) for line in bank_lines[:10])
                and not any(STATEMENT_VALUE.fullmatch(cell) for row in bank_rows for cell in row[1:])):
            bank_rows = []
            if trace is not None:
                trace.append("group/bank: kept grid because headerless visual recovery found only labels")
        if bank_rows and active.source_rows:
            first = bank_rows[0]
            label = re.sub(r"\s*[（(]续[）)]$", "", first[0])
            previous_cells = active.source_rows[-1]["cells"]
            comparable = [label, *first[2:]] if introduces_note and not first[1] else [label, *first[1:]]
            if comparable == previous_cells:
                bank_rows.pop(0)
                if trace is not None:
                    trace.append(f"group/bank: rejected repeated continuation row matching previous source row: {first!r}")
        if bank_rows and introduces_note:
            # Earlier pages have the same four amounts but no notes column.
            active.rows = [[row[0], "附注" if index == 0 else "", *row[1:]]
                           if len(row) == 5 else row for index, row in enumerate(active.rows)]
            for source_row in active.source_rows:
                cells = source_row["cells"]
                if len(cells) == 5:
                    source_row["cells"] = [cells[0], "", *cells[1:]]
    elif show_decisions:
        print_decision(f"  group/bank visual recovery skipped: title {active.title!r} is not a paired-scope title")
    if active.title == "合并资产负债表" and not bank_rows:
        bank_source = "split balance-sheet"
        bank_rows = _recover_split_balance_rows(visual_lines, include_header=not active.rows)
        if show_decisions:
            print_decision(f"  split balance-sheet visual recovery: {len(bank_rows)} rows "
                  "(requires split year/date caption and at least five amount rows)")
    recovered_rows = bank_rows or comparative_rows or combined_flow_rows
    visual_source = bank_source if bank_rows else "comparative" if comparative_rows else "combined flow"
    if trace_cell_split:
        for source, candidates in (("comparative visual", comparative_rows),
                                   ("combined-flow visual", combined_flow_rows),
                                   (f"{bank_source} visual", bank_rows)):
            for index, cells in enumerate(candidates, 1):
                print_decision(f"  {source} candidate row {index}: {cells!r}")
    if show_decisions:
        boundary = f"y={ending:.2f}" if ending is not None else "not found; keep statement open"
        end_rule = "diluted EPS and total comprehensive income" if statement == "income_statement" else marker.pattern
        print_decision(f"  statement end ({end_rule}): {boundary}")
        for message in trace[detector_trace_count:]:
            print_decision(f"  {message}")
        if recovered_rows:
            grid_policy = ("matching grid rows can still supply missing amounts"
                           if visual_source == "group/bank" else "no per-row grid comparison")
            print_decision(f"  selected visual text reconstruction: {len(recovered_rows)} rows from {visual_source}; "
                  "uses the first nonempty source in priority order (paired/split, comparative, combined flow, grid), "
                  f"{grid_policy}")
        elif not region_table_data:
            print_decision("  \033[91mNo table rows reconstructed by grid or visual fallback\033[0m")
    if (not region_table_data and not recovered_rows
            and any(top < box[3] and box[1] < bottom for box in rejected_boxes)):
        print_collection_summary()
        if not active.rows:
            # Allow a later heading of the same type to start the real table.
            setattr(result, statement, None)
            return None
        return active
    if ending is not None:
        clip.y1 = ending
    text = page.get_text(clip=clip, sort=True).strip()
    if not text:
        if show_decisions:
            print_decision("  statement text clip is empty; no rows collected")
            before = len(trace)
            for table, rows in region_table_data:
                _trace_rejected_rows(zip(table.rows, rows), "empty statement text clip", trace=trace, counts=counts)
            for message in trace[before:]:
                print_decision(f"  {message}")
        print_collection_summary()
        return active
    if page_number not in active.pages:
        active.pages.append(page_number)
    active.text += text + "\n"
    plain_text_lines = text.splitlines()
    if statement == "balance_sheet" and not result.balance_sheet_reporting_date:
        dates = match_reporting_dates(text)
        if dates:
            result.balance_sheet_reporting_date = dates[0]
    if statement == "balance_sheet" and not result.balance_sheet_table_reporting_date:
        if comparative_rows:
            dates = match_reporting_dates(comparative_rows[0][1])
            result.balance_sheet_table_reporting_date = dates[0] if dates else ""
        else:
            result.balance_sheet_table_reporting_date = _balance_sheet_caption_date(region_table_data) or ""
    grid_amount_sources = {}
    used_grid_rows = set()
    if visual_source == "group/bank" and bank_rows and region_table_data:
        grid_amount_sources, used_grid_rows = _fill_group_and_bank_grid_amounts(
            bank_rows, region_table_data, top, ending if ending is not None else bottom
        )
    visual_by_label = {}
    if show_decisions and recovered_rows:
        for cells in recovered_rows:
            if cells[0]:
                visual_by_label.setdefault(re.sub(r"\s+", "", cells[0]), []).append(cells)
    text_cash_flow_rows = {}
    header = active.rows[0] if active.rows else []
    two_amount_note_column = len(header) == 4 and header[1] == "附注"
    two_amount_cash_flow = statement == "cash_flow_statement" and (
        two_amount_note_column
        or (len(header) == 3 and any(
            len(row) == 3 and all(STATEMENT_VALUE.fullmatch(cell) for cell in row[1:])
            for row in active.rows
        ))
        or any(re.fullmatch(r"(?:项目|科目)?(?:附注)?20\d{2}年20\d{2}年", re.sub(r"\s+", "", line))
               for line in visual_lines[:10])
    )
    if two_amount_cash_flow and not recovered_rows and region_table_data and not two_amount_note_column:
        text_cash_flow_rows = _two_amount_cash_flow_text_rows(text)
    for table, extracted in region_table_data:
        retained = []
        for row, cells in zip(table.rows, extracted):
            if recovered_rows:
                if id(cells) in used_grid_rows:
                    if show_decisions:
                        print_decision(f"  accepted grid row amounts (unique matching group/bank visual row had blank amounts), "
                              f"bbox={_format_bbox(row.bbox)}: {cells!r}")
                    continue
                if show_decisions and any(cell and cell.strip() for cell in cells):
                    counts["rejected"] += 1
                    print_decision(f"  rejected grid row ({visual_source} visual reconstruction selected instead), "
                          f"bbox={_format_bbox(row.bbox)}: {cells!r}")
                    matches = visual_by_label.get(re.sub(r"\s+", "", cells[0] or ""), [])
                    if len(matches) == 1:
                        visual_cells = matches[0]
                        present = Counter(cell.strip() for cell in cells[1:] if cell and cell.strip())
                        visual = Counter(cell.strip() for cell in visual_cells[1:] if cell.strip())
                        missing = list((present - visual).elements())
                        print_decision(f"    same-label visual row before cleanup: {visual_cells!r}; "
                              f"grid values absent from visual row: {missing!r}")
                    else:
                        print_decision(f"    same-label visual row comparison unavailable ({len(matches)} matches)")
                continue
            if ending is not None and row.bbox[1] >= ending:
                if show_decisions and any(cell and cell.strip() for cell in cells):
                    counts["rejected"] += 1
                    print_decision(f"  rejected grid row (at or after statement end), bbox={_format_bbox(row.bbox)}: {cells!r}")
                continue
            if (two_amount_cash_flow and header and "附注" in header
                    and [cell.strip() for cell in cells if cell and cell.strip()]
                    == [cell for cell in header if cell]):
                # A repeated caption can land in extra grid columns on a continuation page.
                if show_decisions:
                    print_decision(f"  ignored repeated cash-flow caption, bbox={_format_bbox(row.bbox)}: {cells!r}")
                continue
            if show_decisions and any(cell and cell.strip() for cell in cells):
                print_decision(f"  accepted grid row (passed region and ending filters; using grid path), "
                      f"bbox={_format_bbox(row.bbox)}: {cells!r}")
            if two_amount_cash_flow and (source_cells := _prefer_two_amount_cash_flow_text(
                cells, row.bbox, lines, note_column=two_amount_note_column,
            )):
                if show_decisions and source_cells != cells:
                    print_decision(f"  preferred complete same-row PDF text, bbox={_format_bbox(row.bbox)}: "
                          f"{cells!r} -> {source_cells!r}")
                cells = source_cells
            elif repaired := _recover_clipped_amount_parenthesis(cells, row.bbox, lines):
                if show_decisions:
                    print_decision(f"  restored incomplete amount from same-row PDF text, "
                          f"bbox={_format_bbox(row.bbox)}: {cells!r} -> {repaired!r}")
                cells = repaired
            if text_cash_flow_rows:
                repaired = _repair_two_amount_cash_flow_grid_row(cells, text_cash_flow_rows)
                if repaired is not None:
                    if show_decisions:
                        print_decision(f"  repaired split grid cells from statement text, "
                              f"bbox={_format_bbox(row.bbox)}: {cells!r} -> {repaired!r}")
                    cells = repaired
            retained.append(cells)
            active.source_rows.append({
                "page_number": page_number,
                "bbox": normalized_bbox(page, row.bbox),
                "cells": [cell or "" for cell in cells],
            })
        if recovered_rows:
            continue
        active.rows.extend(clean_rows(
            retained,
            statement=statement,
            reporting_date=result.reporting_date or result.title_reporting_date,
            table_width=len(active.rows[0]) if active.rows else None,
        ))
    bank_report = any("银行" in line for _, line in lines)
    bank_statement_title = active.title in {
        "合并利润表", "利润表", "合并现金流量表",
        "合并及银行资产负债表", "合并及银行利润表", "合并及银行现金流量表",
    }
    if recovered_rows:
        for cells in recovered_rows:
            if repaired := _recover_incomplete_amounts(cells, plain_text_lines):
                if trace_cell_split:
                    print_decision(f"  restored incomplete {visual_source} amount from PDF text: {cells!r} -> {repaired!r}")
                cells[:] = repaired
        source_rows = bank_rows if bank_rows else recovered_rows[
            3 if comparative_rows and statement != "balance_sheet" else 2:
        ]
        active.rows.extend(recovered_rows)
        active.source_rows.extend(
            {"page_number": page_number,
             "bbox": normalized_bbox(page, grid_amount_sources[id(cells)]) if id(cells) in grid_amount_sources else None,
             "cells": cells}
            for cells in source_rows if cells[0]
        )
    if bank_report and bank_statement_title and not region_table_data and not recovered_rows:
        plain_bank_rows = _bank_statement_text_rows(
            lines, top, ending if ending is not None else bottom, balance_sheet=statement == "balance_sheet",
            table_width=len(active.rows[0]) if active.rows else None,
        )
        if show_decisions:
            print_decision(f"  plain bank-text fallback: {len(plain_bank_rows)} rows; bank report and supported title, "
                  "no usable grid or structured visual rows")
        if trace_cell_split:
            for index, cells in enumerate(plain_bank_rows, 1):
                print_decision(f"  plain bank-text candidate row {index}: {cells!r}")
        active.rows.extend(_recover_incomplete_amounts(cells, plain_text_lines) or cells
                           for cells in plain_bank_rows)
    # Recovered grids still need exact label-only-prefix joins. Restrict
    # broader merging so attribution headings cannot join a numeric row.
    before_join_trace = len(trace) if trace is not None else 0
    previous_row = active.rows[initial_row_count - 1] if initial_row_count else None
    if len(active.rows) > initial_row_count:
        active.rows = _combine_continuation_rows(
            active.rows, statement,
            label_only_prefix=bool(bank_rows or comparative_rows or (post_eps_income and recovered_rows)),
            trace=trace,
        )
    income_row_limit_reached = statement == "income_statement" and len(active.rows) > INCOME_ROW_LIMIT
    if income_row_limit_reached:
        del active.rows[INCOME_ROW_LIMIT + 1:]
        last_row_matches = [
            index for index in range(initial_source_count, len(active.source_rows))
            if active.source_rows[index]["cells"] == active.rows[-1]
        ]
        if len(last_row_matches) == 1:
            del active.source_rows[last_row_matches[0] + 1:]
            if bbox := active.source_rows[-1]["bbox"]:
                clip.y1 = min(clip.y1, bbox[3] * page.rect.height)
                active.text = active.text[:-(len(text) + 1)] + page.get_text(clip=clip, sort=True).strip() + "\n"
        if show_decisions:
            print_decision(f"  income statement closed: collected more than {INCOME_ROW_LIMIT} rows")
    first_new_row = initial_row_count
    if previous_row is not None and active.rows[initial_row_count - 1] != previous_row:
        first_new_row -= 1  # A wrap can complete the previous region's last row.
    source_lines = _merge_visual_lines([
        (bbox, line) for bbox, line in lines if top <= (bbox[1] + bbox[3]) / 2 < clip.y1
    ])
    for issue in _reconcile_statement_rows(
        statement, source_lines, active.rows[first_new_row:], active.rows[:4],
        first_row_number=first_new_row + 1,
    ):
        warning = f"{statement}, page {page_number}: row reconciliation: {issue}"
        result.warnings.append(warning)
        if show_decisions:
            print_decision(f"  {warning}")
    if show_decisions:
        for message in trace[before_join_trace:]:
            print_decision(f"  {message}")
        for row in active.rows[initial_row_count:]:
            print_decision(f"  collected output row: {row!r}")
    print_collection_summary()
    return None if ending is not None or income_row_limit_reached else active


def _statement_title_priority(title: str) -> int:
    """Rank specific consolidated statement titles above generic captions."""
    if title.startswith(("合并及", "合共及")):
        return 1
    if "合并" in title or title.startswith("合共"):
        return 2
    return 0


COMBINED_ASSET_HEADER = re.compile(r"^资产\s+附注(?:\s+合并){2,3}(?:\s+公司){2,3}$")
COMBINED_LIABILITY_HEADER = re.compile(r"^负债[和及].*权益\s+附注(?:\s+合并){2,3}(?:\s+公司){2,3}$")
COMBINED_AMOUNT = re.compile(r"(?:[-—–－]|\(?[+\-−]?\d[\d,]*(?:\.\d+)?\)?)")
STATEMENT_VALUE = re.compile(rf"(?:{COMBINED_AMOUNT.pattern}|不适用)")
AMOUNT_DIGITS = r"[+\-−]?\d[\d,]*(?:\.\d+)?"
PARENTHESIZED_AMOUNT = rf"\({AMOUNT_DIGITS}\)"
INCOMPLETE_PARENTHESIZED_AMOUNT = re.compile(rf"\((?:{AMOUNT_DIGITS})?|(?:{AMOUNT_DIGITS})?\)")


def _recover_clipped_amount_parenthesis(cells: list[str | None], bbox, lines) -> list[str | None] | None:
    """Check malformed grid cells against the PDF text at the same height."""
    if not any(INCOMPLETE_PARENTHESIZED_AMOUNT.fullmatch((cell or "").strip()) for cell in cells[1:]):
        return None
    same_row = _merge_visual_lines([
        (box, line) for box, line in lines if bbox[1] <= (box[1] + box[3]) / 2 < bbox[3]
    ])
    return _recover_incomplete_amounts(cells, same_row) if len(same_row) == 1 else None


def _recover_incomplete_amounts(cells, source_lines):
    """Replace only malformed fragments; require a unique match for the whole row."""
    if not cells or not cells[0]:
        return None
    compact = [re.sub(r"\s+", "", cell or "") for cell in cells]
    incomplete = {i: cell for i, cell in enumerate(compact) if i and INCOMPLETE_PARENTHESIZED_AMOUNT.fullmatch(cell)}
    if not incomplete:
        return None
    pattern = re.compile("".join(f"({PARENTHESIZED_AMOUNT})" if i in incomplete else re.escape(cell)
                                 for i, cell in enumerate(compact)))
    matches = []
    for line in source_lines:
        match = pattern.fullmatch(re.sub(r"\s+", "", line))
        if match and all(value.startswith(fragment) if fragment.startswith("(") else value.endswith(fragment)
                         for fragment, value in zip(incomplete.values(), match.groups())):
            matches.append(match.groups())
    if len(matches) != 1:
        return None
    repaired = list(cells)
    for index, value in zip(incomplete, matches[0]):
        repaired[index] = value
    return repaired


def _split_trailing_statement_values(line: str) -> tuple[str, list[str]]:
    """Separate whitespace-delimited value cells without splitting a label or note."""
    fields = list(re.finditer(r"\S+", line))
    start = len(fields)
    while start and STATEMENT_VALUE.fullmatch(fields[start - 1].group()):
        start -= 1
    # A spaced note such as 五、 13 ends in a token that looks like an amount.
    if 0 < start < len(fields) and CHINESE_NOTE_SUFFIX.search(line[:fields[start].end()]):
        start += 1
    if start == len(fields):
        return line.strip(), []
    return line[:fields[start].start()].strip(), [field.group() for field in fields[start:]]


def _reconcile_statement_rows(statement: str, source_lines: list[str], rows: list[list[str]],
                              caption: list[list[str]], *, first_row_number: int) -> list[str]:
    """Compare source and collected data rows one-to-one, without guessing missing cells."""
    names = [*_statement_item_names(statement), *_bank_statement_item_names(statement)]
    known_labels = {_heading_item_key(name) for name in names}
    note_caption = next((row for row in caption if len(row) > 1 and row[1].strip() == "附注"), None)
    amount_columns = len(note_caption) - 2 if note_caption else None
    source_rows = []
    for line in source_lines:
        label, amounts = _split_trailing_statement_values(line)
        if (_is_statement_footer(line)
                or (not amounts and STATEMENT_HEADER_MARKER.search(re.sub(r"\s+", "", line)))
                or line.startswith(("刊载于", "后附财务报表附注"))
                or re.fullmatch(r"第\s*\d+\s*页|[-—–－\s]+", line)
                or _match_statement_heading(line)):
            source_rows.append([])  # Do not join labels across captions or footers.
            continue
        note = CHINESE_NOTE_SUFFIX.search(label) or (
            re.search(r"\s+(\d+[（(][\dA-Za-z]+[）)])$", label) if note_caption and amounts else None
        )
        if note:
            label, note_text = label[:note.start()], note[1]
        elif (label and amount_columns is not None and len(amounts) == amount_columns + 1
              and amounts[0].isdigit()):
            note_text, *amounts = amounts
        else:
            note_text = ""
        if label and source_rows and source_rows[-1] and source_rows[-1][0]:
            previous = source_rows[-1]
            # One side must be label-only, and the joined chart label must
            # differ from both parts. Never join two populated data rows.
            if (not any(previous[1:]) or not (note_text or amounts)) and (
                joined := _join_label_across_amounts(previous[0], label, known_labels)
            ):
                source_rows[-1] = [joined, note_text, *amounts] if not any(previous[1:]) else [joined, *previous[1:]]
                continue
        source_rows.append([label, note_text, *amounts])
    source_rows = _combine_continuation_rows(
        source_rows, statement, label_only_prefix=True, item_names=names,
    )

    def compact(value: str) -> str:
        return re.sub(r"\s+", "", value)

    def is_item(label: str) -> bool:
        return (_heading_item_key(label) in known_labels
                or label.rstrip("：:") in BALANCE_SHEET_SECTION_LABELS)

    # A recognized note caption establishes the note column. Otherwise only
    # an actual matching note token is evidence that a note column is present.
    source_by_label = {}
    issues = []
    for cells in source_rows:
        if not cells or not (cells[2:] or is_item(cells[0])):
            continue
        label, note, *amounts = cells
        if not label and any(re.search(r"\d", amount) for amount in amounts):
            issues.append(f"PDF amount line has no confirmed label: {amounts!r}")
            continue
        if not re.search(r"[\u3400-\u9fff]", label):
            continue
        source_by_label.setdefault(compact(label), []).append((compact(note), tuple(map(compact, amounts))))

    collected_by_label = {}
    for row_number, cells in enumerate(rows, first_row_number):
        if not cells or cells[0].strip() in {"项目", "科目", "报表项目"}:
            continue
        label = cells[0].strip()
        trailing = [compact(cell) for cell in cells[1:]]
        for column, cell in enumerate(trailing, 2):
            if INCOMPLETE_PARENTHESIZED_AMOUNT.fullmatch(cell):
                issues.append(f"collected row {row_number}, column {column}: "
                              f"incomplete amount {cell!r} could not be confirmed from PDF text")
        if not label:
            if any(STATEMENT_VALUE.fullmatch(cell) and re.search(r"\d", cell) for cell in trailing):
                issues.append(f"collected row {row_number} has amounts but no label: {tuple(trailing)!r}")
            continue
        key = compact(label)
        if (key not in source_by_label and not is_item(label)
                and not any(STATEMENT_VALUE.fullmatch(cell) for cell in trailing)
                and not _split_trailing_statement_values(label)[1]):
            continue
        explicit_notes = {note for note, _ in source_by_label.get(key, ()) if note}
        note = trailing.pop(0) if trailing and (note_caption or trailing[0] in explicit_notes) else ""
        collected_by_label.setdefault(key, []).append((row_number, note, tuple(trailing)))

    for label in dict.fromkeys((*source_by_label, *collected_by_label)):
        pending_source = source_by_label.get(label, []).copy()
        collected = collected_by_label.get(label, ())
        if len(pending_source) == len(collected):
            # Repeated captions (for example, opening and closing subtotals)
            # must compare in source order, not against any row with the same label.
            for expected, (number, note, amounts) in zip(pending_source, collected):
                actual = (note, amounts if any(amounts) else ())
                if actual != expected:
                    issues.append(f"collected row {number} {label!r} could not be reconciled: "
                                  f"collected note/amounts={actual!r}; PDF note/amounts={expected!r}")
            continue
        pending_output = []
        for row_number, note, amounts in collected:
            candidate = (note, amounts)
            if candidate not in pending_source and not any(amounts):
                candidate = (note, ())  # Padding on a label-only row has no data.
            if candidate in pending_source:
                pending_source.remove(candidate)
            else:
                pending_output.append((row_number, note, amounts))
        for note, amounts in pending_source:
            issues.append(f"PDF row {label!r} has no confirmed collected counterpart: "
                          f"note/amounts={(note, amounts)!r}")
        for number, note, amounts in pending_output:
            issues.append(f"collected row {number} {label!r} has no confirmed PDF counterpart: "
                          f"note/amounts={(note, amounts)!r}")
    return issues


def _prefer_two_amount_cash_flow_text(cells, bbox, lines, *, note_column: bool = False) -> list[str] | None:
    """Use complete values from the same PDF baseline, with the established two-period layout."""
    if not cells or not cells[0]:
        return None

    def compact_row_start(value: str) -> str:
        compact = re.sub(r"\s+", "", value)
        # Text tables sometimes clip the section numeral off the left edge.
        return re.sub(r"^[一二三四五六七八九十\d]+[、.．]", "", compact)

    grid_label = compact_row_start(cells[0])
    same_row = _merge_visual_lines([
        (box, line) for box, line in lines if bbox[1] <= (box[1] + box[3]) / 2 < bbox[3]
    ])
    if len(same_row) != 1:
        return None
    line = same_row[0]
    prefix, amounts = _split_trailing_statement_values(line)
    if len(amounts) != 2 or any(value.startswith("(") != value.endswith(")") for value in amounts):
        return None
    note = CHINESE_NOTE_SUFFIX.search(prefix) or re.search(r"\s+(\d+(?:[A-Za-z]|\([\dA-Za-z]+\)))$", prefix)
    label = prefix[:note.start()] if note else prefix
    if not label or not re.search(r"[\u3400-\u9fff]", label):
        return None
    compact_label = compact_row_start(label)
    compact_prefix = compact_row_start(prefix)
    if grid_label not in (compact_label, compact_prefix):
        # Some text grids attach the first characters of an amount to the label.
        source_row = compact_row_start(line)
        amount_fragment = grid_label.removeprefix(compact_prefix)
        if not (source_row.startswith(grid_label) and grid_label.startswith(compact_prefix)
                and re.fullmatch(r"[\d,.()+\-−]+", amount_fragment)):
            return None
    return [label, note[1] if note else "", *amounts] if note_column else [prefix, *amounts]


def _two_amount_cash_flow_text_rows(text: str) -> dict[str, list[str]]:
    """Index complete cash-flow rows by their character stream, omitting ambiguous lines."""
    family = "cash_flow_statement"
    names = {_heading_item_key(name) for name in
             (*_statement_item_names(family), *_bank_statement_item_names(family))}
    lines_by_content = {}
    duplicates = set()
    for line in text.splitlines():
        key = re.sub(r"\s+", "", line)
        if key in lines_by_content:
            duplicates.add(key)
        lines_by_content[key] = line
    rows = {}
    for key, line in lines_by_content.items():
        if key in duplicates:
            continue
        label, values = _split_trailing_statement_values(line)
        if (len(values) == 2 and _heading_item_key(label) in names
                and all(value.startswith("(") == value.endswith(")") for value in values)):
            rows[key] = [label, *values]
    return rows


def _repair_two_amount_cash_flow_grid_row(cells, text_rows: dict[str, list[str]]) -> list[str] | None:
    """Use text only to re-split the same characters, never to replace intact values."""
    populated = [cell.strip() for cell in cells if cell and cell.strip()]
    if len(populated) < 2 or (
        len(populated) == 3 and all(STATEMENT_VALUE.fullmatch(cell) for cell in populated[1:])
    ):
        return None
    return text_rows.get(re.sub(r"\s+", "", "".join(populated)))


def _fill_group_and_bank_grid_amounts(visual_rows, table_data, top: float, bottom: float):
    """Fill four blank paired-scope amounts from a unique matching grid row."""
    def prefix(cells):
        return tuple(re.sub(r"\s+", "", cell or "") for cell in cells[:-4])

    visual_counts = Counter(prefix(cells) for cells in visual_rows)
    grid_by_prefix = {}
    for table, rows in table_data:
        for row, cells in zip(table.rows, rows):
            if len(cells) in (5, 6) and cells[0] and top <= row.bbox[1] < bottom:
                grid_by_prefix.setdefault(prefix(cells), []).append((row, cells))

    sources = {}
    used = set()
    for cells in visual_rows:
        if len(cells) not in (5, 6) or not cells[0] or any(cell.strip() for cell in cells[-4:]):
            continue
        key = prefix(cells)
        candidates = grid_by_prefix.get(key, [])
        if visual_counts[key] != 1 or len(candidates) != 1:
            continue
        row, grid_cells = candidates[0]
        amounts = [(cell or "").strip() for cell in grid_cells[-4:]]
        if all(COMBINED_AMOUNT.fullmatch(amount) for amount in amounts):
            cells[-4:] = amounts
            sources[id(cells)] = row.bbox
            used.add(id(grid_cells))
    return sources, used


def _split_combined_row(line: str, amount_count: int = 4) -> list[str] | None:
    """Split a visually aligned label, optional note, and amounts."""
    fields = line.rsplit(maxsplit=amount_count)
    if len(fields) != amount_count + 1 or not all(COMBINED_AMOUNT.fullmatch(cell) for cell in fields[1:]):
        return None
    label, *amounts = fields
    note = re.search(r"\s+(\d+(?:[A-Za-z]|(?:[（(][\dA-Za-z]+[）)])+)?)$", label)
    return [label[:note.start()] if note else label, note[1] if note else "", *amounts]


def _recover_split_balance_rows(lines: list[str], *, include_header: bool) -> list[list[str]]:
    """Recover a two-period balance sheet whose year and note/date headers are split."""
    for index, (year_line, date_line) in enumerate(zip(lines[:10], lines[1:10])):
        years = SPLIT_BALANCE_YEARS.fullmatch(year_line)
        dates = SPLIT_BALANCE_DATES.fullmatch(date_line)
        if years and dates:
            break
    else:
        return []
    rows = []
    for line in lines[index + 2:]:
        if _is_statement_footer(line) or line.startswith(("刊载于", "此财务报表已于")):
            break
        fields = line.rsplit(maxsplit=2)
        has_amounts = len(fields) == 3 and all(COMBINED_AMOUNT.fullmatch(value) for value in fields[1:])
        label = fields[0] if has_amounts else line
        note_match = CHINESE_NOTE_SUFFIX.search(label)
        note = note_match[1] if note_match else ""
        if note_match:
            label = label[:note_match.start()]
        if has_amounts:
            rows.append([re.sub(r"^[-—–]\s+", "", label), note, *fields[1:]])
            if STATEMENT_END_PATTERNS["balance_sheet"].search(label):
                break
        elif note or re.fullmatch(r"资产|负债|(?:股东|所有者)权益", label):
            rows.append([label, note, "", ""])
    if sum(bool(row[2]) for row in rows) < 5:
        return []
    if include_header:
        periods = [f"{year}年{date}" for year, date in zip(years.groups(), dates.groups())]
        rows.insert(0, ["项目", "附注", *periods])
    return rows


def _recover_group_and_bank_rows(
    lines: list[str], *, include_scope_header: bool, include_note_column: bool | None = None,
    statement: str = "income_statement",
    expected_amount_columns: int | None = None, allow_headerless: bool = False, trace: list[str] | None = None,
) -> list[list[str]]:
    """Read aligned group and bank amounts without treating row numbers as amounts."""
    header = next(((index, match) for index, line in enumerate(lines[:10])
                   if (match := GROUP_AND_BANK_SCOPE.fullmatch(line))), None)
    if header is None and not allow_headerless:
        if trace is not None:
            trace.append("group/bank: skipped page region; no scope header in first ten visual lines")
        return []
    rows = []
    chart_labels = [*_statement_item_names(statement), *_bank_statement_item_names(statement)]
    if statement == "cash_flow_statement":
        chart_labels += [name.replace("同业及其他金融机构款项", "同业及其他金融机构存放款项")
                         for name in _statement_item_names(statement)]
    item_names = {_heading_item_key(name) for name in chart_labels}
    raw_labels = {re.sub(r"\s+", "", name) for name in chart_labels}
    header_index, scope = header if header else (-1, None)
    body = lines[header_index + 1:]

    def amount_fields(line: str, count: int) -> list[str]:
        label, values = _split_trailing_statement_values(line)
        if not label or len(values) != count:
            return []
        if scope is None and (not any(character.isalpha() for character in label)
                              or CHINESE_NOTE_SUFFIX.fullmatch(" " + label)):
            return []
        return [label, *values]

    amount_columns = 4
    if scope is None:
        # A paired title can establish the statement context even when its
        # caption is absent, irregular, or on a previous page. Use the
        # preceding table width when available; otherwise infer it from rows.
        if expected_amount_columns in (2, 4):
            amount_columns = expected_amount_columns
        elif not any(amount_fields(line, 4) for line in body):
            amount_columns = 2
    note_width_source = "previous output width" if include_note_column is not None else "caption"
    if include_note_column is None:
        include_note_column = bool(scope and scope["note"]) or any(
            "附注" in line.split() for line in lines[header_index + 1:10]
        )
        if not include_note_column and scope is None:
            include_note_column = any(
                (fields := amount_fields(line, amount_columns)) and CHINESE_NOTE_SUFFIX.search(fields[0])
                for line in body
            )
            note_width_source = "body rows"
    if trace is not None:
        caption = (f"matched scope caption on visual line {header_index + 1}: {lines[header_index]!r}"
                   if scope else f"no exact scope caption; reading body with {amount_columns} amount columns")
        trace.append(f"group/bank: {caption}; note column={include_note_column} ({note_width_source})")

    def decision(index, message):
        if trace is not None:
            trace.append(f"group/bank visual line {index}: {message}")

    detached_amount_line = None
    for index, line in enumerate(body, header_index + 2):
        if (_is_statement_footer(line) or line.startswith(("刊载于", "此财务报表已于"))
                or re.fullmatch(r"第\s*\d+\s*页", line)):
            if scope is None and not rows:
                continue
            decision(index, f"stopped at footer: {line!r}")
            break
        amounts = line.split()
        if len(amounts) == amount_columns and all(STATEMENT_VALUE.fullmatch(value) for value in amounts):
            if rows and not any(rows[-1][1:]):
                label = rows.pop()[0]
                if rows and not any(rows[-1][1:]):
                    joined = rows[-1][0] + label
                    if _heading_item_key(joined) in item_names:
                        label = joined
                        rows.pop()
                rows.append([label, *([""] if include_note_column else []), *amounts])
                detached_amount_line = index
                decision(index, f"attached {amount_columns} detached amounts to preceding label-only row: {rows[-1]!r}")
            elif trace is not None:
                preceding = f"preceding row has a populated trailing cell: {rows[-1]!r}" if rows else "no preceding row"
                decision(index, f"rejected detached amounts {amounts!r}: {preceding}; "
                         "attachment requires every cell after the label (including any note) to be empty")
            continue
        fields = amount_fields(line, amount_columns)
        if fields:
            note = CHINESE_NOTE_SUFFIX.search(fields[0]) if include_note_column else None
            if note:
                fields[0] = fields[0][:note.start()]
            if rows and not any(rows[-1][-4:]) and fields[0] in {
                "后净额", "净额", "终止确认产生的收益",
            }:
                fields[0] = rows.pop()[0] + fields[0]
            else:
                joined = fields[0]
                for preceding_index in range(len(rows) - 1, max(-1, len(rows) - 9), -1):
                    previous = rows[preceding_index]
                    if any(previous[1:]):
                        break
                    joined = previous[0] + joined
                    if _heading_item_key(joined) in item_names:
                        fields[0] = joined
                        del rows[preceding_index:]
                        break
                    if _heading_item_key(previous[0]) in item_names:
                        break
            if include_note_column:
                fields.insert(1, note[1] if note else "")
            rows.append(fields)
            decision(index, f"accepted label and {amount_columns} amounts on one visual line: {fields!r}")
        elif amount_columns == 4 and re.match(r"(?:基本(?:\s*/\s*稀释)?|稀释)每股", line):
            fields = line.rsplit(maxsplit=2)
            if len(fields) == 3 and all(COMBINED_AMOUNT.fullmatch(value) for value in fields[1:]):
                label, *amounts = fields
                note = CHINESE_NOTE_SUFFIX.search(label) if include_note_column else None
                note_cells = [note[1] if note else ""] if include_note_column else []
                rows.append([label[:note.start()] if note else label, *note_cells, *amounts, "", ""])
                decision(index, f"accepted EPS row with two amounts: {rows[-1]!r}")
            else:
                decision(index, "rejected EPS line: expected a label and two trailing amounts")
        else:
            note = CHINESE_NOTE_SUFFIX.search(line) if include_note_column else None
            label = line[:note.start()] if note else line
            if detached_amount_line == index - 1:
                joined = _join_label_across_amounts(rows[-1][0], label, item_names)
                if joined:
                    rows[-1][0] = joined
                    if note:
                        rows[-1][1] = note[1]
                    decision(index, f"completed label after detached amounts: {rows[-1]!r}")
                    continue
            key = _heading_item_key(label)
            raw_label = re.sub(r"\s+", "", label)
            if rows and not any(rows[-1][1:]) and _heading_item_key(rows[-1][0]) not in item_names:
                joined = rows[-1][0] + label
                if _heading_item_key(joined) in item_names:
                    rows[-1][0] = joined
                    if note:
                        rows[-1][1] = note[1]
                    decision(index, f"joined label fragment to preceding row by chart label: {rows[-1]!r}")
                    continue
            if not re.search(r"[\u3400-\u9fff]", label) or not (
                (scope is not None and (rows or re.match(r"[（(][一二三四五六七八九十]+[）)]|[一二三四五六七八九十]+、", label)))
                or (key and any(name.startswith(key) for name in item_names))
                or (raw_label and any(name.startswith(raw_label) for name in raw_labels))
            ):
                decision(index, "ignored: not an amount line, eligible item label, or section heading")
                continue
            note_cells = [note[1] if note else ""] if include_note_column else []
            rows.append([label, *note_cells, *([""] * amount_columns)])
            decision(index, f"accepted label with blank amount cells: {rows[-1]!r}; "
                     f"line does not end in {amount_columns} parseable amounts")
    if rows and include_scope_header:
        label_columns = ["项目", "附注"] if include_note_column else ["" if scope else "项目"]
        scopes = ["本集团", "本集团", scope["bank"], scope["bank"]] if scope else [""] * amount_columns
        rows.insert(0, [*label_columns, *scopes])
        if scope and scope["note"]:
            # Preserve the period labels that would otherwise be lost when
            # replacing a grid whose note and scope captions share a line.
            captions = lines[header_index + 1:header_index + 4]
            if statement == "balance_sheet" and len(captions) >= 2:
                years = re.findall(r"20\d{2}\s*年", captions[0])
                dates = re.findall(r"\d{1,2}\s*月\s*\d{1,2}\s*日", captions[1])
                periods = [year + date for year, date in zip(years, dates)] if len(years) == len(dates) == 4 else []
            else:
                periods = _combined_flow_periods(captions) if captions else []
            if periods:
                rows.insert(1, [""] * len(label_columns) + periods)
    return rows


def _is_statement_footer(line: str) -> bool:
    compact = re.sub(r"\s+", "", line)
    return (compact.startswith(("后附财务报表附注", "后附的财务报表附注"))
            or re.fullmatch(r"[-—–－]?\d+[-—–－]", compact) is not None
            or any(marker in compact for marker in SIGNOFF_MARKERS))


def _recover_two_column_statement(statement: str, lines: list[str] | tuple[str, ...]) -> list[list[str]]:
    """Read unruled rows under a split comparative caption with repeated units."""
    is_balance_sheet = statement == "balance_sheet"
    header_size = 2 if is_balance_sheet else 3
    if len(lines) <= header_size:
        return []
    asset_label = r"资产|负债[及和](?:股东|所有者)权益"
    unit = "人民币百万元"
    year = r"20\d{2}\s*年"
    month_day = r"\d{1,2}\s*月\s*\d{1,2}\s*日"
    if is_balance_sheet:
        dates = re.fullmatch(rf"({year}\s*{month_day}) ({year}\s*{month_day})", lines[0])
        label = re.fullmatch(rf"({asset_label}) {unit} {unit}", lines[1])
        if dates and label:
            asset_heading = label[1]
            periods = dates.groups()
        elif (len(lines) > 3
              and (years := re.fullmatch(rf"({year}) ({year})", lines[0]))
              and (dates := re.fullmatch(rf"(?:(?P<label>{asset_label}) )?({month_day}) ({month_day})", lines[1]))
              and (units := re.fullmatch(rf"(?:(?P<label>{asset_label}) )?{unit} {unit}", lines[2]))
              and bool(dates["label"]) != bool(units["label"])):
            header_size = 3
            # Pair years and month/day by column, not by flattened text order.
            asset_heading = dates["label"] or units["label"]
            periods = (f"{years[1]}{dates[2]}", f"{years[2]}{dates[3]}")
        else:
            return []
        rows = [["", *periods], [asset_heading, unit, unit]]
        closing_label = "资产总计" if asset_heading == "资产" else "负债[及和].+权益总计"
    else:
        years = re.fullmatch(rf"(项目 )?({year}) ({year}(?:\s*注(?:释)?)?)", lines[1])
        if years is None or not re.fullmatch(r"截至\s*\d+\s*月\s*\d+\s*日止\s*\d+\s*个月期间", lines[0]):
            return []
        if lines[2] != f"{'' if years[1] else '项目 '}{unit} {unit}":
            return []
        rows = [["", lines[0], ""], [(years[1] or "").strip(), years[2], years[3]],
                ["" if years[1] else "项目", unit, unit]]
        closing_label = (
            r"稀释每股(?:[（(]亏损[）)]/)?收益.*" if statement == "income_statement"
            else STATEMENT_END_PATTERNS[statement]
        )
    found_end = False
    income_item_names = (
        {normalize_statement_label(name) for name in _statement_item_names(statement)}
        if statement == "income_statement" else set()
    )
    body_lines = iter(enumerate(lines[header_size:], start=header_size))
    for index, line in body_lines:
        if re.match(r"注(?:释)?[：:]|\d+\s*/\s*\d+$|董事长\s", line) or re.fullmatch(r"[_\s]+", line) or _is_statement_footer(line):
            break
        fields = line.rsplit(maxsplit=2)
        if len(fields) == 3 and all(COMBINED_AMOUNT.fullmatch(cell) for cell in fields[1:]):
            if income_item_names and len(rows) > header_size and not any(rows[-1][1:]):
                joined_label = rows[-1][0] + fields[0]
                if normalize_statement_label(joined_label) in income_item_names:
                    rows.pop()
                    fields[0] = joined_label
            if (statement == "cash_flow_statement" and len(rows) > 3 and not any(rows[-1][1:])
                    and re.fullmatch(r"(?:处置|购建).*(?:无形资产|其他长)|其中：子公司.*(?:投资收|股东的)", rows[-1][0])):
                fields[0] = rows.pop()[0] + fields[0]
            rows.append(fields)
            if re.fullmatch(closing_label, re.sub(r"\s+", "", fields[0])):
                found_end = True
                if statement != "income_statement":
                    break
        elif COMBINED_AMOUNT.fullmatch(fields[-1]):
            # A pair can fall below its label or between two wrapped fragments.
            if (len(fields) != 2 or not all(COMBINED_AMOUNT.fullmatch(cell) for cell in fields)
                    or len(rows) <= header_size or any(rows[-1][1:])):
                return []
            label = rows[-1][0]
            if index + 1 < len(lines):
                following = lines[index + 1].split()
                # A populated next row starts a new item, not a label continuation.
                if following and not COMBINED_AMOUNT.fullmatch(following[-1]):
                    label += next(body_lines)[1]
            rows[-1] = [label, *fields]
        else:
            rows.append([line, "", ""])
    return rows if found_end else []


def _has_comprehensive_income_after_eps(lines: list[str]) -> bool:
    eps_seen = False
    for line in lines:
        if _is_statement_footer(line):
            break
        compact = re.sub(r"\s+", "", line)
        if STATEMENT_END_PATTERNS["income_statement"].match(compact):
            eps_seen = True
        elif eps_seen and compact.startswith(("其他综合收益", "综合收益")):
            return True
    return False


def _combined_flow_periods(header_lines: list[str]) -> list[str]:
    """Read four annual or three-line interim captions in column order."""
    if not header_lines:
        return []
    annual = re.findall(r"20\d{2}\s*年度", header_lines[-1])
    if annual:
        return annual if len(annual) == 4 and annual[:2] == annual[2:] else []
    if len(header_lines) < 3:
        return []

    fragments = []
    for pattern, line in zip(
        (r"截至\s*20\d{2}\s*年", r"\d{1,2}\s*月\s*\d{1,2}\s*日止",
         r"(?:\d{1,2}|[一二三四五六七八九十两]{1,3})\s*个月期间"),
        header_lines[-3:],
    ):
        cells = re.findall(pattern, line)
        if len(cells) != 4 or re.sub(pattern, "", line).strip():
            return []
        fragments.append(cells)
    periods = [" ".join(parts) for parts in zip(*fragments)]
    return periods if periods[:2] == periods[2:] else []


def _recover_combined_flow_rows(statement: str, lines: list[str]) -> list[list[str]]:
    """Recover an unruled combined income or cash-flow table from full-width text."""
    for index, line in enumerate(lines[1:], 1):
        if re.fullmatch(r"(?:项目|科目)\s+附注\s+合并\s+合并\s+公司\s+公司", line):
            break
    else:
        return []
    periods = _combined_flow_periods(lines[:index])
    if not periods:
        return []

    rows = [["", "", *periods], lines[index].split()]
    known_labels = {normalize_statement_label(name) for name in _statement_item_names(statement)}
    recognized = set()
    is_cash_flow = statement == "cash_flow_statement"
    post_eps_income = not is_cash_flow and _has_comprehensive_income_after_eps(lines[index + 1:])
    recovered_closing_cash = False
    for line in lines[index + 1:]:
        if not line.strip():
            continue
        if _is_statement_footer(line):
            break
        row = _split_combined_row(line)
        if row is None:
            # A partially read amount row may have shifted columns.
            if COMBINED_AMOUNT.fullmatch(line.split()[-1]):
                return []
            rows.append([line, "", "", "", "", ""])
            continue
        if (is_cash_flow and len(rows) > 2 and not any(rows[-1][1:])
                and re.fullmatch(r"(?:处置|购建).+(?:和|及)其他", rows[-1][0])
                and row[0].startswith("长期资产")):
            # The amounts sit on the second line of a long asset caption.
            row[0] = rows.pop()[0] + row[0]
        elif post_eps_income and len(rows) > 2 and not any(rows[-1][1:]):
            joined = rows[-1][0] + row[0]
            # Older captions sometimes insert "/（损失）" mid-label.
            matching_label = re.sub(r"/\s*[（(]损失[）)]", "", joined)
            if normalize_statement_label(matching_label) in known_labels:
                row[0] = joined
                rows.pop()
        rows.append(row)
        label = normalize_statement_label(row[0])
        if label in known_labels:
            recognized.add(label)
        if is_cash_flow and STATEMENT_END_PATTERNS[statement].fullmatch(re.sub(r"\s+", "", row[0])):
            recovered_closing_cash = True
            break
    if len(recognized) < 5:
        return []
    if is_cash_flow:
        return rows if recovered_closing_cash else []
    return rows if {"营业利润", "净利润"} <= recognized else []


def _combined_balance_sheet_rows(lines, ending: re.Pattern[str], amount_count: int) -> list[list[str]]:
    """Read unruled rows with four aligned amounts and an optional note."""
    rows = []
    for line in lines:
        if not line.strip():
            continue
        if line in ("流动资产", "非流动资产", "流动负债", "非流动负债", "股东权益", "所有者权益"):
            rows.append([line, *([""] * (amount_count + 1))])
            continue
        row = _split_combined_row(line, amount_count)
        if row is None:
            # A populated row with a missing amount cannot be reconstructed
            # safely by splitting text; do not silently shift its columns.
            if COMBINED_AMOUNT.fullmatch(line.split()[-1]):
                return []
            continue
        rows.append(row)
        if ending.fullmatch(re.sub(r"\s+", "", row[0])):
            return rows
    return []


def _recover_titleless_balance_sheet(asset_lines, continuation_lines, page_number: int) -> Statement | None:
    """Recover a combined balance sheet from visual rows and matching page totals."""
    asset_header = next((i for i, line in enumerate(asset_lines) if COMBINED_ASSET_HEADER.fullmatch(line)), None)
    liability_header = next((i for i, line in enumerate(continuation_lines)
                             if COMBINED_LIABILITY_HEADER.fullmatch(line)), None)
    if asset_header is None or liability_header is None:
        return None
    scopes = asset_lines[asset_header].split()[2:]
    amount_count = len(scopes)
    period_count = scopes.count("合并")
    if amount_count != 2 * period_count or scopes != continuation_lines[liability_header].split()[2:]:
        return None

    heading = next(
        (match for line in continuation_lines[:liability_header]
         if re.search(r"[（(]续[）)]$", line)
         and (match := HEADING.fullmatch(re.sub(r"\s+", "", line)))
         and match[1] in ("合并及公司资产负债表", "合并及母公司资产负债表")),
        None,
    )
    dates = match_dates(continuation_lines[liability_header - 1]) if liability_header else []
    if not dates and liability_header >= 2:
        years, months_and_days = continuation_lines[liability_header - 2:liability_header]
        year_cells = re.findall(r"20\d{2}\s*年", years)
        month_day_cells = re.findall(r"\d{1,2}\s*月\s*\d{1,2}\s*日", months_and_days)
        if len(year_cells) == len(month_day_cells) == amount_count:
            dates = match_dates(" ".join(
                year + month_day for year, month_day in zip(year_cells, month_day_cells)
            ))
    unit = AMOUNT_UNIT_PATTERN.search("".join(continuation_lines[:liability_header]))
    if (heading is None or len(dates) != amount_count or dates[:period_count] != dates[period_count:]
            or dates[0] <= dates[1] or unit is None
            or match_reporting_dates(heading[0]) != dates[:1]):
        return None
    # A matching dated heading on the asset page corroborates the row evidence.
    asset_heading = re.sub(r"[（(]续[）)]$", "", heading[0])
    has_matching_heading = any(
        re.sub(r"\s+", "", line) == asset_heading for line in asset_lines[:asset_header]
    )
    if not _has_ordered_statement_rows(
        asset_lines[asset_header + 1:], heading[1],
        minimum_balance_sheet_anchors=2 if has_matching_heading else 3,
    ):
        return None

    assets = _combined_balance_sheet_rows(asset_lines[asset_header + 1:], re.compile(r"资产总计"), amount_count)
    liabilities = _combined_balance_sheet_rows(
        continuation_lines[liability_header + 1:], STATEMENT_END_PATTERNS["balance_sheet"], amount_count)
    if not assets or not liabilities or assets[-1][2:] != liabilities[-1][2:]:
        return None
    assets.insert(0, asset_lines[asset_header].split())
    liabilities.insert(0, continuation_lines[liability_header].split())
    rows = [["项目", "附注", *[f"{date}（{scope}）" for date, scope in
                              zip(dates, scopes)]], *assets, *liabilities]
    return Statement(
        heading[1], pages=[page_number, page_number + 1], rows=rows,
        text=f"{heading[0]}\n{unit[0]}\n" + "\n".join(asset_lines[asset_header:] + continuation_lines[liability_header:]),
        source_rows=[
            {"page_number": source_page, "bbox": None, "cells": cells}
            for source_page, section in ((page_number, assets), (page_number + 1, liabilities))
            for cells in section
        ],
    )


def _start_statement(result: ReportExtraction, active: Statement | None, title: str | None) -> Statement | None:
    if title not in STATEMENTS:
        return None
    name = STATEMENTS[title]
    existing = getattr(result, name)
    if existing is None:
        statement = Statement(title)
        setattr(result, name, statement)
        return statement
    if active is existing and existing.title == title:
        return active
    if _statement_title_priority(title) > _statement_title_priority(existing.title):
        # A generic statement caption can occur in an earlier note table.
        # If the actual consolidated statement appears later, discard that
        # earlier capture and use the consolidated table and its date instead.
        statement = Statement(title)
        setattr(result, name, statement)
        if name == "balance_sheet":
            result.balance_sheet_reporting_date = ""
            result.balance_sheet_table_reporting_date = ""
        return statement
    return None


def _extract_report_impl(pdf_path: str | Path, *, verbose: bool = False,
                         trace_cell_split: bool = False) -> ReportExtraction:
    """Extract the best-supported consolidated statements, including continuations."""
    path = Path(pdf_path).resolve()
    result = ReportExtraction(pdf_file=str(path), pdf_hash=_read_pdf_hash(path))
    active: Statement | None = None
    with pymupdf.open(path) as document:
        for font_xref, cmap_xref in SOURCE_FONT_UNICODE_REPAIRS.get(result.pdf_hash, {}).items():
            document.xref_set_key(font_xref, "ToUnicode", f"{cmap_xref} 0 R")
        page_lines = [page_text_lines(page) for page in document]
        headings, winners = _rank_report_headings(page_lines, verbose=verbose)
        for page_number, (page, lines, page_headings) in enumerate(zip(document, page_lines, headings), 1):
            # Reuse the one extracted text representation for metadata checks.
            # Calling page.get_text() again reparses the same page and can
            # repeatedly trigger MuPDF diagnostics for damaged cross-references.
            if page_number <= 3 and not result.title_reporting_date:
                page_text = "\n".join(text for _, text in lines)
                result.title_reporting_date = match_title_reporting_date(page_text) or ""
            if not result.stock_code:
                result.stock_code = next(
                    (code for _, text in lines for line in text.splitlines()
                     if (code := match_stock_code(line))),
                    "",
                )
                if not result.stock_code and any("代码" in text for _, text in lines):
                    result.stock_code = next(
                        (code for line in _merge_visual_lines(lines)
                         if (code := match_stock_code(line))),
                        "",
                    )
            boundary_trace = [] if verbose else None
            boundaries = _find_page_boundaries(lines, page_headings, winners, active, trace=boundary_trace)
            if boundary_trace:
                print(f"Statement boundaries, page {page_number}:")
                for message in boundary_trace:
                    print(f"  {message}")
            combined_balance_sheet_page = not boundaries or (
                len(boundaries) == 1 and boundaries[0][1] in (
                    "合并及公司资产负债表", "合并及母公司资产负债表",
                )
            )
            if result.balance_sheet is None and combined_balance_sheet_page and page_number < len(document):
                asset_lines = _merge_visual_lines(lines)
                if any(COMBINED_ASSET_HEADER.fullmatch(line) for line in asset_lines):
                    recovered = _recover_titleless_balance_sheet(
                        asset_lines, _merge_visual_lines(page_lines[page_number]), page_number)
                    if trace_cell_split:
                        print(_purple_cell_trace(f"Cell split trace: titleless balance-sheet visual detector, "
                                                 f"pages {page_number}–{page_number + 1}: "
                                                 f"{'selected' if recovered else 'rejected'} split caption recovery"))
                        if recovered:
                            for cells in recovered.rows:
                                print(_purple_cell_trace(f"  titleless balance-sheet candidate row: {cells!r}"))
                    if recovered is not None:
                        result.balance_sheet = recovered
                        result.balance_sheet_table_reporting_date = recovered.rows[0][2].split("（", 1)[0]
            top = 0.0
            for bbox, title in boundaries:
                active = _collect_statement_region(
                    page, page_number, lines, active, result, top, bbox[1], verbose=verbose,
                    trace_cell_split=trace_cell_split,
                    continuation_heading_below=active is not None and title == active.title,
                    statement_boundary_below=True,
                )
                active = _start_statement(result, active, title)
                if active is not None and not active.text:
                    heading_text = next((text for line_bbox, text in lines if line_bbox == bbox), "")
                    heading_dates = match_reporting_dates(heading_text)
                    if heading_dates:
                        # The region below starts after this heading. Retain
                        # its explicit date before reading split table headers.
                        active.text = heading_text + "\n"
                        if STATEMENTS[active.title] == "balance_sheet":
                            result.balance_sheet_reporting_date = heading_dates[0]
                top = bbox[3]
            active = _collect_statement_region(page, page_number, lines, active, result, top, page.rect.height,
                                               verbose=verbose, trace_cell_split=trace_cell_split)
    _finalize_extraction(result, path)
    return result


def _finalize_extraction(result: ReportExtraction, path: Path) -> None:
    """Complete statement captions and resolve the report's date and stock code."""
    # Some reports omit the currency unit from the income statement or cash
    # flow statement even though it is stated on the balance sheet. Inherit
    # it only when that statement has no unit of its own.
    balance_sheet = result.balance_sheet
    balance_sheet_unit = (
        AMOUNT_UNIT_PATTERN.search(balance_sheet.text)
        if balance_sheet is not None else None
    )
    if balance_sheet_unit:
        for statement_name in ("income_statement", "cash_flow_statement"):
            statement = getattr(result, statement_name)
            if statement is not None and not AMOUNT_UNIT_PATTERN.search(statement.text):
                statement.text += "\n" + balance_sheet_unit.group(0)
                result.warnings.append(
                    f"{statement_name}: amount unit inherited from the report's balance-sheet caption"
                )
    for name in STATEMENT_FIELDS:
        statement = getattr(result, name)
        if statement is None:
            continue
        unit = AMOUNT_UNIT_PATTERN.search(statement.text)
        statement.amount_unit = unit.group(0) if unit else None
        dates = match_reporting_dates(statement.text)
        statement.reporting_date = dates[0] if dates else None
    _reconcile_income_tax_benefit(result.income_statement)
    result.balance_sheet_reporting_date = (
        result.balance_sheet_table_reporting_date or result.balance_sheet_reporting_date
    )
    if balance_sheet is not None and result.balance_sheet_table_reporting_date:
        balance_sheet.reporting_date = result.balance_sheet_table_reporting_date
    result.reporting_date = result.balance_sheet_reporting_date or result.title_reporting_date
    if result.balance_sheet_reporting_date and result.title_reporting_date:
        result.reporting_dates_match = result.balance_sheet_reporting_date == result.title_reporting_date
    if not result.stock_code:
        for component in reversed(path.parts):
            code = re.search(r"(?<!\d)((?:00|60|30|68)\d{4})(?!\d)", component)
            if code:
                result.stock_code = code.group(1)
                break


def extract_report(pdf_path: str | Path, *, verbose: bool = False,
                   trace_cell_split: bool = False) -> ReportExtraction:
    """Extract a report while coalescing MuPDF's potentially huge error flood."""
    path = Path(pdf_path).resolve()
    tools = pymupdf.TOOLS
    tools.reset_mupdf_warnings()
    tools.mupdf_display_errors(False)
    try:
        return _extract_report_impl(path, verbose=verbose, trace_cell_split=trace_cell_split)
    finally:
        tools.mupdf_display_errors(True)
        diagnostics = tools.mupdf_warnings()
        missing_xref_count = diagnostics.count("cannot find object in xref")
        if missing_xref_count:
            print(
                f"MuPDF reported {missing_xref_count} missing cross-reference objects "
                f"while extracting {path.name}; continuing with best-effort extraction.",
                file=sys.stderr,
                flush=True,
            )


def compare_metadata(registered: dict, extracted: ReportExtraction) -> list[str]:
    """Return metadata conflicts, using a registered date if the PDF omits it."""
    mismatches = []
    for field in ("stock_code", "reporting_date"):
        registered_value = registered.get(field)
        if not registered_value:
            continue
        registered_text = registered_value.isoformat() if hasattr(registered_value, "isoformat") else str(registered_value)
        extracted_text = getattr(extracted, field)
        if field == "reporting_date" and not extracted_text:
            setattr(extracted, field, registered_text)
            warning = f"reporting_date unavailable in PDF; using database value {registered_text}"
            extracted.warnings.append(warning)
            continue
        if registered_text != extracted_text:
            mismatches.append(f"{field}: database={registered_text!r}, PDF={extracted_text!r}")
    return mismatches


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hash", dest="pdf_hash",
                        help="Extract one registered PDF by its hash, regardless of current stage, "
                             "and even when manually edited Markdown exists")
    parser.add_argument("--stock_code", help="Extract only reports for this stock code")
    parser.add_argument("--stage", nargs="+", choices=get_args(ReportDigestionStage),
                        help="Extract reports at these digestion stages (default: FileOK)")
    parser.add_argument("--ignore-stock-code", action="store_true",
                        help="Continue extraction when the PDF stock code differs from the registered code")
    parser.add_argument("--retry", action="store_true",
                        help="Retry reports currently at the ExtractErr stage")
    parser.add_argument("--verbose", "-v", action="store_true",
                        help="Print heading rankings, table boundaries, row decisions, and extracted Markdown to stdout")
    parser.add_argument("--trace-cell-split", action="store_true",
                        help="Print detector cell bounds, row comparisons, and selection decisions to stdout in purple")
    args = parser.parse_args()
    if args.stage and args.retry:
        parser.error("--stage cannot be combined with --retry")
    if args.stage and args.pdf_hash:
        parser.error("--stage cannot be combined with --hash")
    return args


def _load_reports(storage: LineItemStorage, pdf_hash: str | None,
                  stock_code: str | None, retry: bool = False,
                  stages: list[str] | None = None) -> list[dict]:
    if pdf_hash:
        report = storage.get_report_by_hash(pdf_hash)
        reports = [report] if report and (not stock_code or report.get("stock_code") == stock_code) else []
    elif retry:
        reports = storage.get_reports_at_FileOK(stock_code=stock_code, retry=True)
    elif stages:
        reports = storage.get_reports_at_stages(tuple(stages), stock_code=stock_code)
    else:
        reports = (storage.get_reports_at_FileOK(stock_code=stock_code)
                   if stock_code else storage.get_reports_at_FileOK())
    return [_resolve_report_path(report) for report in reports]


def _resolve_report_path(report: dict) -> dict:
    """Resolve a stored PDF path, including the legacy CNINFO directory layout."""
    path_value = report.get("local_path")
    if not path_value:
        return report
    path = Path(path_value).expanduser()
    if not path.is_absolute():
        path = PROJECT_DIR / path
    path = path.resolve()
    if path.is_file():
        return {**report, "local_path": str(path)}

    parts = path.parts
    reports_index = next((index for index in range(len(parts) - 2)
                          if parts[index] == "reports"
                          and parts[index + 1] == "cninfo"), None)
    if reports_index is None:
        return {**report, "local_path": str(path)}
    stock_dir = parts[reports_index + 2]
    if not re.fullmatch(r"\d{6}", stock_dir):
        return {**report, "local_path": str(path)}
    stock_code = str(report.get("stock_code") or stock_dir)
    if stock_code != stock_dir or not re.fullmatch(r"\d{6}", stock_code):
        return {**report, "local_path": str(path)}
    mapped_parts = (parts[:reports_index]
                    + ("reports", "download", stock_code[-2:], stock_code)
                    + parts[reports_index + 3:])
    mapped_path = Path(*mapped_parts).resolve()
    if mapped_path.is_file():
        return {**report, "local_path": str(mapped_path)}
    return {**report, "local_path": str(path)}


def _print_extraction_summary(result: ReportExtraction) -> None:
    for label, name in zip(("BS", "IS", "CF"), STATEMENT_FIELDS):
        statement = getattr(result, name)
        if statement is None:
            print(f"\t{label} not extracted")
        else:
            print(f"\t{label} {statement.title}\t@ {statement.pages}")


def _skip_exported_extraction(storage: LineItemStorage, report: dict) -> bool:
    """Complete extraction from manual exports without reading the PDF."""
    if not has_exported_markdown(report):
        return False
    pdf_hash = report["pdf_hash"]
    storage.update_report_digestion_stage(pdf_hash, "ExtractOK")
    print(f"{pdf_hash}: exported Markdown found; skipping extraction and setting ExtractOK", flush=True)
    return True


def _extract_one_report(storage: LineItemStorage, report: dict, *, verbose: bool = False,
                        force_pdf: bool = False, ignore_stock_code: bool = False,
                        trace_cell_split: bool = False) -> None:
    if not force_pdf and _skip_exported_extraction(storage, report):
        return
    pdf_hash = report["pdf_hash"]
    path_value = report["local_path"]
    if not path_value:
        raise ValueError(f"Report {pdf_hash} has no local PDF path")
    path = Path(path_value).resolve()
    print(f"Extracting {pdf_hash} {path}")
    result = extract_report(path, verbose=verbose, trace_cell_split=trace_cell_split)
    if result.pdf_hash != pdf_hash:
        raise ValueError(f"PDF hash mismatch: expected {pdf_hash}, got {result.pdf_hash}")
    mismatches = compare_metadata(report, result)
    if ignore_stock_code:
        ignored_mismatches = [mismatch for mismatch in mismatches
                              if mismatch.startswith("stock_code:")]
        mismatches = [mismatch for mismatch in mismatches
                      if not mismatch.startswith("stock_code:")]
        for mismatch in ignored_mismatches:
            print(f"Warning: ignoring PDF metadata mismatch {pdf_hash}: {mismatch}", flush=True)
    for warning in result.warnings:
        print(f"Warning: {path}: {warning}", flush=True)
    if mismatches:
        raise ValueError(f"PDF metadata mismatch {pdf_hash}: {'; '.join(mismatches)}")
    payload = json.dumps(asdict(result), ensure_ascii=False, indent=2)
    markdown = {
        name: statement.markdown() if (statement := getattr(result, name)) is not None else None
        for name in STATEMENT_FIELDS
    }
    if verbose:
        use_color = sys.stdout.isatty()
        for name, text in markdown.items():
            if text:
                text = _markdown_with_merge_diagnostics(
                    getattr(result, name), name, row_color=MARKDOWN_COLORS[name] if use_color else "",
                )
                print(f"{MARKDOWN_COLORS[name]}{text}\033[0m" if use_color else text, flush=True)
    storage.store_extracted_report(
        pdf_hash, payload, markdown["balance_sheet"], markdown["income_statement"],
        markdown["cash_flow_statement"], local_path=result.pdf_file,
        stock_code=(report.get("stock_code") if ignore_stock_code else result.stock_code),
        reporting_date=result.reporting_date,
    )
    duplicate_groups = (
        storage.find_duplicate_date_reports(result.stock_code)
        if result.stock_code and result.reporting_date else []
    )
    if not isinstance(duplicate_groups, list):
        duplicate_groups = []
    conflict = next((group for group in duplicate_groups if pdf_hash in group["pdf_hashes"]), None)
    if conflict:
        involved = ", ".join(
            f"{path or duplicate_hash} ({duplicate_hash})"
            for path, duplicate_hash in zip(conflict["local_paths"], conflict["pdf_hashes"])
        )
        raise DuplicateDateError(
            f"Duplicate stock_code/reporting_date {result.stock_code}/"
            f"{result.reporting_date}: {involved}"
        )
    warm_statement_previews(result)
    missing = [name for name, text in markdown.items() if not text or not text.strip()]
    if missing:
        raise ValueError(f"Empty extracted statements {pdf_hash}:  {', '.join(missing)}")
    _print_extraction_summary(result)


def _mark_extraction_error(storage: LineItemStorage, pdf_hash: str, path: object) -> None:
    # A failed database write must not poison the next report's transaction.
    storage.close()
    if not storage.database_url:
        return
    try:
        storage.update_report_digestion_stage(pdf_hash, "ExtractErr")
    except Exception as stage_error:
        print(f"{path}: unable to save ExtractErr: {stage_error}", file=sys.stderr)
        storage.close()


def main() -> int:
    args = _parse_args()
    succeeded = 0
    failures = 0
    with LineItemStorage() as storage:
        if not storage.database_url:
            print("DATABASE_URL is not configured", file=sys.stderr)
            return 1
        try:
            reports = _load_reports(storage, args.pdf_hash, args.stock_code, args.retry, args.stage)
        except Exception as error:
            print(f"Unable to load reports: {error}", file=sys.stderr)
            return 1
        if not reports:
            if args.pdf_hash:
                print(f"No report found for hash {args.pdf_hash}.", file=sys.stderr)
                return 1
            stage_description = ", ".join(args.stage) if args.stage else ("ExtractErr" if args.retry else "FileOK")
            print(f"No reports at {stage_description} stage.")
            if args.stock_code:
                try:
                    registered = storage.get_report_listing(args.stock_code)
                except Exception as error:
                    print(f"Unable to list reports: {error}", file=sys.stderr)
                    return 1
                print(f"Registered reports for {args.stock_code}: {len(registered)}")
                if registered:
                    print("Hash\tStage\tFile path")
                use_color = sys.stdout.isatty()
                for report in registered:
                    path = report["local_path"]
                    if path:
                        full_path = Path(path).expanduser()
                        if not full_path.is_absolute():
                            full_path = PROJECT_DIR / full_path
                        path_text = str(full_path.resolve())
                    else:
                        path_text = "-"
                    line = f"{report['pdf_hash']}\t{report['digestion_stage']}\t{path_text}"
                    if use_color and report["digestion_stage"].endswith("Err"):
                        line = f"\033[31m{line}\033[0m"
                    print(line)
            return 0
        for report in reports:
            pdf_hash = report["pdf_hash"]
            path = report["local_path"]
            try:
                print(f"Extract {pdf_hash} {report['stock_code']} {report['reporting_date']}: Markdown source: {markdown_source(report)}", flush=True)
                _extract_one_report(
                    storage, report, verbose=args.verbose,
                    force_pdf=args.pdf_hash is not None,
                    ignore_stock_code=args.ignore_stock_code,
                    trace_cell_split=args.trace_cell_split)
                succeeded += 1
            except Exception as error:
                failures += 1
                print(f"{path}: {error}", file=sys.stderr)
                if not isinstance(error, DuplicateDateError):
                    _mark_extraction_error(storage, pdf_hash, path)
    print(f"Summary: {succeeded} succeeded, {failures} failed", flush=True)
    return int(failures > 0)


if __name__ == "__main__":
    raise SystemExit(main())
