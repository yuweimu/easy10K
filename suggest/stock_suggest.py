"""Search the checked-in stock snapshot without querying the database."""

from dataclasses import dataclass
from functools import lru_cache
from itertools import islice
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent


def normalize(text: str) -> str:
    return re.sub(r"\s+", "", text).upper()


class PinyinTranslator:
    def __init__(self, path: str | Path = ROOT / "pinyin_dict.txt") -> None:
        self.dictionary: dict[str, tuple[str, ...]] = {}
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            fields = line.split()
            if len(fields) > 1:
                self.dictionary[fields[0]] = tuple(fields[1:])

    @lru_cache(maxsize=8192)
    def translate(self, text: str, initials: bool = False) -> tuple[str, ...]:
        results = [""]
        for char in normalize(text):
            choices = self.dictionary.get(char, (char,))
            if initials:
                choices = tuple(sorted({word[0] for word in choices if word}))
            results = list(islice(
                (prefix + suffix for suffix in choices for prefix in results), 256
            ))
        return tuple(results)


@dataclass(frozen=True)
class Stock:
    code: str
    name: str
    stage: str
    pinyin: tuple[str, ...]
    initials: tuple[str, ...]

    @property
    def market(self) -> str:
        if self.code.startswith(("6", "9")):
            return "sh"
        if self.code.startswith(("0", "2", "3")):
            return "sz"
        if self.code.startswith(("4", "8")):
            return "bj"
        return ""

    def output(self) -> dict[str, str]:
        return {
            "stockId": f"{self.code}.{self.market}" if self.market else self.code,
            "code": self.code,
            "name": self.name,
            "stage": self.stage,
            "market": self.market,
        }


class SearchEngine:
    def __init__(
        self,
        stock_path: str | Path = ROOT / "stock_list.txt",
        dictionary_path: str | Path = ROOT / "pinyin_dict.txt",
        foreign_path: str | Path | None = None,
    ) -> None:
        del foreign_path  # Kept for compatibility with the earlier service config.
        self.translator = PinyinTranslator(dictionary_path)
        self.stocks = self._load_stocks(Path(stock_path))
        self.by_code = {stock.code: stock for stock in self.stocks}

    def _load_stocks(self, path: Path) -> tuple[Stock, ...]:
        records: list[Stock] = []
        lines = path.read_text(encoding="utf-8").splitlines()
        for line in lines:
            cells = [cell.strip() for cell in line.split("|")]
            if len(cells) < 2 or cells[0].lower() == "stock_code":
                continue
            code, name = cells[:2]
            stage = cells[2] if len(cells) > 2 else ""
            if not re.fullmatch(r"\d{6}", code) or not name:
                continue
            records.append(Stock(
                code=code,
                name=name,
                stage=stage,
                pinyin=self.translator.translate(name),
                initials=self.translator.translate(name, initials=True),
            ))
        return tuple(records)

    @lru_cache(maxsize=1024)
    def search(self, text: str, types: tuple[str, ...] = (), count: int = 40) -> tuple[Stock, ...]:
        query = normalize(text)
        if not query:
            return ()

        ranked: list[tuple[int, str, Stock]] = []
        for stock in self.stocks:
            if types and stock.market not in types:
                continue
            code, name = normalize(stock.code), normalize(stock.name)
            pinyin = tuple(normalize(value) for value in stock.pinyin)
            initials = tuple(normalize(value) for value in stock.initials)

            if code == query:
                score = 0
            elif code.startswith(query):
                score = 1
            elif name == query:
                score = 2
            elif name.startswith(query):
                score = 3
            elif any(value.startswith(query) for value in initials):
                score = 4
            elif any(value.startswith(query) for value in pinyin):
                score = 5
            elif query in name:
                score = 6
            elif any(query in value for value in pinyin + initials):
                score = 7
            else:
                continue
            ranked.append((score, stock.code, stock))

        ranked.sort(key=lambda entry: (entry[0], entry[1]))
        return tuple(stock for _, _, stock in ranked[:max(1, min(500, count))])

    def recent(self, codes: tuple[str, ...], count: int = 8) -> tuple[Stock, ...]:
        """Return known stocks in the supplied most-recent-first order."""
        result = []
        seen = set()
        for code in codes:
            if code in seen:
                continue
            seen.add(code)
            stock = self.by_code.get(code)
            if stock is not None:
                result.append(stock)
            if len(result) >= max(1, min(100, count)):
                break
        return tuple(result)
