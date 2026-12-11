"""Resolve balance-sheet items whose meaning depends on nearby rows."""


from statement_item_matching import _find_statement_item
from statement_parsing import clean_cell_text


class BalanceSheetItemResolver:
    """Apply row-sequence context to otherwise ambiguous balance-sheet items."""

    _EQUITY_DETAIL_IDS = {
        "优先股": 31100201,
        "其中:优先股": 31100201,
        "永续债": 31100202,
        "其中:永续债": 31100202,
    }
    _EQUITY_DETAIL_LABELS = frozenset(_EQUITY_DETAIL_IDS)

    def __init__(self, item_chart, *, pdf_hash=None):
        self.item_chart = item_chart
        self.pdf_hash = pdf_hash
        self._in_equity_instruments_section = False
        self.asset_section = "current"
        self.liability_section = None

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

    def resolve(self, label):
        """Return the contextually correct item and update row-sequence state."""
        label = clean_cell_text(label)
        item, _, _ = _find_statement_item(
            label, self.item_chart, "balance_sheet", pdf_hash=self.pdf_hash,
            asset_section=self.asset_section,
        )
        if label == "预计负债" and (item is None or item.item_id in {210146, 210221}):
            provision_item_id = {
                "current": 210146,
                "noncurrent": 210221,
            }.get(self.liability_section)
            if provision_item_id is not None:
                item = self.item_chart._items_by_id.get(provision_item_id, item)
        if label == "其他权益工具":
            self._in_equity_instruments_section = True
        elif self._in_equity_instruments_section:
            equity_detail_id = self._EQUITY_DETAIL_IDS.get(label)
            if equity_detail_id is not None:
                item = self.item_chart._items_by_id.get(equity_detail_id)
            else:
                self._in_equity_instruments_section = False
        elif (self.liability_section == "noncurrent"
              and label in self._EQUITY_DETAIL_LABELS):
            # The same labels identify bond details outside the equity-instruments section.
            bond_detail_id = 21020301 if "优先股" in label else 21020302
            item = self.item_chart._items_by_id.get(bond_detail_id)
        return item
