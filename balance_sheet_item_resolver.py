"""Resolve balance-sheet items whose meaning depends on nearby rows."""


from statement_item_matching import _find_statement_item
from statement_parsing import clean_cell_text
from statement_resolution_context import AccountingSections, ambiguity_message


class BalanceSheetItemResolver:
    """Apply row-sequence context to otherwise ambiguous balance-sheet items."""

    def __init__(self, item_chart, *, pdf_hash=None):
        self.item_chart = item_chart
        self.pdf_hash = pdf_hash
        self.asset_section = None
        self.liability_section = None
        self.sections = AccountingSections(item_chart)
        self.last_ambiguity = None

    def update_sections(self, label):
        """Track the active asset and liability sections as rows are read."""
        if label.startswith("流动资产") and "合计" not in label:
            self.asset_section = "current"
        elif label.startswith("非流动资产") and "合计" not in label:
            self.asset_section = "noncurrent"
        elif label.startswith("流动资产") and "合计" in label:
            # A current-assets subtotal also separates current from non-current rows.
            self.asset_section = "noncurrent"

        if label.startswith("流动负债") and "合计" not in label:
            self.liability_section = "current"
        elif label.startswith("非流动负债") and "合计" not in label:
            self.liability_section = "noncurrent"
        elif label.startswith("流动负债") and "合计" in label:
            self.liability_section = "noncurrent"
        if label.startswith(("所有者权益", "股东权益")):
            self.sections.observe(31)
            self.liability_section = None
        elif label.startswith(("流动负债", "非流动负债")):
            self.sections.observe(2101 if self.liability_section == "current" else 2102)
        elif label.startswith(("流动资产", "非流动资产")):
            self.sections.observe(1101 if self.asset_section == "current" else 1102)

    def resolve(self, label):
        """Return the contextually correct item and update row-sequence state."""
        label = clean_cell_text(label)
        self.last_ambiguity = None
        item, _, _ = _find_statement_item(
            label, self.item_chart, "balance_sheet", pdf_hash=self.pdf_hash,
            asset_section=self.asset_section,
        )
        candidates = self.item_chart.get_candidates(label, "balance_sheet")
        if len(candidates) > 1:
            # This source-classification rule predates the candidate resolver:
            # noncurrent FVTPL assets have their own explicit chart item.
            if (self.asset_section == "noncurrent" and item is not None
                    and item.item_id == 110217):
                return item
            scoped = self.sections.scope(list(candidates))
            item = scoped[0] if len(scoped) == 1 else None
            if item is None:
                self.last_ambiguity = ambiguity_message(label, candidates, self.sections.stack)
        if item is not None and item.item_id > 0:
            self.sections.observe(item.item_id, can_open=len(candidates) <= 1)
            if len(candidates) <= 1:
                prefix = str(item.item_id)[:4]
                if prefix in {"1101", "1102"}:
                    self.asset_section = "current" if prefix == "1101" else "noncurrent"
                elif prefix in {"2101", "2102"}:
                    self.liability_section = "current" if prefix == "2101" else "noncurrent"
            if label.startswith("流动资产") and "合计" in label:
                self.asset_section = "noncurrent"
                self.sections.observe(1102)
            elif label.startswith("流动负债") and "合计" in label:
                self.liability_section = "noncurrent"
                self.sections.observe(2102)
        return item
