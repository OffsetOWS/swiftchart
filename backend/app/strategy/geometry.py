"""Executable crypto geometry. Never repair a crossed intersection by sorting."""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import math


@dataclass(frozen=True)
class Geometry:
    reason: str
    original: tuple
    direction: str
    reference: float | None
    decimals: int
    tick: object = None

    @property
    def valid(self):
        return self.reason == "VALID"


def validate(direction, low, high, stop, first, second=None, *, family=None,
             decimals=None, tick=None, reference=None, min_rr=None, contract="midpoint"):
    """Ranges are intersections. Only bounce_long has the existing single-target alias."""
    raw = (low, high, stop, first, second)
    side = str(direction).strip().upper()
    precision = 6 if decimals is None else decimals
    mid = None

    def result(reason):
        return Geometry(reason, raw, side, mid, precision, tick)

    if contract != "midpoint":
        return result("UNSUPPORTED_GEOMETRY")
    if side not in {"LONG", "SHORT"}:
        return result("INVALID_DIRECTION")
    # Legacy trend formatter also documents a single-price, repeated-target plan.
    # Raw dual-target producers are checked before rounding without this alias.
    single = family == "bounce_long" or (
        family == "trend_continuation" and low == high and first == second
    )
    levels = raw[:4] if single and second is None else raw
    if any(x is None or isinstance(x, bool) for x in levels):
        return result("MISSING_PRICE")
    try:
        prices = tuple(float(x) for x in levels)
        if not all(map(math.isfinite, prices)):
            return result("NON_FINITE_PRICE")
        if min(prices) <= 0:
            return result("NON_POSITIVE_PRICE")
        lo, hi, sl, tp, *remaining = prices
        mid = (lo + hi) / 2
        if not math.isfinite(mid) or (reference is not None and float(reference) != mid):
            return result("INVALID_ENTRY_REFERENCE")
        if lo > hi or (family == "bounce_long" and (side != "LONG" or lo != hi)):
            return result("INVALID_ENTRY_RANGE")
        if mid == sl:
            return result("INVALID_RISK_DISTANCE")
        long = side == "LONG"
        if not (sl < lo if long else sl > hi):
            return result("INVALID_STOP_GEOMETRY")
        if not (tp > hi if long else tp < lo):
            return result("INVALID_TARGET_GEOMETRY")
        if single:
            if remaining and remaining[0] != tp:
                return result("INVALID_TARGET_GEOMETRY")
        elif not (remaining[0] > tp if long else remaining[0] < tp):
            return result("INVALID_TARGET_GEOMETRY")
        if type(precision) is not int or not 0 <= precision <= 12:
            return result("INVALID_PRICE_PRECISION")
        # Match actual wire rounding and fixed-decimal Telegram rendering.
        rendered = tuple(float(format(x, f".{precision}f")) for x in prices)
        if min(rendered) <= 0 or len(set(rendered)) != len(set(prices)):
            return result("INVALID_PRICE_PRECISION")
        if tick is not None:
            step = Decimal(str(tick))
            if not step.is_finite() or step <= 0 or any(Decimal(str(x)) % step for x in prices):
                return result("INVALID_TICK_SIZE")
        if min_rr is not None:
            # Existing dual-target policy rounds RR at the midpoint to 2 places.
            for view in (prices, rendered):
                center = (view[0] + view[1]) / 2
                if center == view[2]:
                    return result("INVALID_RISK_DISTANCE")
                value = abs(view[-1] - center) / abs(center - view[2])
                if not math.isfinite(value) or (value if single else round(value, 2)) < min_rr:
                    return result("INVALID_RISK_REWARD")
    except (InvalidOperation, ValueError, TypeError, OverflowError):
        return result("INVALID_PRICE_PRECISION")
    return result("VALID")


def check_plan(plan):
    get = plan.get if isinstance(plan, dict) else lambda k: getattr(plan, k, None)
    zone = get("entry_zone")
    if zone is None:
        zone = (get("entry_zone_low"), get("entry_zone_high"))
    if not isinstance(zone, (list, tuple)) or len(zone) != 2:
        zone = (None, None)
    return validate(get("direction"), *zone, get("stop_loss"), get("take_profit_1"),
                    get("take_profit_2"), family=get("setup_family"),
                    decimals=get("price_decimals"), tick=get("tick_size"),
                    reference=get("entry_reference"))


def historical_classification(plan):
    """Descriptive only. No legacy record gets rewritten or permission to publish."""
    geometry = check_plan(plan)
    if geometry.valid:
        return "VALID"
    if geometry.reason == "INVALID_ENTRY_RANGE":
        low, high, *rest = geometry.original
        if validate(geometry.direction, high, low, *rest).valid:
            return "INVERTED_MIDPOINT_ONLY"
        return "INVALID_DIRECTIONAL_GEOMETRY"
    if geometry.reason in {"INVALID_STOP_GEOMETRY", "INVALID_TARGET_GEOMETRY", "INVALID_RISK_DISTANCE"}:
        return "INVALID_DIRECTIONAL_GEOMETRY"
    return "UNCERTAIN"
