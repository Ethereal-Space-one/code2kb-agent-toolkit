# Fictional formula examples

This is synthetic knowledge, not a production rule. The input weights in the
first example are kilograms. Money in the second example uses a fictional unit.
See the [synthetic source](fictional.py).

## Weight estimate calculation

If reduction is nonpositive, keep the original tier. With positive reduction,
an original upper bound at or below zero exits before division. Otherwise:

- Lower bound: subtract the reduction when the original lower bound is at least
  the reduction (including equality); otherwise keep the original lower bound.
- `estimate_new = estimate_original * (1 - reduction / upper_original)`
- `upper_new = upper_original - reduction` (written after the estimate).

Example: original lower 2, estimate 8, upper 10, reduction 2 gives lower 0,
estimate 6.4 and upper 8. The estimate reads the original upper bound, not 8.
Evidence: `backend:fictional.py:19`.

## Fee rounding calculation

For the fictional fee strategy the rate is 0.1. Round each item's charge to
two decimal places using half-up before summing.

`fee_total = sum(round_half_up(item_amount * rate, 2) for each item)`

Example: two items of 0.05 each produce two charges of 0.01, totaling 0.02.
Rounding once after summing would instead give 0.01.
Evidence: `backend:fictional.py:25`.
