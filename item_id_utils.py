"""Canonical formatting and hierarchy helpers for statement item IDs."""

import re


_ITEM_BODY_RE = re.compile(r"(?:Asset|Liability|Equity|TotalRevenue|\d{2})(?:\.\d{2})*")
_PREFIXED_ID_RE = re.compile(r"(?:bs|is|cf)\.(?:Asset|Liability|Equity|TotalRevenue|\d{2})(?:\.\d{2})*")
_NAMED_ROOTS = {"11": "Asset", "21": "Liability", "31": "Equity", "41": "TotalRevenue"}


def _name_root(item_id: str) -> str:
    root, separator, descendants = item_id.partition(".")
    named_root = _NAMED_ROOTS.get(root, root)
    return named_root + (separator + descendants if separator else "")


def _statement_prefix(item_id: str) -> str:
    root = item_id.split(".", 1)[0]
    if root in {"bs.Asset", "bs.Liability", "bs.Equity"}:
        return "bs"
    if root == "TotalRevenue" or root.isdigit() and "42" <= root <= "60":
        return "is"
    if root.isdigit() and "81" <= root <= "87":
        return "cf"
    raise ValueError(f"Invalid statement item ID: {item_id!r}")


def canonical_item_id(value: str | int) -> str:
    """Return a prefixed canonical ID, accepting legacy IDs for migration."""
    text = str(value).strip()
    if text in {"0", "99.00.00.01"}:
        return text
    if _PREFIXED_ID_RE.fullmatch(text):
        prefix, item_body = text.split(".", 1)
        named_body = _name_root(item_body)
        expected_prefix = _statement_prefix(named_body)
        if prefix != expected_prefix:
            raise ValueError(f"Statement prefix does not match item ID: {value!r}")
        return f"{prefix}.{named_body}"
    if _ITEM_BODY_RE.fullmatch(text):
        named_body = _name_root(text)
        return f"{_statement_prefix(named_body)}.{named_body}"
    if text.isascii() and text.isdigit() and len(text) >= 2 and (len(text) - 2) % 2 == 0:
        dotted = ".".join((text[:2], *(text[index:index + 2] for index in range(2, len(text), 2))))
        named_body = _name_root(dotted)
        return f"{_statement_prefix(named_body)}.{named_body}"
    raise ValueError(f"Invalid statement item ID: {value!r}")


def item_id_parent(item_id: str) -> str | None:
    """Return the immediate parent ID, or None for a root-level ID."""
    segments = canonical_item_id(item_id).split(".")
    return ".".join(segments[:-1]) if len(segments) > 2 else None


def item_id_family(item_id: str) -> str:
    """Return the prefixed chart family, e.g. ``bs.Liability`` or ``is.42``."""
    segments = canonical_item_id(item_id).split(".")
    return ".".join(segments[:2]) if segments[0] in {"bs", "is", "cf"} else segments[0]


def item_id_section(item_id: str) -> str | None:
    """Return the first child section (e.g. ``bs.Liability.01``) when present."""
    segments = canonical_item_id(item_id).split(".")
    return ".".join(segments[:3]) if len(segments) > 2 else None


def item_id_sort_key(item_id: str) -> tuple[int, ...]:
    """Sort by statement, chart root, and numeric hierarchy segments."""
    segments = canonical_item_id(item_id).split(".")
    prefix_order = {"bs": 10, "is": 20, "cf": 30}
    root_order = {"Asset": 11, "Liability": 21, "Equity": 31, "TotalRevenue": 41}
    prefix = segments[0]
    root = segments[1] if prefix in prefix_order else prefix
    hierarchy = segments[2:] if prefix in prefix_order else segments[1:]
    root_number = root_order[root] if root in root_order else int(root) if root.isdigit() else 999
    return (prefix_order.get(prefix, 0), root_number, *(int(segment) for segment in hierarchy))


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
