"""Fictional deposit ledger. Monetary units are integer cents."""
from decimal import Decimal, ROUND_HALF_UP

def release(booked, requested, bundle_size):
    """Inputs: nonnegative integers; bundle_size is positive."""
    remaining = max(0, booked - requested)
    blocks = (booked + bundle_size - 1) // bundle_size if requested else 0
    return {"remaining": remaining, "audit_blocks": blocks,
            "status": "closed" if remaining == 0 else "open"}

def commission(lines_cents, basis_points):
    """Nonnegative amounts, nonnegative basis points. Return total in cents."""
    def line(amount):
        exact = Decimal(amount * basis_points) / Decimal(10_000)
        return int(exact.quantize(Decimal(1), rounding=ROUND_HALF_UP))
    return sum(line(amount) for amount in lines_cents)

def district_charge(units, settings):
    """The district's runtime rate is not part of this snapshot."""
    return units * settings["district_rate_cents"]

def display_label(incoming):
    return incoming
