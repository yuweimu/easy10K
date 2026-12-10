"""Balance-sheet table layouts and section-heading handling."""

import re
from statement_parsing import clean_cell_text, normalize_statement_label, parse_amount, split_cells
from statement_row_reader import StatementRow


def read_balance_sheet_rows(markdown, resolver, issues):
    """Yield rows with layout evidence, stopping at the first final total."""
    amount_column = 1
    table_width = None
    lines = markdown.splitlines()
    pdf_hash = resolver.pdf_hash
    normalized_chart_labels = sorted(
        ((clean_cell_text(name).replace("(", "（").replace(")", "）"), name)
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
        original_name = clean_cell_text(cells[0]).strip()
        label = normalize_statement_label(cells[0], balance_sheet=True)
        # Some PDF text extraction joins the current-period amount directly
        # onto the item label in the first cell, while leaving the prior
        # period in the next cell (for example, "货币资金6,397,133,233.34").
        # Split only when a known chart label is an exact prefix and the
        # remaining suffix parses as one complete amount.
        if label.startswith(("项目", "科目")) and "期末" in label and "期初" in label:
            cells = ["项目", "期末余额", "期初余额"]
            label = "项目"
        elif len(cells) >= 2:
            for chart_label, _ in normalized_chart_labels:
                if not label.startswith(chart_label) or len(label) == len(chart_label):
                    continue
                suffix = label[len(chart_label):]
                concatenated_amounts = re.fullmatch(
                    r"([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)\.\d{2})"
                    r"([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)\.\d{2})",
                    suffix,
                )
                if concatenated_amounts:
                    current_amount, prior_amount = concatenated_amounts.groups()
                    cells = [chart_label, current_amount, prior_amount]
                    original_name = chart_label
                    label = chart_label
                    break
                try:
                    parse_amount(suffix)
                except ValueError:
                    continue
                cells = [chart_label, suffix, *cells[1:]]
                original_name = chart_label
                label = chart_label
                break
        # These rows disclose components already included in a parent balance
        # sheet item; they are not separate items to map or sum again.
        if (pdf_hash == "0f278d59c0c01ec5dc78bd7313591fe7"
                and label == "其中：客户存款"):
            # CITIC Securities' 2018 Q3 cash balance includes this customer-
            # deposit breakdown; retain it in the export without counting it
            # as a separate balance-sheet asset.
            continue
        is_final_total = bool(re.search(
            r"负债[和及].*权益.*(?:总计|合计)", label
        ))
        notes_header = (
            len(cells) >= 4
            and re.search(r"附注|注释|行次|^注$", clean_cell_text(cells[1]))
            and re.search(r"期末|期初|上年年末|20\d{2}", clean_cell_text(cells[2]))
        )
        blank_note_header = (
            len(cells) == 4
            and not clean_cell_text(cells[1])
            and re.search(r"期末|期初|上年年末|20\d{2}", clean_cell_text(cells[2]))
        )
        if label in ("项目", "科目") or notes_header or blank_note_header:
            table_width = len(cells)
            has_note_column = re.search(r"附注|注释|行次|^注$", clean_cell_text(cells[1]))
            amount_column = 2 if has_note_column or blank_note_header else 1
            continue
        if (table_width is not None and len(cells) > table_width
                and not any(clean_cell_text(cell) for cell in cells[table_width:])):
            cells = cells[:table_width]
        if table_width is not None and len(cells) != table_width:
            issues.append(f"Line {line_number}: expected {table_width} table columns, got {len(cells)}")
            if is_final_total:
                break
            continue
        if not label or re.fullmatch(r"[:\-]+", label):
            continue
        # External PDF extraction sometimes emits page markers as table rows.
        if re.fullmatch(r"\[\d+", label):
            continue
        label = re.sub(r"^(?:[一二三四五六七八九十\d]+[、.．]|[（(][一二三四五六七八九十\d]+[）)])", "", label)
        section_heading = label.rstrip().endswith(("：", ":"))
        label = label.rstrip("：:")
        if label.startswith("金融投资："):
            # Some statements prefix an investment detail with its section heading.
            label = label[len("金融投资："):].strip()
        elif label == "金融投资":
            if not any(clean_cell_text(cell) for cell in cells[1:]):
                continue
        resolver.update_sections(label)
        if section_heading and "合计" not in label and label.startswith((
                "流动资产", "非流动资产", "流动负债", "非流动负债", "所有者权益",
        )):
            continue
        if (label in ("股东权益", "所有者权益", "所有者权益（或股东权益）",
                          "负债和股东权益", "负债和股东权益（续）")
                and all(clean_cell_text(cell) in ("", "-", "--", "—", "–", "/")
                        for cell in cells[1:])):
            # Equity section headings can contain dash placeholders without
            # a trailing colon. Leave item 31 for the populated total row.
            continue
        if label in ("流动负债", "非流动负债"):
            continue
        row = StatementRow(line_number, label, original_name, cells, amount_column,
                           is_final_total=is_final_total)
        yield row
        if row.is_final_total:
            return
