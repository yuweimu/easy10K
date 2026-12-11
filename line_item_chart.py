from dataclasses import dataclass
from pathlib import Path
import re
from statement_parsing import clean_cell_text, normalize_statement_label

from item_ids import (
    ASSETS_ID, CASH_FLOW_NET_PARENTS, CLOSING_CASH_ID, EQUITY_ID,
    OPERATING_REVENUE_ID, PER_SHARE_ITEMS_ID,
)


CASH_RECEIPT_PATTERNS = {
    820111: re.compile(
        r"处置(?:联营及合营|合营或联营|联营|合营)(?:企业)?收到的现金(?:净额)?"
    ),
    820107: re.compile(
        r"(?:购买|取得|处置)(?!联营|合营).{0,10}(?:单位|企业|公司)收到的现金(?:净额)?"
    ),
    830104: re.compile(r"发行.{0,10}收到的现金(?:净额)?"),
}


@dataclass(frozen=True)
class LineItem:
    name: str
    item_id: int
    english_name: str


class LineItemChart:
    def __init__(
        self,
        source_path: str | Path | None = None,
    ) -> None:
        if source_path is None:
            source_path = Path(__file__).with_name(
                "line-item-chart.txt"
            )

        self.items: dict[str, LineItem] = {}
        self.item_ids: dict[str, int] = {}
        self._items_by_id: dict[int, LineItem] = {}
        self._alias_item_ids: dict[str, list[int]] = {}
        self._candidate_indexes: dict[str, dict[str, list[int]]] = {}
        self._load(Path(source_path))

    def _load(self, source_path: Path) -> None:
        if not source_path.is_file():
            raise FileNotFoundError(
                f"Financial statement line-item file not found: {source_path}"
            )

        with source_path.open(encoding="utf-8") as source:
            for line_number, raw_line in enumerate(source, start=1):
                if not raw_line.strip():
                    continue

                content = raw_line.rstrip("\r\n")
                # The chart file may include a Markdown statement sample after
                # the definitions. Only the pipe-delimited chart records before
                # that sample belong to the line-item chart.
                if content.startswith("# ") and "|" not in content:
                    break
                fields = content.split("|")
                if len(fields) != 3:
                    raise ValueError(
                        f"Invalid line-item definition at {source_path}:"
                        f"{line_number}: {raw_line.rstrip()!r}"
                    )

                item_id_text, name, english_name = (
                    field.strip() for field in fields[0:3]
                )
                if not item_id_text or not name or not english_name:
                    raise ValueError(
                        f"Invalid line-item definition at {source_path}:"
                        f"{line_number}: {raw_line.rstrip()!r}"
                    )
                try:
                    item_id = int(item_id_text)
                except ValueError:
                    raise ValueError(
                        f"Invalid line-item definition at {source_path}:"
                        f"{line_number}: {raw_line.rstrip()!r}"
                    ) from None
                if item_id > 0:
                    alias_ids = self._alias_item_ids.setdefault(name, [])
                    if item_id not in alias_ids:
                        alias_ids.append(item_id)
                existing = self.items.get(name)
                if existing is not None:
                    if item_id > 0 and item_id not in self._items_by_id:
                        self._items_by_id[item_id] = LineItem(name, item_id, english_name)
                    # The same Chinese label can identify different items in
                    # different statement contexts. Preserve both IDs; callers
                    # with context can select from _items_by_id explicitly.
                    self.items[name] = self._items_by_id.get(item_id, existing)
                    self.item_ids[name] = item_id
                    continue
                if item_id == 0:
                    # Resolve ignored labels and their truncated prefixes to ID 0.
                    self.items[name] = LineItem(name, item_id, english_name)
                    self.item_ids[name] = item_id
                elif item_id > 0:
                    item = self._items_by_id.get(item_id)
                    if item is None:
                        item = LineItem(name, item_id, english_name)
                        self._items_by_id[item_id] = item
                    self.items[name] = item
                    self.item_ids[name] = item_id

    def get_candidates(self, name: str, statement: str) -> tuple[LineItem, ...]:
        """Return every exact normalized-caption match in this chart's statement family."""
        ranges = {"balance_sheet": (11, 31), "income_statement": (41, 59),
                  "cash_flow_statement": (81, 87)}
        if statement not in ranges:
            return ()
        if statement not in self._candidate_indexes:
            start, end = ranges[statement]
            index: dict[str, list[int]] = {}
            for alias, item_ids in self._alias_item_ids.items():
                normalized = normalize_statement_label(alias, balance_sheet=statement == "balance_sheet")
                candidates = index.setdefault(normalized, [])
                for item_id in item_ids:
                    if start <= int(str(item_id)[:2]) <= end and item_id not in candidates:
                        candidates.append(item_id)
            self._candidate_indexes[statement] = index
        normalized = normalize_statement_label(name, balance_sheet=statement == "balance_sheet")
        return tuple(self._items_by_id[item_id]
                     for item_id in self._candidate_indexes[statement].get(normalized, ()))

    def get(self, name: str) -> LineItem | None:
        """Match receipt wording rules, exact names, then truncated prefixes."""
        for item_id, pattern in CASH_RECEIPT_PATTERNS.items():
            if pattern.fullmatch(name):
                item = self._items_by_id.get(item_id)
                if item is not None:
                    return item
        item = self.items.get(name)
        if item is None:
            normalized_name = clean_cell_text(name)
            item = next((item for full_name, item in self.items.items()
                         if clean_cell_text(full_name) == normalized_name), None)
        if item is not None or len(name) < 8:
            return item
        return next((item for full_name, item in self.items.items()
                     if clean_cell_text(full_name).startswith(normalized_name)), None)

    def __getitem__(self, name: str) -> LineItem:
        item = self.get(name)
        if item is None:
            raise KeyError(name)
        return item

    def get_item_id(self, name: str) -> int:
        item = self.get(name)
        if item is None:
            raise KeyError(f"Unknown financial statement line item: {name!r}") from None
        return item.item_id

    def item_names(
        self, statement: str, *, canonical_names_first: bool = False,
    ) -> dict[str, LineItem]:
        """Return ordered aliases and canonical names for a statement family."""
        if statement == "balance_sheet" or "资产负债表" in statement:
            statement = "balance_sheet"
            start = int(str(ASSETS_ID)[:2])
            end = int(str(EQUITY_ID)[:2])
        elif statement == "income_statement" or "利润表" in statement:
            statement = "income_statement"
            start = int(str(OPERATING_REVENUE_ID)[:2])
            end = int(str(PER_SHARE_ITEMS_ID)[:2])
        elif statement == "cash_flow_statement" or "现金流量表" in statement:
            statement = "cash_flow_statement"
            start = int(str(CASH_FLOW_NET_PARENTS[0])[:2])
            end = int(str(CLOSING_CASH_ID)[:2])
        else:
            return {}

        canonical_items = [
            item for item in self._items_by_id.values()
            if start <= int(str(item.item_id)[:2]) <= end
        ]
        alias_items = [
            (name, item) for name, item in self.items.items()
            if start <= int(str(item.item_id)[:2]) <= end
        ]
        entries = (
            [(item.name, item) for item in canonical_items] + alias_items
            if canonical_names_first
            else alias_items + [(item.name, item) for item in canonical_items]
        )
        names = {}
        for name, item in entries:
            names.setdefault(name, item)
        if statement == "balance_sheet":
            totals = {
                name: item for name, item in self.items.items()
                if item.item_id == 0
                and re.fullmatch(r"负债[和及].*权益.*(?:总计|合计)", name)
            }
            for name, item in totals.items():
                names.setdefault(name, item)
        return names

    def __contains__(self, name: str) -> bool:
        return self.get(name) is not None
