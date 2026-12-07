"""Fictional independent source for ordering, field reads and discriminating examples."""
from decimal import Decimal, ROUND_HALF_UP


def quote(kind, values):
    if kind == "tier":
        return tier(*values)
    if kind == "fee":
        return fee(values)
    return "unsupported"


def tier(lower, estimate, upper, amount):
    if amount <= 0:
        return lower, estimate, upper
    if upper <= 0:
        return "invalid-upper"
    lower = lower - amount if lower >= amount else lower
    estimate = estimate * (1 - amount / upper)
    upper = upper - amount
    return lower, estimate, upper


def fee(items):
    return sum((n * Decimal("0.1")).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
               for n in items)
