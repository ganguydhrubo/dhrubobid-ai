from __future__ import annotations

import re
from collections import Counter, defaultdict
from decimal import Decimal
from typing import Literal

from app.models.award import (
    UNKNOWN_SUPPLIER,
    Award,
    PricingStats,
    SupplierWinRate,
    TrendPoint,
    TrendSeries,
)

_ZERO = Decimal("0")
_VAT_PREFIX = re.compile(r"^(EL|GR)", re.IGNORECASE)


def normalize_vat(vat: str | None) -> str | None:
    """Canonical Greek VAT (ΑΦΜ): no spaces/dots, no EL/GR prefix, 9 digits."""
    if not vat:
        return None
    s = _VAT_PREFIX.sub("", re.sub(r"[\s.\-]", "", vat))
    if not s.isdigit() or len(s) > 9 or set(s) == {"0"}:
        return None
    return s.zfill(9)


def _single_currency(awards: list[Award], preferred: str | None = None) -> str:
    counts = Counter(award.currency for award in awards)
    if preferred is not None:
        return preferred
    if not counts:
        return "EUR"
    return min(counts, key=lambda code: (-counts[code], code != "EUR", code))


def compute_pricing_stats(
    awards: list[Award], cpv: str | None = None, currency: str | None = None
) -> PricingStats:
    """Compute min/max/mean/median/p25/p75 over award_value.

    Each result uses the requested or most common currency; ties prefer EUR.
    """
    if not awards:
        return PricingStats(
            cpv=cpv,
            count=0,
            min=None,
            max=None,
            mean=None,
            median=None,
            p25=None,
            p75=None,
            currency=currency or "EUR",
        )

    ref_currency = _single_currency(awards, currency)

    values = sorted(a.award_value for a in awards if a.currency == ref_currency)

    if not values:
        return PricingStats(
            cpv=cpv,
            count=0,
            min=None,
            max=None,
            mean=None,
            median=None,
            p25=None,
            p75=None,
            currency=ref_currency,
        )

    n = len(values)
    total = sum(values, _ZERO)

    return PricingStats(
        cpv=cpv,
        count=n,
        min=values[0],
        max=values[-1],
        mean=total / n,
        median=_percentile(values, 0.5),
        p25=_percentile(values, 0.25),
        p75=_percentile(values, 0.75),
        currency=ref_currency,
    )


def compute_win_rates(
    awards: list[Award],
    top_n: int | None = None,
    currency: str | None = None,
) -> list[SupplierWinRate]:
    """Compute per-supplier award counts and values, sorted by awards_won descending."""
    if not awards:
        return []

    # Decisions without a named contractor would otherwise top the chart as one "supplier".
    awards = [a for a in awards if a.supplier_name != UNKNOWN_SUPPLIER]
    if not awards:
        return []
    reference_currency = _single_currency(awards, currency)
    awards = [a for a in awards if a.currency == reference_currency]

    # Same company often appears under several spellings; the VAT number is the identity.
    name_to_vat: dict[str, str] = {}
    for a in awards:
        vat = normalize_vat(a.supplier_vat)
        if vat:
            name_to_vat.setdefault(a.supplier_name, vat)

    totals: dict[str, Decimal] = defaultdict(lambda: _ZERO)
    counts: dict[str, int] = defaultdict(int)
    names: dict[str, Counter[str]] = defaultdict(Counter)
    vats: dict[str, str | None] = {}

    for a in awards:
        vat = normalize_vat(a.supplier_vat) or name_to_vat.get(a.supplier_name)
        key = f"vat:{vat}" if vat else f"name:{a.supplier_name}"
        counts[key] += 1
        totals[key] += a.award_value
        names[key][a.supplier_name] += 1
        if vats.get(key) is None:
            vats[key] = a.supplier_vat or vat

    total_awards = len(awards)
    rates = [
        SupplierWinRate(
            # Most frequent spelling; ties keep the first one seen.
            supplier_name=names[key].most_common(1)[0][0],
            supplier_vat=vats[key],
            awards_won=counts[key],
            total_value=totals[key],
            currency=reference_currency,
            win_share=counts[key] / total_awards,
        )
        for key in counts
    ]
    rates.sort(key=lambda r: r.awards_won, reverse=True)

    if top_n is not None:
        rates = rates[:top_n]

    return rates


def compute_trends(
    awards: list[Award],
    interval: Literal["month", "quarter", "year"],
    currency: str | None = None,
) -> TrendSeries:
    """Bucket awards by award_date into period strings and compute count/total/mean per bucket."""
    buckets: dict[str, list[Decimal]] = defaultdict(list)
    reference_currency = _single_currency(awards, currency)

    for a in awards:
        if a.currency != reference_currency:
            continue
        period = _period_key(a.award_date, interval)
        buckets[period].append(a.award_value)

    points: list[TrendPoint] = []
    for period in sorted(buckets):
        vals = buckets[period]
        n = len(vals)
        total = sum(vals, _ZERO)
        points.append(
            TrendPoint(
                period=period,
                count=n,
                total_value=total,
                mean_value=total / n,
            )
        )

    return TrendSeries(interval=interval, points=points, currency=reference_currency)


def _percentile(sorted_values: list[Decimal], p: float) -> Decimal:
    n = len(sorted_values)
    # Nearest-rank method; clamp to valid index range.
    idx = max(0, min(n - 1, int(p * n)))
    return sorted_values[idx]


def _period_key(dt, interval: Literal["month", "quarter", "year"]) -> str:  # type: ignore[no-untyped-def]
    if interval == "month":
        return dt.strftime("%Y-%m")
    if interval == "quarter":
        q = (dt.month - 1) // 3 + 1
        return f"{dt.year}-Q{q}"
    return str(dt.year)
