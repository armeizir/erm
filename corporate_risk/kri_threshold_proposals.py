"""Conservative threshold recommendations, never automatic updates."""

import re
from decimal import Decimal

NUM = r"\d+(?:[.,]\d+)?"

BOUND = re.compile(
    rf"^\s*(>=|<=|≥|≤|>|<)\s*({NUM})\s*(%?)\s*$"
)

RANGE = re.compile(
    rf"^\s*({NUM})\s*(%?)\s*[-–—]\s*({NUM})\s*(%?)\s*$"
)


def number(value):
    return Decimal(value.replace(",", "."))


def propose(green, yellow, red):
    g = BOUND.fullmatch(str(green or ""))
    y = RANGE.fullmatch(str(yellow or ""))
    r = BOUND.fullmatch(str(red or ""))

    if not all((g, y, r)):
        return None

    go, gv, gu = g.groups()
    low, lu, high, hu = y.groups()
    ro, rv, ru = r.groups()

    if gu != ru or hu != gu or (lu and lu != gu):
        return None

    a, b = number(low), number(high)
    gv, rv = number(gv), number(rv)

    if a >= b:
        return None

    lo = format(a, "f") + gu
    hi = format(b, "f") + gu

    if go in ("≥", ">=") and ro == "<" and gv == b and rv == a:
        recommendation = f"≥ {lo} dan < {hi}"
        direction = "higher_better"

    elif go in ("≤", "<=") and ro == ">" and gv == a and rv == b:
        recommendation = f"> {lo} dan ≤ {hi}"
        direction = "lower_better"

    else:
        return None

    return {
        "green": str(green),
        "yellow": recommendation,
        "red": str(red),
        "direction": direction,
        "unit": gu,
        "status": "proposed",
    }
