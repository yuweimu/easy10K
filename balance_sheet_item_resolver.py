"""Resolve balance-sheet items whose meaning depends on nearby rows."""


from statement_item_matching import _find_statement_item
from statement_parsing import clean_cell_text
from statement_resolution_context import AccountingSections, ambiguity_message
from item_id_utils import item_id_section
from item_ids import (
    CURRENT_ASSETS_ID, RECEIVABLES_TOTAL_ID,
    RECEIVABLE_NOTES_ID, RECEIVABLE_ACCOUNTS_ID,
)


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
            self.sections.observe('bs.Equity')
            self.liability_section = None
        elif label.startswith(("流动负债", "非流动负债")):
            self.sections.observe('bs.Liability.01' if self.liability_section == "current" else 'bs.Liability.02')
        elif label.startswith(("流动资产", "非流动资产")):
            self.sections.observe('bs.Asset.01' if self.asset_section == "current" else 'bs.Asset.02')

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
                    and item.item_id == 'bs.Asset.02.17'):
                return item
            scoped = self.sections.scope(list(candidates))
            if (len(scoped) > 1 and CURRENT_ASSETS_ID in self.sections.stack
                    and RECEIVABLES_TOTAL_ID not in self.sections.stack):
                # Without an active combined receivables parent, these are
                # standalone current assets, not details of that absent row.
                standalone_id = {
                    "应收票据": RECEIVABLE_NOTES_ID,
                    "应收账款": RECEIVABLE_ACCOUNTS_ID,
                }.get(label)
                standalone = [candidate for candidate in scoped
                              if candidate.item_id == standalone_id]
                if standalone:
                    scoped = standalone
            item = scoped[0] if len(scoped) == 1 else None
            if item is None:
                self.last_ambiguity = ambiguity_message(label, candidates, self.sections.stack)
        if item is not None and item.item_id != "0":
            self.sections.observe(item.item_id, can_open=len(candidates) <= 1)
            if len(candidates) <= 1:
                prefix = item_id_section(item.item_id)
                if prefix in {"bs.Asset.01", "bs.Asset.02"}:
                    self.asset_section = "current" if prefix == "bs.Asset.01" else "noncurrent"
                elif prefix in {"bs.Liability.01", "bs.Liability.02"}:
                    self.liability_section = "current" if prefix == "bs.Liability.01" else "noncurrent"
            if label.startswith("流动资产") and "合计" in label:
                self.asset_section = "noncurrent"
                self.sections.observe('bs.Asset.02')
            elif label.startswith("流动负债") and "合计" in label:
                self.liability_section = "noncurrent"
                self.sections.observe('bs.Liability.02')
        return item
