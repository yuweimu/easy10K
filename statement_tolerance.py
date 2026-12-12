"""Shared tolerance policy for statement subtotal equations."""

from decimal import Decimal


MAX_SUBTOTAL_TOLERANCE = Decimal("3.0")
DEFAULT_ABSOLUTE_TOLERANCE = Decimal("0.00001")
DEFAULT_RELATIVE_TOLERANCE = Decimal("0.00001")


def subtotal_tolerance(amount, total, absolute_tolerance, relative_tolerance):
    """Apply the shared tolerance policy, capped for every subtotal equation."""
    return min(
        MAX_SUBTOTAL_TOLERANCE,
        max(absolute_tolerance, relative_tolerance * max(abs(amount), abs(total))),
    )
