"""Canonical formatting and hierarchy helpers for statement item IDs."""

import re


_ID_SEGMENT = r"[A-Za-z0-9]+"
_INCOME_ADJUSTMENT_ORDER = {
    "OtherIncome": 3,
    "InvestmentIncome": 4,
    "ExchangeGains": 5,
    "NetExposureHedgingGains": 6,
    "FairValueChangeGains": 7,
    "CreditImpairmentLosses": 8,
    "AssetImpairmentLosses": 9,
    "AssetDisposalGains": 10,
}
_INCOME_ADJUSTMENT_ROOTS = "|".join(_INCOME_ADJUSTMENT_ORDER)
_CASH_FLOW_TOTAL_ROOTS = (
    "ExchangeRateOnCashEquivalents", "CashEquivalentsNetIncrease",
    "BeginingCashEquivalents", "EndingCashEquivalents",
)
_ITEM_BODY_RE = re.compile(
    r"(?:Asset|Liability|Equity|TotalLiabilitiesAndEquity|TotalRevenue|TotalCosts|OperatingProfit|"
    r"NonOperatingIncome|NonOperatingExpenses|TotalProfit|IncomeTaxExpense|"
    r"NetProfit|OCI|TCI|EPS|"
    rf"operating|investing|financing|{_INCOME_ADJUSTMENT_ROOTS}|"
    + "|".join(_CASH_FLOW_TOTAL_ROOTS) + r")(?:\." + _ID_SEGMENT + r")*"
)
_PREFIXED_ID_RE = re.compile(
    rf"(?:bs|is|cf)\.(?:{_ITEM_BODY_RE.pattern}|\d{{2}}(?:\.{_ID_SEGMENT})*)"
)


def _statement_prefix(item_id: str) -> str:
    root = item_id.split(".", 1)[0]
    if root in {"Asset", "Liability", "Equity", "TotalLiabilitiesAndEquity"}:
        return "bs"
    if root in {"operating", "investing", "financing"} or root in _CASH_FLOW_TOTAL_ROOTS:
        return "cf"
    if root in {
        "TotalRevenue", "TotalCosts", "OperatingProfit", "NonOperatingIncome",
        "NonOperatingExpenses", "TotalProfit", "IncomeTaxExpense", "NetProfit",
        "OCI", "TCI", "EPS",
    } or root in _INCOME_ADJUSTMENT_ORDER:
        return "is"
    if root.isdigit() and ("43" <= root <= "50" or "56" <= root <= "60"):
        return "is"
    if root.isdigit() and "84" <= root <= "87":
        return "cf"
    raise ValueError(f"Invalid statement item ID: {item_id!r}")


def canonical_item_id(value: str) -> str:
    """Validate and return a statement-prefixed canonical ID."""
    text = str(value).strip()
    if text in {"0", "99.00.00.01"}:
        return text
    if _PREFIXED_ID_RE.fullmatch(text):
        prefix, item_body = text.split(".", 1)
        expected_prefix = _statement_prefix(item_body)
        if prefix != expected_prefix:
            raise ValueError(f"Statement prefix does not match item ID: {value!r}")
        return text
    if _ITEM_BODY_RE.fullmatch(text):
        return f"{_statement_prefix(text)}.{text}"
    raise ValueError(f"Invalid statement item ID: {value!r}")


def item_id_parent(item_id: str) -> str | None:
    """Return the immediate parent ID, or None for a root-level ID."""
    segments = canonical_item_id(item_id).split(".")
    return ".".join(segments[:-1]) if len(segments) > 2 else None


def item_id_family(item_id: str) -> str:
    """Return the prefixed chart family, e.g. ``bs.Liability`` or ``is.TotalRevenue``."""
    segments = canonical_item_id(item_id).split(".")
    return ".".join(segments[:2]) if segments[0] in {"bs", "is", "cf"} else segments[0]


def item_id_section(item_id: str) -> str | None:
    """Return the first child section (e.g. ``bs.Liability.Current``) when present."""
    segments = canonical_item_id(item_id).split(".")
    return ".".join(segments[:3]) if len(segments) > 2 else None


def item_id_sort_key(item_id: str) -> tuple[object, ...]:
    """Sort by statement, chart root, and hierarchy segments."""
    segments = canonical_item_id(item_id).split(".")
    prefix_order = {"bs": 10, "is": 20, "cf": 30}
    root_order = {
        "Asset": 1, "Liability": 2, "Equity": 3, "TotalLiabilitiesAndEquity": 4,
        "TotalRevenue": 1,
        "TotalCosts": 2, "OperatingProfit": 11, "NonOperatingIncome": 12,
        "NonOperatingExpenses": 13, "TotalProfit": 14, "IncomeTaxExpense": 15,
        "NetProfit": 16, "OCI": 17, "TCI": 18, "EPS": 19,
        "operating": 1, "investing": 2, "financing": 3,
        **_INCOME_ADJUSTMENT_ORDER,
    }
    prefix = segments[0]
    root = segments[1] if prefix in prefix_order else prefix
    hierarchy = segments[2:] if prefix in prefix_order else segments[1:]
    if root in root_order:
        root_number = root_order[root]
    elif root.isdigit() and ("43" <= root <= "50" or "56" <= root <= "59"):
        root_number = int(root) - 40
    elif root == "60":
        root_number = 20
    else:
        root_number = int(root) if root.isdigit() else 999
    if prefix == "is" and root == "OCI" and hierarchy:
        # Keep parent-owner OCI before minority-interest OCI.
        oci_branch_order = {"ParentOwners": "01", "MinorityInterests": "03"}
        hierarchy = [oci_branch_order.get(hierarchy[0], hierarchy[0]), *hierarchy[1:]]
    hierarchy_key = tuple(
        (0, int(segment)) if segment.isascii() and segment.isdigit()
        else (1, segment)
        for segment in hierarchy
    )
    return (prefix_order.get(prefix, 0), root_number, *hierarchy_key)


def is_item_descendant(item_id: str, parent_id: str) -> bool:
    """Whether item_id is below parent_id in the dotted hierarchy."""
    item_id = canonical_item_id(item_id)
    parent_id = canonical_item_id(parent_id)
    return item_id.startswith(parent_id + ".")


def item_id_child(parent_id: str, segment: str) -> str:
    """Append one two-digit hierarchy segment to parent_id."""
    if not segment.isascii() or not segment.isdigit() or len(segment) != 2:
        raise ValueError(f"Invalid statement item ID segment: {segment!r}")
    return f"{canonical_item_id(parent_id)}.{segment}"


def stringify_item_ids(value, key=None):
    """Normalize canonical IDs at JSON boundaries without touching amounts."""
    id_fields = {"item_id", "parent_id", "target", "k"}
    id_maps = {"amounts", "child_amounts", "coefficients"}
    id_lists = {"children", "failed_item_ids", "missing_item_ids", "excluded_item_ids",
                "required_terms", "excluded_ids", "derived_items", "shifted_items"}
    if key in id_fields and value is not None:
        return canonical_item_id(value)
    if isinstance(value, dict):
        normalized = {}
        for name, child in value.items():
            normalized_name = name
            if isinstance(name, str):
                try:
                    normalized_name = canonical_item_id(name)
                except ValueError:
                    if key in id_maps:
                        raise
            elif key in id_maps:
                normalized_name = canonical_item_id(name)
            elif key in id_lists:
                normalized_name = str(name)
            normalized[normalized_name] = stringify_item_ids(child, name)
        return normalized
    if isinstance(value, (list, tuple)):
        if key in id_lists:
            return [canonical_item_id(child) for child in value]
        return [stringify_item_ids(child) for child in value]
    return value
