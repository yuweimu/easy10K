"""Parsed statement state and accounting equation definitions."""

from dataclasses import dataclass, field
from decimal import Decimal


@dataclass
class ParsedStatement:
    """Amounts, source labels, and reconciliation evidence for every statement family."""

    amounts: dict[str, Decimal | None] = field(default_factory=dict)
    labels: dict[str, str] = field(default_factory=dict)
    original_names: dict[str, str] = field(default_factory=dict)
    # Aggregated items retain the first contributing Markdown row.
    markdown_sources: dict[str, tuple[int, str | None]] = field(default_factory=dict)
    ambiguous_rows: dict[str, int] = field(default_factory=dict)
    shifted_items: set[str] = field(default_factory=set)
    derived_items: set[str] = field(default_factory=set)
    signs: dict[str, int] = field(default_factory=dict)
    issues: list[str] = field(default_factory=list)
    unmapped_rows: list[dict] = field(default_factory=list)


@dataclass(frozen=True)
class Equation:
    name: str
    target: str
    terms: tuple[tuple[str, int], ...]
    required_terms: tuple[str, ...] = ()
    coefficient_options: tuple[tuple[str, tuple[int, ...]], ...] = ()
    coefficient_groups: tuple[tuple[str, ...], ...] = ()
    warning_only: bool = False

    def derived_operands(self, derived_items: set[str]) -> set[str]:
        return derived_items.intersection([self.target, *(item_id for item_id, _ in self.terms)])

    def is_advisory(self, derived_items: set[str]) -> bool:
        return self.warning_only or bool(self.derived_operands(derived_items))
