"""Resolve ambiguous prior-period values in shifted statement rows."""

from collections.abc import Collection, MutableMapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

from statement_tolerance import subtotal_tolerance
from equation_coefficients import resolve_coefficients


class EquationLike(Protocol):
    target: str
    terms: tuple[tuple[str, int], ...]
    required_terms: tuple[str, ...]


@dataclass(frozen=True)
class ShiftEquation:
    """An arithmetic equation used while resolving shifted amounts."""

    target: str
    terms: tuple[tuple[str, int], ...]
    required_terms: tuple[str, ...] = ()
    group: str | None = None
    coefficient_options: tuple[tuple[str, tuple[int, ...]], ...] = ()


@dataclass(frozen=True)
class ShiftAdjustment:
    """An ambiguous amount that was omitted to reconcile one equation."""

    item_id: str
    line: int
    parent_id: str
    excluded_amount: Decimal
    sum_with: Decimal
    sum_without: Decimal


@dataclass(frozen=True)
class _EquationCheck:
    passed: bool
    missing: bool
    children_sum: Decimal


def _evaluate(
    equation: EquationLike,
    amounts: MutableMapping[str, Decimal | None],
    absolute_tolerance: Decimal,
    relative_tolerance: Decimal,
) -> _EquationCheck:
    target_amount = amounts.get(equation.target) or Decimal(0)
    terms, _ = resolve_coefficients(equation, amounts, absolute_tolerance, relative_tolerance)
    children_sum = sum(
        ((amounts.get(item_id) or Decimal(0)) * coefficient
         for item_id, coefficient in terms),
        Decimal(0),
    )
    missing = [
        item_id for item_id in equation.required_terms
        if item_id not in amounts
    ]
    tolerance = subtotal_tolerance(
        target_amount, children_sum, absolute_tolerance, relative_tolerance)
    return _EquationCheck(
        passed=not missing and abs(target_amount - children_sum) <= tolerance,
        missing=bool(missing),
        children_sum=children_sum,
    )


def resolve_shifted_amounts(
    amounts: MutableMapping[str, Decimal | None],
    equations: Sequence[EquationLike],
    ambiguous_rows: dict[str, int],
    shifted_items: Collection[str],
    required_ids: Collection[str],
    absolute_tolerance: Decimal,
    relative_tolerance: Decimal,
) -> list[ShiftAdjustment]:
    """Omit one evidenced prior-period value only when one omission reconciles.

    Equations with the same ``group`` represent alternative hierarchies for
    one reported subtotal. The subtotal is resolved when any alternative passes.
    """
    grouped = {}
    for equation in equations:
        group = getattr(equation, "group", None) or equation.target
        grouped.setdefault(group, []).append(equation)

    adjustments = []
    for _ in range(len(ambiguous_rows)):
        before = {
            group: [_evaluate(equation, amounts, absolute_tolerance, relative_tolerance)
                    for equation in group_equations]
            for group, group_equations in grouped.items()
        }
        chosen = None

        for group, group_equations in grouped.items():
            group_checks = before[group]
            if (any(check.passed for check in group_checks)
                    or all(check.missing for check in group_checks)):
                continue
            participants = {
                item_id
                for equation in group_equations
                for item_id in (equation.target, *(term[0] for term in equation.terms))
            }
            if not participants & set(shifted_items):
                continue

            candidates = {}
            candidate_ids = dict.fromkeys(
                item_id
                for equation in group_equations
                for item_id, _ in equation.terms
            )
            for item_id in candidate_ids:
                value = amounts.get(item_id)
                if (item_id not in ambiguous_rows or item_id in required_ids
                        or not value):
                    continue
                amounts[item_id] = None
                after = {
                    other_group: [
                        _evaluate(equation, amounts, absolute_tolerance, relative_tolerance)
                        for equation in other_equations
                    ]
                    for other_group, other_equations in grouped.items()
                }
                passing_index = next(
                    (index for index, check in enumerate(after[group]) if check.passed),
                    None,
                )
                never_breaks_passing = all(
                    not old_check.passed or new_check.passed
                    for other_group, old_checks in before.items()
                    for old_check, new_check in zip(old_checks, after[other_group])
                )
                if passing_index is not None and never_breaks_passing:
                    candidates[item_id] = (
                        value,
                        before[group][passing_index].children_sum,
                        after[group][passing_index].children_sum,
                    )
                amounts[item_id] = value

            if len(candidates) == 1:
                item_id, sums = next(iter(candidates.items()))
                chosen = (group, item_id, sums)
                break

        if chosen is None:
            break
        group, item_id, (value, sum_with, sum_without) = chosen
        amounts[item_id] = None
        adjustments.append(ShiftAdjustment(
            item_id=item_id,
            line=ambiguous_rows[item_id],
            parent_id=group,
            excluded_amount=value,
            sum_with=sum_with,
            sum_without=sum_without,
        ))
    return adjustments
