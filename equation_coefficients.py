"""Joint coefficient resolution for declared ambiguous equation terms."""

from decimal import Decimal
from itertools import product

from statement_tolerance import subtotal_tolerance


def resolve_coefficients(equation, amounts, absolute_tolerance, relative_tolerance):
    """Return selected terms and search evidence, without modifying amounts.

    Fixed terms never change. Declared groups share one coefficient. Passing
    combinations take priority; ties prefer original coefficients, then option
    order. Missing and zero amounts do not expand the search.
    """
    options = dict(getattr(equation, "coefficient_options", ()))
    if not options:
        return equation.terms, None
    preferred = dict(equation.terms)
    if len(preferred) != len(equation.terms):
        raise ValueError("Coefficient resolution requires unique term IDs")
    if options.keys() - preferred.keys():
        raise ValueError("Coefficient options refer to absent equation terms")
    for item_id, choices in options.items():
        if not choices or any(choice not in (-1, 0, 1) for choice in choices):
            raise ValueError("Ambiguous coefficients must be -1, 0, or +1")
        if preferred[item_id] not in choices:
            raise ValueError("Preferred coefficient is not an allowed option")
    groups = list(getattr(equation, "coefficient_groups", ()))
    grouped = [item_id for group in groups for item_id in group]
    if len(set(grouped)) != len(grouped) or set(grouped) - options.keys():
        raise ValueError("Coefficient groups must contain distinct ambiguous terms")
    groups.extend((item_id,) for item_id in options if item_id not in grouped)
    variables = []
    for group in groups:
        choices = tuple(choice for choice in options[group[0]]
                        if all(choice in options[item_id] for item_id in group))
        if not choices:
            raise ValueError("Coefficient group has no common choices")
        if any(amounts.get(item_id) for item_id in group):
            variables.append((group, choices))

    target = amounts.get(equation.target) or Decimal(0)
    missing = any(item_id not in amounts for item_id in equation.required_terms)
    best = None
    best_terms = equation.terms
    combinations = passing = 0
    for assignment in product(*(choices for _, choices in variables)):
        selected = preferred.copy()
        for (group, _), coefficient in zip(variables, assignment):
            selected.update((item_id, coefficient) for item_id in group)
        terms = tuple((item_id, selected[item_id]) for item_id, _ in equation.terms)
        total = sum(((amounts.get(item_id) or Decimal(0)) * coefficient
                     for item_id, coefficient in terms), Decimal(0))
        difference = abs(target - total)
        tolerance = subtotal_tolerance(target, total, absolute_tolerance, relative_tolerance)
        passed = not missing and difference <= tolerance
        passing += int(passed)
        combinations += 1
        score = (not passed, difference, sum(selected[item_id] != coefficient
                                             for item_id, coefficient in equation.terms))
        if best is None or score < best:
            best, best_terms = score, terms
    return best_terms, {
        "options": {item_id: list(choices) for item_id, choices in options.items()},
        "groups": [list(group) for group in getattr(equation, "coefficient_groups", ())],
        "inactive_item_ids": [item_id for item_id in options if not amounts.get(item_id)],
        "combinations_checked": combinations,
        "passing_combinations": passing,
        "ambiguous": passing > 1,
    }
