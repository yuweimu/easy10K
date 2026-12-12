"""Canonical formatting and hierarchy helpers for statement item IDs."""

import re


_DOTTED_ID_RE = re.compile(r"\d{2}(?:\.\d{2})*")


def canonical_item_id(value: str | int) -> str:
    """Return a canonical dotted ID; accept legacy undotted IDs at boundaries."""
    text = str(value).strip()
    if text == "0":
        return text
    if _DOTTED_ID_RE.fullmatch(text):
        return text
    if text.isascii() and text.isdigit() and len(text) >= 2 and (len(text) - 2) % 2 == 0:
        return ".".join((text[:2], *(text[index:index + 2] for index in range(2, len(text), 2))))
    raise ValueError(f"Invalid statement item ID: {value!r}")


def item_id_parent(item_id: str) -> str | None:
    """Return the immediate parent ID, or None for a root-level ID."""
    item_id = canonical_item_id(item_id)
    return item_id.rpartition(".")[0] or None


def item_id_family(item_id: str) -> str:
    """Return the top-level statement family, e.g. ``11`` or ``81``."""
    return canonical_item_id(item_id).split(".", 1)[0]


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
