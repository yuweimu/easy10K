"""Resolve balance-sheet captions against the latest resolved ID path."""

from statement_item_matching import _find_statement_item
from statement_resolution_context import AccountingSections, ambiguity_message


class BalanceSheetItemResolver:
    def __init__(self, item_chart, *, pdf_hash=None):
        self.item_chart = item_chart
        self.pdf_hash = pdf_hash
        self.sections = AccountingSections(item_chart, "bs")
        self.last_ambiguity = None

    def update_sections(self, label):
        """Resolve headings through the same lookup as populated rows."""
        return self.resolve(label)

    def resolve(self, label):
        self.last_ambiguity = None
        ignored = self.item_chart.ignored_item(label, statement_type="balance_sheet")
        if ignored is not None:
            return ignored
        candidates = self.item_chart.get_candidates(label, "balance_sheet")
        if candidates:
            selected = self.sections.scope(list(candidates))
            item = selected[0] if len(selected) == 1 else None
            if item is None:
                self.last_ambiguity = ambiguity_message(label, selected, self.sections.stack)
        else:
            item, _, _ = _find_statement_item(
                label, self.item_chart, "balance_sheet", pdf_hash=self.pdf_hash,
            )
        if item is not None:
            self.sections.observe(item.item_id)
        return item
