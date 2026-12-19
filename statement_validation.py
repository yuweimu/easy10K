"""Required-item and signed accounting-equation validation."""

from decimal import Decimal
from digest_cli import print_equation
from statement_tolerance import subtotal_tolerance
from equation_coefficients import resolve_coefficients


def evaluate_equation(equation, state, absolute_tolerance, relative_tolerance, *,
                       preserve_zero_scale=False):
    """Evaluate a signed equation, optionally retaining reported decimal zero scales."""
    values = state.amounts

    def value(item_id):
        amount = values.get(item_id)
        if amount is None or (not preserve_zero_scale and not amount):
            return Decimal(0)
        return amount

    terms, resolution = resolve_coefficients(
        equation, values, absolute_tolerance, relative_tolerance,
    )
    amount = value(equation.target)
    total = sum((value(item_id) * sign for item_id, sign in terms), Decimal(0))
    missing = [item_id for item_id in equation.required_terms if item_id not in values]
    tolerance = subtotal_tolerance(amount, total, absolute_tolerance, relative_tolerance)
    check = {"check": equation.name, "item_id": equation.target,
            "children": [item_id for item_id, _ in equation.terms],
            "child_amounts": {
                str(item_id): str(value(item_id))
                for item_id, _ in equation.terms
            },
            "coefficients": {str(item_id): sign for item_id, sign in terms},
            "terms": [{"item_id": item_id, "coefficient": sign,
                       "amount": str(value(item_id))}
                      for item_id, sign in terms],
            "amount": str(amount), "children_sum": str(total),
            "difference": str(abs(amount - total)), "tolerance": str(tolerance),
            "missing_item_ids": missing, "passed": not missing and abs(amount - total) <= tolerance}
    if resolution is not None:
        check["coefficient_resolution"] = resolution
    return check


def check_required_items(result, state, stock_code, required_ids,
                         required_item_exceptions=(), required_amount_ids=(), *,
                         require_nonzero=False, excluded_ids=(), source_exceptions=(),
                         chart=None, alternatives=None):
    """Validate shared amounts with explicit statement-family presence/value rules."""
    excluded = set(excluded_ids) | set(source_exceptions)
    required_ids = tuple(item_id for item_id in required_ids
                         if item_id not in excluded
                         and (chart is None or chart.defines_item(item_id)))
    if source_exceptions:
        result["checks"].append({
            "check": "source_report_required_item_exception", "pdf_hash": result["pdf_hash"],
            "excluded_item_ids": sorted(source_exceptions), "passed": True,
        })
    alternatives = alternatives or {}

    def has_required_value(candidate, required_id):
        if candidate not in state.amounts:
            return False
        amount = state.amounts[candidate]
        if require_nonzero:
            return amount is not None and amount != 0
        return required_id not in required_amount_ids or amount is not None

    missing = [item_id for item_id in required_ids
               if (stock_code, item_id) not in required_item_exceptions
               and not any(has_required_value(candidate, item_id)
                           for candidate in (item_id, *alternatives.get(item_id, ())))]
    check_name = "required_nonzero" if require_nonzero else "required_items"
    result["checks"].append({"check": check_name, "checked": len(required_ids),
                             "passed": not missing, "failed_item_ids": missing})
    if missing:
        message = ("Required items missing, empty, or zero: " if require_nonzero
                   else "Required items missing or blank: ")
        labels = []
        for item_id in missing:
            item = chart._items_by_id.get(item_id) if chart is not None else None
            labels.append(f"{item_id}({item.name})" if item is not None else str(item_id))
        result["issues"].append(message + ", ".join(labels))


def check_parent_totals(result, row, chart, state, equations, absolute_tolerance,
                        relative_tolerance, emit_equations=False, *, policy=None):
    """Check parent equations using shared state and an optional statement-family policy."""
    if policy is None:
        policy = EquationCheckingPolicy()
    policy.check_equations(
        state, row, chart, result, equations,
        absolute_tolerance, relative_tolerance, emit_equations,
    )


class EquationCheckingPolicy:
    """One evaluation loop, with hooks for statement-specific accounting rules."""

    preserve_zero_scale = False

    def adjust_equations(self, state, row, chart, result, equations,
                         absolute_tolerance, relative_tolerance):
        """Optionally reconcile shifted amounts before evaluating equations."""

    def equation_values(self, state):
        """Return the amounts to evaluate without changing stored source amounts."""
        return state

    def equations_for_check(self, state, row, chart, result, equations,
                            absolute_tolerance, relative_tolerance):
        """Return equations in validation order; generators retain lazy side effects."""
        return equations

    def format_equation_check(self, equation, check, values, chart):
        """Customize the check representation and return an issue, if applicable."""
        if not check["passed"]:
            item = chart._items_by_id.get(equation.target)
            item_label = f"{equation.target}({item.name})" if item else str(equation.target)
            return (
                f"Item {item_label} ({equation.name}): {check['amount']} differs from {check['children_sum']}"
                + (f"; missing {check['missing_item_ids']}" if check["missing_item_ids"] else "")
            )

    def check_equations(self, state, row, chart, result, equations,
                        absolute_tolerance, relative_tolerance, emit_equations):
        """Reconcile, evaluate, record, and print equations for every statement family."""
        self.adjust_equations(state, row, chart, result, equations,
                               absolute_tolerance, relative_tolerance)
        values = self.equation_values(state)
        for equation in self.equations_for_check(
                state, row, chart, result, equations,
                absolute_tolerance, relative_tolerance):
            check = evaluate_equation(
                equation, values, absolute_tolerance, relative_tolerance,
                preserve_zero_scale=self.preserve_zero_scale,
            )
            issue = self.format_equation_check(equation, check, values, chart)
            derived = equation.derived_operands(state.derived_items)
            if issue is not None:
                if derived:
                    check["warning"] = True
                    names = ", ".join(sorted(derived))
                    result.setdefault("warnings", []).append(
                        f"Item {equation.target} ({equation.name}): mismatch involving calculated items: {names}"
                    )
                elif equation.warning_only:
                    check["warning"] = True
                    result.setdefault("warnings", []).append(issue)
                else:
                    result["issues"].append(issue)
            if check["children_sum"] is not None:
                print_equation_check(row["pdf_hash"], check, state, chart=chart,
                                      emit_equations=emit_equations)
            if derived:
                # Keep the outcome, but never persist equation amounts based on inferred figures.
                check = {key: check[key] for key in ("check", "item_id", "children", "passed", "warning")
                         if key in check}
                check["derived_item_ids"] = sorted(derived)
            result["checks"].append(check)


def print_equation_check(pdf_hash, check, state, *, chart=None, emit_equations=False):
    """Render any evaluated statement equation through one shared printer."""
    if check["passed"] and not emit_equations:
        return

    def item_name(item_id):
        item = chart._items_by_id.get(item_id) if chart is not None else None
        return (state.original_names.get(item_id)
                or (item.name if item else state.labels.get(item_id, str(item_id))))

    terms = [
        {**term, "name": item_name(term["item_id"])}
        for term in check["terms"]
    ]
    print_equation(
        pdf_hash, check["item_id"], item_name(check["item_id"]),
        check["amount"], terms, check["children_sum"], check["difference"],
        check["tolerance"], check["passed"], show_passed=emit_equations,
        warning=check.get("warning", False), derived_item_ids=state.derived_items,
    )
