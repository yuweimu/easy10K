from dataclasses import dataclass
from pathlib import Path
import re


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

    def get(self, name: str) -> LineItem | None:
        """Match receipt wording rules, exact names, then truncated prefixes."""
        for item_id, pattern in CASH_RECEIPT_PATTERNS.items():
            if pattern.fullmatch(name):
                item = self._items_by_id.get(item_id)
                if item is not None:
                    return item
        item = self.items.get(name)
        if item is not None or len(name) < 8:
            return item
        return next((item for full_name, item in self.items.items()
                     if full_name.startswith(name)), None)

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

    def __contains__(self, name: str) -> bool:
        return self.get(name) is not None
