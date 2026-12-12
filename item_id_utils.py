"""Canonical formatting and hierarchy helpers for statement item IDs."""

import re


_DOTTED_ID_RE = re.compile(r"(?:Asset|\d{2})(?:\.\d{2})*")


def canonical_item_id(value: str | int) -> str:
    """Return a canonical ID, mapping the legacy ``11`` asset family to ``Asset``."""
    text = str(value).strip()
    if text == "0":
        return text
    if _DOTTED_ID_RE.fullmatch(text):
        return "Asset" + text[2:] if text == "11" or text.startswith("11.") else text
    if text.isascii() and text.isdigit() and len(text) >= 2 and (len(text) - 2) % 2 == 0:
        dotted = ".".join((text[:2], *(text[index:index + 2] for index in range(2, len(text), 2))))
        return "Asset" + dotted[2:] if dotted == "11" or dotted.startswith("11.") else dotted
    raise ValueError(f"Invalid statement item ID: {value!r}")


def item_id_parent(item_id: str) -> str | None:
    """Return the immediate parent ID, or None for a root-level ID."""
    item_id = canonical_item_id(item_id)
    return item_id.rpartition(".")[0] or None


def item_id_family(item_id: str) -> str:
    """Return the top-level statement family, e.g. ``Asset`` or ``81``."""
    return canonical_item_id(item_id).split(".", 1)[0]


def item_id_section(item_id: str) -> str | None:
    """Return the first child section (e.g. ``Asset.01``) when present."""
    segments = canonical_item_id(item_id).split(".")
    return ".".join(segments[:2]) if len(segments) > 1 else None


def item_id_sort_key(item_id: str) -> tuple[int, ...]:
    """Sort families in chart order while keeping their segments numeric."""
    segments = canonical_item_id(item_id).split(".")
    family_order = {"Asset": 11}
    return (family_order.get(segments[0], int(segments[0]) if segments[0].isdigit() else 999),
            *(int(segment) for segment in segments[1:]))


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
