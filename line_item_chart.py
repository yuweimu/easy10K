from dataclasses import dataclass
from pathlib import Path
import re
from statement_parsing import normalize_statement_label
from item_id_utils import canonical_item_id, item_id_family



CASH_RECEIPT_PATTERNS = {
    'cf.investing.Inflow.11': re.compile(
        r"处置(?:联营及合营|合营或联营|联营|合营)(?:企业)?收到的现金(?:净额)?"
    ),
    'cf.investing.Inflow.07': re.compile(
        r"(?:购买|取得|处置)(?!联营|合营).{0,10}(?:单位|企业|公司)收到的现金(?:净额)?"
    ),
    'cf.financing.Inflow.ShareIssuanceProceeds': re.compile(r"发行.{0,10}收到的现金(?:净额)?"),
}


@dataclass(frozen=True)
class LineItem:
    name: str
    item_id: str


class LineItemChart:
    def __init__(
        self,
        source_path: str | Path | None = None,
        *,
        fallback: "LineItemChart | None" = None,
    ) -> None:
        if source_path is None:
            source_path = Path(__file__).with_name(
                "line-item-chart.txt"
            )

        self.items: dict[str, LineItem] = {}
        self.item_ids: dict[str, str] = {}
        self._items_by_id: dict[str, LineItem] = {}
        self._alias_item_ids: dict[str, list[str]] = {}
        self._candidate_indexes: dict[str, dict[str, list[str]]] = {}
        self.source_path = Path(source_path)
        self._load(self.source_path)
        self._fallback = fallback
        self._primary_items_by_id = self._items_by_id
        if fallback is not None:
            # Downstream validation and serialization need names for matched IDs.
            self._items_by_id = self._items_by_id.copy()
            for item_id, item in fallback._items_by_id.items():
                self._items_by_id.setdefault(item_id, item)

    def defines_item(self, item_id: str) -> bool:
        """Check whether the primary chart defines an ID, not just the fallback."""
        return item_id in self._primary_items_by_id

    def _load(self, source_path: Path) -> None:
        if not source_path.is_file():
            raise FileNotFoundError(
                f"Financial statement line-item file not found: {source_path}"
            )

        with source_path.open(encoding="utf-8") as source:
            for line_number, raw_line in enumerate(source, start=1):
                content = raw_line.partition("#")[0].rstrip()
                if not content.strip():
                    continue

                fields = content.split("|")
                if len(fields) != 2:
                    raise ValueError(
                        f"Invalid line-item definition at {source_path}:"
                        f"{line_number}: {raw_line.rstrip()!r}"
                    )

                item_id_text, name = (
                    field.strip() for field in fields
                )
                if not item_id_text or not name:
                    raise ValueError(
                        f"Invalid line-item definition at {source_path}:"
                        f"{line_number}: {raw_line.rstrip()!r}"
                    )
                try:
                    item_id = canonical_item_id(item_id_text)
                except ValueError as exc:
                    raise ValueError(
                        f"Invalid line-item definition at {source_path}:"
                        f"{line_number}: {raw_line.rstrip()!r}"
                    ) from exc
                if item_id != "0":
                    alias_ids = self._alias_item_ids.setdefault(name, [])
                    if item_id not in alias_ids:
                        alias_ids.append(item_id)
                existing = self.items.get(name)
                if existing is not None:
                    if item_id != "0" and item_id not in self._items_by_id:
                        self._items_by_id[item_id] = LineItem(name, item_id)
                    # The same Chinese label can identify different items in
                    # different statement contexts. Preserve both IDs; callers
                    # with context can select from _items_by_id explicitly.
                    self.items[name] = self._items_by_id.get(item_id, existing)
                    self.item_ids[name] = item_id
                    continue
                if item_id == "0":
                    # Resolve explicitly ignored labels to ID 0.
                    self.items[name] = LineItem(name, item_id)
                    self.item_ids[name] = item_id
                else:
                    item = self._items_by_id.get(item_id)
                    if item is None:
                        item = LineItem(name, item_id)
                        self._items_by_id[item_id] = item
                    self.items[name] = item
                    self.item_ids[name] = item_id

    def get_candidates(self, name: str, statement: str) -> tuple[LineItem, ...]:
        """Return exact candidates from the first chart matching this family."""
        if self._ignored_item(name, statement_type=statement) is not None:
            return ()
        candidates = self._get_candidates(name, statement)
        if candidates or self._fallback is None:
            return candidates
        return tuple(self._items_by_id[item.item_id]
                     for item in self._fallback.get_candidates(name, statement))

    def _get_candidates(self, name: str, statement: str) -> tuple[LineItem, ...]:
        def matching_key(label):
            return normalize_statement_label(
                label, balance_sheet=statement == "balance_sheet",
            )

        ranges = {"balance_sheet": None, "income_statement": None,
                  "cash_flow_statement": None}
        if statement not in ranges:
            return ()
        if statement not in self._candidate_indexes:
            start, end = ranges[statement] or ("", "")
            index: dict[str, list[str]] = {}
            for alias, item_ids in self._alias_item_ids.items():
                normalized = matching_key(alias)
                candidates = index.setdefault(normalized, [])
                for item_id in item_ids:
                    family = item_id_family(item_id)
                    if statement == "balance_sheet":
                        in_family = family.startswith("bs.")
                    elif statement == "cash_flow_statement":
                        in_family = family in {
                            "cf.operating", "cf.investing", "cf.financing",
                            "cf.ExchangeRateOnCashEquivalents", "cf.CashEquivalentsNetIncrease",
                            "cf.BeginingCashEquivalents", "cf.EndingCashEquivalents",
                        }
                    else:
                        in_family = self._is_income_family(family)
                    if in_family and item_id not in candidates:
                        candidates.append(item_id)
            self._candidate_indexes[statement] = index
        normalized = matching_key(name)
        return tuple(self._items_by_id[item_id]
                     for item_id in self._candidate_indexes[statement].get(normalized, ()))

    def get(self, name: str, *, statement_type: str | None = None) -> LineItem | None:
        """Return a unique exact normalized match; never guess from a prefix.

        Statement-aware callers must supply their family. Duplicate captions
        are left to the context resolver instead of choosing by file order.
        """
        if statement_type is not None:
            candidates = self.get_candidates(name, statement_type)
            if candidates:
                return candidates[0] if len(candidates) == 1 else None
            if statement_type != "balance_sheet":
                return None
        else:
            ids = self._matching_ids(name)
            if ids:
                return self._items_by_id[next(iter(ids))] if len(ids) == 1 else None
            if self._fallback is not None and self._ignored_item(name) is None:
                item = self._fallback.get(name)
                if item is not None:
                    return self._items_by_id.get(item.item_id, item)

        return self.ignored_item(name, statement_type=statement_type)

    def ignored_item(self, name: str, *, statement_type: str | None = None) -> LineItem | None:
        """Look up explicit ID-0 rules using the same normalization as the chart."""
        item = self._ignored_item(name, statement_type=statement_type)
        if item is not None or self._fallback is None:
            return item
        item = self._fallback.ignored_item(name, statement_type=statement_type)
        if item is None:
            return None
        primary_matches = (self._matching_ids(name) if statement_type is None
                           else self._get_candidates(name, statement_type))
        return None if primary_matches else item

    def _matching_ids(self, name: str) -> set[str]:
        normalized_name = normalize_statement_label(name)
        return {item_id for alias, item_ids in self._alias_item_ids.items()
                if normalize_statement_label(alias) == normalized_name for item_id in item_ids}

    def _ignored_item(self, name: str, *, statement_type: str | None = None) -> LineItem | None:
        balance_sheet = statement_type == "balance_sheet"
        normalized_name = normalize_statement_label(name, balance_sheet=balance_sheet)
        return next((item for alias, item in self.items.items()
                     if item.item_id == "0"
                     and normalize_statement_label(alias, balance_sheet=balance_sheet) == normalized_name), None)

    @staticmethod
    def _is_income_family(family: str) -> bool:
        # Families have already been validated by item_id_family().
        return family.startswith("is.")

    def __getitem__(self, name: str) -> LineItem:
        item = self.get(name)
        if item is None:
            raise KeyError(name)
        return item

    def get_item_id(self, name: str) -> str:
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
            start = end = ""
        elif statement == "income_statement" or "利润表" in statement:
            statement = "income_statement"
            start, end = "is.TotalCosts", item_id_family('is.EPS')
        elif statement == "cash_flow_statement" or "现金流量表" in statement:
            statement = "cash_flow_statement"
            start = item_id_family('cf.operating')
            end = item_id_family('cf.EndingCashEquivalents')
        else:
            return {}

        def belongs_to_statement(item_id: str) -> bool:
            family = item_id_family(item_id)
            if statement == "balance_sheet":
                return family.startswith("bs.")
            if statement == "income_statement":
                return self._is_income_family(family)
            return family in {
                "cf.operating", "cf.investing", "cf.financing",
                "cf.ExchangeRateOnCashEquivalents", "cf.CashEquivalentsNetIncrease",
                "cf.BeginingCashEquivalents", "cf.EndingCashEquivalents",
            }

        canonical_items = [
            item for item in self._primary_items_by_id.values()
            if belongs_to_statement(item.item_id)
        ]
        alias_items = [
            (name, item) for name, item in self.items.items()
            if belongs_to_statement(item.item_id)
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
                if item.item_id == "0"
                and re.fullmatch(r"负债[和及].*权益.*(?:总计|合计)", name)
            }
            for name, item in totals.items():
                names.setdefault(name, item)
        return names

    def __contains__(self, name: str) -> bool:
        return self.get(name) is not None
