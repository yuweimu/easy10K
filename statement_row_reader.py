"""Markdown layout, wrapped-caption reconstruction, and statement row reading."""

from dataclasses import dataclass
import re
from statement_parsing import clean_cell_text, normalize_statement_label
from statement_parsing import remove_chinese_caption_spacing, split_cells
from statement_report_rules import SOURCE_INCOME_IGNORED_ROWS


def _statement_amount_text(cells, column, label, statement):
    text = cells[column]
    if (statement == "cash_flow_statement"
            and label in ("筹资活动现金流入小计", "筹资活动现金流出小计")):
        number = r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
        match = re.fullmatch(rf"\s*({number})\s{{2,}}({number})\s*", text)
        if match:
            return match.group(1)
    return text


def _continues_after_project_header(lines, line_index, label, names):
    header_index = line_index + 1
    while header_index < len(lines):
        candidate = lines[header_index]
        if not candidate.strip().startswith("|"):
            header_index += 1
            continue
        header_cells = split_cells(candidate)
        if header_cells and normalize_statement_label(header_cells[0]) == "项目":
            break
        return False
    else:
        return False
    continuation_index = header_index + 1
    while continuation_index < len(lines):
        candidate = lines[continuation_index]
        if not candidate.strip().startswith("|"):
            continuation_index += 1
            continue
        continuation_cells = split_cells(candidate)
        if not continuation_cells:
            continuation_index += 1
            continue
        if all(re.fullmatch(r"[：:]?-{3,}[：:]?", clean_cell_text(cell))
               for cell in continuation_cells if clean_cell_text(cell)):
            continuation_index += 1
            continue
        continuation = normalize_statement_label(continuation_cells[0])
        combined = normalize_statement_label(label + continuation)
        return any(normalize_statement_label(name) == combined for name in names)
    return False


def _continues_in_next_row(lines, line_index, label, names):
    for candidate in lines[line_index + 1:]:
        if not candidate.strip().startswith("|"):
            continue
        continuation_cells = split_cells(candidate)
        if not continuation_cells:
            continue
        continuation = normalize_statement_label(continuation_cells[0])
        if not continuation or continuation in ("项目", "科目"):
            continue
        if any(clean_cell_text(cell) for cell in continuation_cells[1:]):
            return False
        # Normalize again after joining: synonyms can span the line break
        # (for example 联营企业和合营企 + 业).
        combined = normalize_statement_label(label + continuation)
        return any(normalize_statement_label(name) == combined for name in names)
    return False


def _detect_pending_label(raw, label, cells, statement, names):
    """Return a label fragment that should be joined with the next row."""
    has_amount = any(clean_cell_text(cell) for cell in cells[1:])
    if re.search(r"[/／]?[（(](?:亏|损)$", raw) and not has_amount:
        return raw
    if (len(label) >= 8 and not label.endswith("产生的现金流量")
            and not has_amount
            and not any(normalize_statement_label(name) == label for name in names)
            and any(normalize_statement_label(name).startswith(label)
                    and len(normalize_statement_label(name)) > len(label)
                    for name in names)):
        return raw
    if (statement == "cash_flow_statement"
            and not label.endswith("产生的现金流量")
            and not has_amount
            and any(normalize_statement_label(name).startswith(label)
                    and len(normalize_statement_label(name)) > len(label)
                    for name in names)):
        return label
    return None


@dataclass
class StatementRow:
    line: int
    label: str
    original_label: str
    cells: list[str]
    amount_column: int
    is_final_total: bool = False

    @property
    def markdown_source(self) -> tuple[int, str]:
        caption = self.cells[0]
        if clean_cell_text(caption) != self.original_label:
            # The reader may have joined a caption wrapped over multiple rows.
            caption = self.original_label
        return self.line, remove_chinese_caption_spacing(caption)


def read_statement_rows(markdown, resolver, issues, reporting_date=None):
    """Yield normalized rows while retaining layout evidence and source positions."""
    statement_type = resolver.statement_type
    pdf_hash = resolver.pdf_hash
    item_chart_names = resolver.names
    amount_column = 1

    pending_label = ""
    pending_amount_cells = None
    table_width = None

    is_q3_report = (
        statement_type == "income_statement"
        and str(reporting_date or "").endswith("-09-30")
    )
    # Some Q3 reports put consolidated and parent-company periods side by
    # side (合并, 合并, 公司, 公司). In that layout the first amount column is
    # the consolidated year-to-date value; column 3 is only correct for the
    # separate quarter/YTD layout without these group labels.
    consolidated_company_columns = (
        statement_type == "income_statement"
        and any(
            len(cells) == 5
            and not clean_cell_text(cells[0])
            and [normalize_statement_label(cell) for cell in cells[1:]] in (
                ["合并", "合并", "公司", "公司"],
                ["本集团", "本集团", "本银行", "本银行"],
                ["本集团", "本集团", "本行", "本行"],
            )
            for line in markdown.splitlines()
            if (cells := split_cells(line))
        )
    )
    lines = markdown.splitlines()

    for index, line in enumerate(lines):
        number = index + 1
        if not line.strip().startswith("|"):
            continue
        cells = split_cells(line)
        if len(cells) < 2:
            continue

        # 有些markdown仅 cells[0] 非空, name和value都挤在了这里
        if (statement_type in {"income_statement", "cash_flow_statement"} and len(cells) > 1
                and not any(clean_cell_text(cell) for cell in cells[1:])):
            packed_cell = cells[0].strip()
            if re.match(r"^项目\s*20\d{2}\s*年", packed_cell):
                # Some PDF-to-Markdown output collapses the header and each
                # data row into the first cell while leaving the other cells
                # empty. The first packed value is the current reporting
                # period; recognize the same layout in income and cash-flow
                # statements.
                amount_column = 1
                table_width = len(cells)
                continue
            packed_amount = re.compile(
                r"(?<!\S)(\(?[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)"
                r"(?:\.\d+)?\)?|[—–−-])(?=\s|$)"
            )
            matches = list(packed_amount.finditer(packed_cell))
            if matches and not packed_cell[matches[-1].end():].strip():
                value_matches = matches[-2:]
                label_part = packed_cell[:value_matches[0].start()].rstrip()
                if label_part:
                    packed_values = [match.group(1) for match in value_matches]
                    cells = [label_part, *packed_values]
                    amount_column = 1

        # Some statement Markdown starts at its first data row and has no
        # repeated ``项目`` header.  September income statements with five
        # columns still use the year-to-date column (index 3) in that layout.
        if (is_q3_report and len(cells) == 5
                and not consolidated_company_columns):
            amount_column = 3
        raw_label_name = clean_cell_text(cells[0])
        normalized_label_name = normalize_statement_label(cells[0])

        if normalized_label_name in SOURCE_INCOME_IGNORED_ROWS.get(pdf_hash, set()):
            continue

        blank_first_cell_header = (
            not normalized_label_name and len(cells) >= 4
            and re.search(r"附注|注释|行次|^注$", clean_cell_text(cells[1]))
            and any(re.search(r"20\d{2}|期末|期初|上年年末", clean_cell_text(cell))
                    for cell in cells[2:])
        )

        # A repeated 项目 caption can split a wrapped item name. Skip the
        # caption while keeping the fragment and its amounts for the next row.
        if normalized_label_name in ("项目", "科目") or blank_first_cell_header:
            if not (pending_label and normalized_label_name == "项目"):
                pending_label = ""
                pending_amount_cells = None
            table_width = len(cells)
            has_note_column = re.search(r"附注|注释|行次|^注$", clean_cell_text(cells[1]))
            has_blank_note_placeholder = (statement_type in {"income_statement", "cash_flow_statement"}
                                           and len(cells) == 4
                                           and not clean_cell_text(cells[1]))
            amount_column = (
                3 if (is_q3_report and len(cells) == 5
                      and not consolidated_company_columns) else
                2 if has_note_column or has_blank_note_placeholder else 1
            )
            continue

        # Preserve a pending wrapped label across the Markdown separator row.
        if not normalized_label_name or re.fullmatch(r"[：:\-]+", normalized_label_name):
            continue
        if pending_label:
            # A blank preceding row can be an independent disclosure rather
            # than a wrapped prefix. If this row already matches on its own,
            # keep it as a separate item instead of concatenating captions.
            standalone_item = resolver.find(normalized_label_name)
            if (standalone_item is None
                    and not resolver.chart.get_candidates(normalized_label_name, statement_type)):
                if (pending_amount_cells is not None
                        and not any(clean_cell_text(cell) for cell in cells[1:])):
                    cells = [cells[0], *pending_amount_cells]
                normalized_label_name = normalize_statement_label(pending_label + normalized_label_name)
                raw_label_name = pending_label + raw_label_name
            pending_label = ""
            pending_amount_cells = None

        if table_width is not None and len(cells) != table_width:
            # Retain strict table-width validation and its original row order.
            issues.append(
                f"Line {number}: expected {table_width} table columns, got {len(cells)}"
            )
            continue
        if not normalized_label_name or re.fullmatch(r"[：:\-]+", normalized_label_name):
            continue
        if (statement_type == "cash_flow_statement"
                and normalized_label_name.endswith(("产生的现金流量", "使用的现金流量"))
                and not any(clean_cell_text(cell) for cell in cells[1:])):
            # Normalization makes headings and net subtotals share a label.
            # Resolve empty headings without treating them as amounts.
            resolver.observe_sections(normalized_label_name)
            continue
        if (not any(normalize_statement_label(name) == normalized_label_name for name in item_chart_names)
                and _continues_after_project_header(lines, index, normalized_label_name, item_chart_names)):
            pending_label = raw_label_name
            pending_amount_cells = cells[1:]
            continue
        # Some Markdown extractors wrap a label after its first fragment but
        # leave the amount on that first row. Join it to a following empty
        # continuation row before exact caption matching, which could otherwise map a
        # short prefix to a different item (for example 归属于母公司所有).
        if (not any(normalize_statement_label(name) == normalized_label_name for name in item_chart_names)
                and any(clean_cell_text(cell) for cell in cells[1:])
                and _continues_in_next_row(lines, index, normalized_label_name, item_chart_names)):
            pending_label = raw_label_name
            pending_amount_cells = cells[1:]
            continue
        if resolver.should_skip(normalized_label_name):
            continue
        detected_pending_label = _detect_pending_label(
            raw_label_name, normalized_label_name, cells, statement_type, item_chart_names)
        if detected_pending_label is not None:
            pending_label = detected_pending_label
            continue
        yield StatementRow(number, normalized_label_name, raw_label_name, cells, amount_column)
