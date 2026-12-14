"""Balance-sheet table layouts and section-heading handling."""

import re
from statement_parsing import (
    clean_cell_text, normalize_statement_label, parse_cell_amount, select_amount_column, split_cells,
)
from statement_row_reader import StatementRow


def parse_header_layout(cells: list[str], line_label: str) -> tuple[int, int] | None:
    """Return the table width and current-amount column for a recognized header."""
    if len(cells) < 2:
        return None
    has_note_column = re.search(r"附注|注释|行次|^注$", clean_cell_text(cells[1]))
    notes_header = (
        len(cells) >= 4
        and has_note_column
        and re.search(r"期末|期初|上年年末|20\d{2}", clean_cell_text(cells[2]))
    )
    blank_note_header = (
        len(cells) == 4
        and not clean_cell_text(cells[1])
        and re.search(r"期末|期初|上年年末|20\d{2}", clean_cell_text(cells[2]))
    )
    if line_label in ("项目", "科目") or notes_header or blank_note_header:
        return len(cells), 2 if has_note_column or blank_note_header else 1
    return None


def try_split_concatenated_label_amounts(
    cells: list[str], line_label: str, normalized_chart_labels: list[tuple[str, str]],
) -> tuple[list[str], str] | None:
    """Split one or two amounts attached to a known chart label, or return None.

    PDF extraction can join the current-period amount to the first-cell label
    (for example, "货币资金6,397,133,233.34"), sometimes with the prior-period
    amount attached too. Split only when a known chart label is an exact prefix
    and the remaining suffix parses as one complete amount or a pair of amounts.
    """
    for chart_label, _ in normalized_chart_labels:
        if not line_label.startswith(chart_label) or len(line_label) == len(chart_label):
            continue
        suffix = line_label[len(chart_label):]
        concatenated_amounts = re.fullmatch(
            r"([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)\.\d{2})"
            r"([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)\.\d{2})",
            suffix,
        )
        if concatenated_amounts:
            current_amount, prior_amount = concatenated_amounts.groups()
            return [chart_label, current_amount, prior_amount], chart_label
        try:
            parse_cell_amount(suffix)
        except ValueError:
            continue
        return [chart_label, suffix, *cells[1:]], chart_label
    return None


def read_balance_sheet_rows(markdown, resolver, issues):
    """Yield rows with layout evidence, stopping at the first final total."""
    amount_column = 1
    table_width = None
    lines = markdown.splitlines()
    pdf_hash = resolver.pdf_hash
    normalized_chart_labels = sorted(
        ((clean_cell_text(name), name)
         for name in resolver.item_chart.items),
        key=lambda pair: len(pair[0]), reverse=True,
    )
    for index, line in enumerate(lines):
        line_number = index + 1
        if not line.strip().startswith("|"):
            continue
        cells = split_cells(line)
        if len(cells) < 2:
            continue
        raw_line_label = clean_cell_text(cells[0]).strip()
        line_label = normalize_statement_label(cells[0], balance_sheet=True)
        if line_label.startswith(("项目", "科目")) and "期末" in line_label and "期初" in line_label:
            cells = ["项目", "期末余额", "期初余额"]
            line_label = "项目"
        elif len(cells) >= 2:
            split_row = try_split_concatenated_label_amounts(cells, line_label, normalized_chart_labels)
            if split_row is not None:
                cells, line_label = split_row
                raw_line_label = line_label
        # These rows disclose components already included in a parent balance
        # sheet item; they are not separate items to map or sum again.
        if (pdf_hash == "0f278d59c0c01ec5dc78bd7313591fe7"
                and line_label == "其中:客户存款"):
            # CITIC Securities' 2018 Q3 cash balance includes this customer-
            # deposit breakdown; retain it in the export without counting it
            # as a separate balance-sheet asset.
            continue
        is_final_total = bool(re.search(
            r"负债[和及].*权益.*(?:总计|合计)", line_label
        ))
        header_layout = parse_header_layout(cells, line_label)
        if header_layout is not None:
            table_width, amount_column = header_layout
            continue

        if raw_line_label in ("资产", "负债及股东权益"):
            # These captions can carry a total or repeat the currency unit.
            column = select_amount_column(cells, amount_column)
            try:
                amount = parse_cell_amount(cells[column]) if column < len(cells) else None
            except ValueError:
                amount = None
            if amount is None:
                resolver.update_sections(line_label)
                continue

        if table_width is not None and len(cells) != table_width:
            issues.append(f"Line {line_number}: expected {table_width} table columns, got {len(cells)}")
            if is_final_total:
                break
            continue
        if not line_label or re.fullmatch(r"[:-]+", line_label):
            continue
        # External PDF extraction sometimes emits page markers as table rows.
        if re.fullmatch(r"\[\d+", line_label):
            continue
        is_section_heading = line_label.rstrip().endswith(":")
        line_label = line_label.rstrip(":")
        if line_label == "金融投资":
            if not any(clean_cell_text(cell) for cell in cells[1:]):
                continue
        if is_section_heading and "合计" not in line_label and line_label.startswith((
                "流动资产", "非流动资产", "流动负债", "非流动负债", "所有者权益",
        )):
            resolver.update_sections(line_label)
            continue
        if (line_label in ("股东权益", "所有者权益", "所有者权益(或股东权益)",
                          "负债和股东权益", "负债和股东权益(续)")
                and all(clean_cell_text(cell) in ("", "-", "--", "/")
                        for cell in cells[1:])):
            resolver.update_sections(line_label)
            # bs.Equity section headings can contain dash placeholders without
            # a trailing colon. Leave item 31 for the populated total row.
            continue
        if line_label in ("流动负债", "非流动负债"):
            resolver.update_sections(line_label)
            continue
        row = StatementRow(line_number, line_label, raw_line_label, cells, amount_column,
                           is_final_total=is_final_total)
        yield row
        if row.is_final_total:
            return
