"""Canonical formatting and hierarchy helpers for statement item IDs."""

_STATEMENT_PREFIXES = {"bs", "is", "cf"}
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
_CASH_FLOW_TOTAL_ROOTS = (
    "ExchangeRateOnCashEquivalents", "CashEquivalentsNetIncrease",
    "BeginingCashEquivalents", "EndingCashEquivalents",
)


def _legacy_statement_prefix(item_id: str) -> str:
    """Infer the statement only for older IDs that omit the prefix."""
    root = item_id.split(".", 1)[0]
    if root in {"Asset", "Liability", "Equity", "TotalLiabilitiesAndEquity"}:
        return "bs"
    if root in {"operating", "investing", "financing"} or root in _CASH_FLOW_TOTAL_ROOTS:
        return "cf"
    if root in {
        "TotalRevenue", "TotalCosts", "OperatingProfitBIL", "OperatingProfit", "NonOperatingIncome",
        "NonOperatingExpenses", "TotalProfit", "IncomeTaxExpense", "NetProfit",
        "OCI", "TCI", "EPS",
    } or root in _INCOME_ADJUSTMENT_ORDER:
        return "is"
    raise ValueError(f"Invalid statement item ID: {item_id!r}")


def canonical_item_id(value: str) -> str:
    """Keep prefixed IDs opaque apart from their dot-separated hierarchy."""
    text = str(value).strip()
    if text in {"0", "99.00.00.01"}:
        return text
    parts = text.split(".")
    if not all(part.strip() for part in parts):
        raise ValueError(f"Invalid statement item ID: {value!r}")
    if parts[0] in _STATEMENT_PREFIXES:
        if len(parts) == 1:
            raise ValueError(f"Missing item name after statement prefix: {value!r}")
        return text
    return f"{_legacy_statement_prefix(text)}.{text}"


def item_id_parent(item_id: str) -> str | None:
    """Return the immediate parent ID, or None for a root-level ID."""
    segments = canonical_item_id(item_id).split(".")
    return ".".join(segments[:-1]) if len(segments) > 2 else None


def item_id_family(item_id: str) -> str:
    """Return the prefixed chart family, e.g. ``bs.Liability`` or ``is.TotalRevenue``."""
    segments = canonical_item_id(item_id).split(".")
    return ".".join(segments[:2]) if segments[0] in _STATEMENT_PREFIXES else segments[0]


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
        "TotalCosts": 2, "OperatingProfitBIL": 11, "OperatingProfit": 12,
        "NonOperatingIncome": 13, "NonOperatingExpenses": 14, "TotalProfit": 15,
        "IncomeTaxExpense": 16, "NetProfit": 17, "OCI": 18, "TCI": 19, "EPS": 20,
        "operating": 1, "investing": 2, "financing": 3,
        **_INCOME_ADJUSTMENT_ORDER,
    }
    prefix = segments[0]
    root = segments[1] if prefix in prefix_order else prefix
    hierarchy = segments[2:] if prefix in prefix_order else segments[1:]
    numeric_root = root.isascii() and root.isdigit()
    if root in root_order:
        root_number = root_order[root]
    elif numeric_root and ("43" <= root <= "50" or "56" <= root <= "59"):
        root_number = int(root) - 40
    elif root == "60":
        root_number = 21
    else:
        root_number = int(root) if numeric_root else 999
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
    """Append one named or numeric hierarchy segment to parent_id."""
    if not segment.strip() or "." in segment:
        raise ValueError(f"Invalid statement item ID segment: {segment!r}")
    return f"{canonical_item_id(parent_id)}.{segment}"


def stringify_item_ids(value, key=None):
    """Normalize canonical IDs at JSON boundaries without touching amounts."""
    id_fields = {"item_id", "parent_id", "target", "k"}
    id_maps = {"amounts", "child_amounts", "coefficients"}
    id_lists = {"children", "failed_item_ids", "missing_item_ids", "excluded_item_ids",
                "required_terms", "excluded_ids", "derived_items", "derived_item_ids", "shifted_items"}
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
