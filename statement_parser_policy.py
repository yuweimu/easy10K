"""Statement-family policies for the shared parsing loop."""

import re
from statement_parsing import clean_cell_text, normalize_statement_label, parse_cell_amount, select_amount_column
from statement_item_resolver import StatementItemResolver
from statement_accumulator import StatementAccumulator, BalanceSheetAccumulator
from statement_row_reader import read_statement_rows, _statement_amount_text
from balance_sheet_item_resolver import BalanceSheetItemResolver
from balance_sheet_row_reader import read_balance_sheet_rows
from item_id_utils import item_id_child, item_id_family, item_id_parent


SKIP_ROW = object()


class IncomeCashFlowParsingPolicy:
    """Income/cash-flow matching, amount exceptions, and additive duplicate rules."""

    missing_amount_description = "current amount"

    def __init__(self, state, chart, statement_type, *, pdf_hash=None, stock_code=None):
        self.state = state
        self.chart = chart
        self.statement_type = statement_type
        self.pdf_hash = pdf_hash
        self.resolver = StatementItemResolver(chart, statement_type, pdf_hash=pdf_hash, stock_code=stock_code)
        self.accumulator = StatementAccumulator(state, statement_type, pdf_hash=pdf_hash, chart=chart)
        self.previous_label = self.previous_full_name = ""

    def rows(self, markdown, reporting_date): # TODO: 为何需要reporting_date参数？
        return read_statement_rows(markdown, self.resolver, self.state.issues, reporting_date)

    def resolve_item_id(self, row):
        item_id = self.resolver.resolve_item_id(row.label)
        if self.resolver.last_ambiguity:
            self.state.issues.append(f"Line {row.line}: {self.resolver.last_ambiguity}")
        if item_id is not None:
            self.previous_label = row.label
            self.previous_full_name = normalize_statement_label(self.chart._items_by_id[item_id].name)
        return item_id

    def handle_unmapped(self, row):
        normalized_label_name, cells = row.label, row.cells
        number, amount_column = row.line, row.amount_column
        continuation = (self.previous_full_name.startswith(self.previous_label + normalized_label_name)
                        and not any(clean_cell_text(cell) for cell in cells[1:]))
        suffix = len(normalized_label_name) >= 3 and any(len(name) >= 16 and len(name) > len(normalized_label_name) and name.endswith(normalized_label_name) for name in self.resolver.names)
        if not continuation and not suffix:
            column = select_amount_column(cells, amount_column)
            amount_text = clean_cell_text(cells[column]) if len(cells) > column else ""
            if not amount_text:
                return
            try:
                amount = parse_cell_amount(amount_text)
            except ValueError:
                amount = None
                amount_is_valid = False
            else:
                amount_is_valid = True
            if amount_is_valid and (amount is None or amount == 0):
                return
            self.state.unmapped_rows.append({"line": number, "label": normalized_label_name})
        return

    def read_amount(self, row, item_id, column):
        cells, normalized_label_name = row.cells, row.label
        statement_type, pdf_hash = self.statement_type, self.pdf_hash
        current_amount_text = _statement_amount_text(cells, column, normalized_label_name, statement_type)
        if (item_id == 'is.OCI.01.03.03'
                and normalized_label_name in {"可供出售金融资产公允价值变动损益",
                              "可供出售金融资产公允价值变动"}
                and clean_cell_text(current_amount_text) in {"不适用", "不适用。"}):
            # This legacy OCI row can coexist with the current-schema
            # "其他债权投资公允价值变动" row, both of which map to 57010303.
            # When the legacy row is explicitly not applicable, it must not
            # override or conflict with the current-schema amount.
            return SKIP_ROW
        if (item_id == 'is.OCI.01.03.05'
                and pdf_hash in {"a46ca96e6e0d9da29bb63307a1d502bc",
                                 "de6c601a996aa46079fb9deb8596c572",
                                 "bc1f07a260e88050a555931b2f3bd621"}
                and clean_cell_text(current_amount_text) in {"不适用", "不适用。"}):
            # The source repeats a reclassification row for the legacy
            # comparative presentation; retain it in Markdown but do not
            # treat its non-applicable current-period cell as a duplicate zero.
            return SKIP_ROW
        if (item_id == 'is.TotalCosts.27' and pdf_hash == "bc1f07a260e88050a555931b2f3bd621"
                and normalized_label_name == "资产减值损失"
                and clean_cell_text(current_amount_text) in {"不适用", "不适用。"}):
            # The 2023 comparative uses the former aggregate impairment row;
            # the 2024 value is disclosed on the separate other-asset row.
            return SKIP_ROW
        try:
            amount = parse_cell_amount(current_amount_text)
        except ValueError:
            if item_id in ('is.EPS.01', 'is.EPS.03') and clean_cell_text(cells[column]) in {"不适用", "不适用。"}:
                amount = None
            else:
                raise
        if (pdf_hash == "1dc200f30e090a018619fb0c03157edb"
                and item_id == 'cf.operating.Inflow.29'
                and normalized_label_name == "存放同业及其他金融机构款项净额"
                and amount == 0
                and not self.resolver.in_operating_cash_outflows):
            # The inflow-section dash is a zero comparative placeholder for
            # a net-decrease item that has a nonzero reserve-deposit amount.
            return SKIP_ROW
        return amount

    def accumulate(self, row, item_id, amount):
        added = self.accumulator.add(
            item_id, amount, row.label, row.original_label,
            in_financing_cash_flow_section=self.resolver.in_financing_cash_flow_section,
        )
        if self.statement_type == "cash_flow_statement" and amount is not None:
            # A populated inflow subtotal closes that block. The next row
            # can be an ambiguous first outflow without a separate heading.
            if item_id in {'cf.operating.Inflow', 'cf.investing.Inflow', 'cf.financing.Inflow'}:
                self.resolver.sections.observe(item_id_child(item_id_parent(item_id), "02"))
            elif item_id in {'cf.operating.Outflow', 'cf.investing.Outflow', 'cf.financing.Outflow'}:
                self.resolver.sections.observe(item_id_family(item_id))
        return added


class BalanceSheetParsingPolicy:
    """Balance-sheet lookup, unknown-row reporting, and nonadditive duplicates."""

    missing_amount_description = "first amount column"

    def __init__(self, state, chart, statement_type, *, pdf_hash=None, stock_code=None):
        self.state = state
        self.chart = chart
        self.resolver = BalanceSheetItemResolver(chart, pdf_hash=pdf_hash)
        self.accumulator = BalanceSheetAccumulator(state, chart)
        self.long_names = [clean_cell_text(name)
                           for name in chart.items if len(clean_cell_text(name)) >= 16]
        self.unmatched = False

    def rows(self, markdown, reporting_date):
        return read_balance_sheet_rows(markdown, self.resolver, self.state.issues)

    def resolve_item_id(self, row):
        item = self.resolver.resolve(row.label)
        if self.resolver.last_ambiguity:
            self.state.issues.append(f"Line {row.line}: {self.resolver.last_ambiguity}")
        self.unmatched = item is None
        return item.item_id if item is not None and item.item_id not in (0, '0', '99.00.00.01') else None

    def handle_unmapped(self, row):
        label = row.label
        continue_if_total = re.search(r"负债[和及].*权益.*(?:总计|合计)", label)
        truncated_suffix = len(label) >= 3 and any(
            len(name) > len(label) and name.endswith(label) for name in self.long_names)
        explicitly_skipped = self.chart.item_ids.get(label) == "0"
        if self.unmatched and not explicitly_skipped and not continue_if_total and not truncated_suffix:
            self.state.unmapped_rows.append({"line": row.line, "label": label})

    def read_amount(self, row, item_id, column):
        return parse_cell_amount(row.cells[column])

    def accumulate(self, row, item_id, amount):
        return self.accumulator.add(item_id, amount, row.label, row.original_label)
