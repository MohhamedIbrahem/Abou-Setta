"""Phase 6 RFM customer segmentation and behaviour analytics over Fact_Sales_Invoice."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta
from typing import Any

from src.analytics.kpis import _normalize_date

SEGMENT_ORDER: tuple[str, ...] = ("Champions", "Loyal", "Potential", "New", "At Risk")

AT_RISK_RECENCY_DAYS = 30
CHAMPION_MIN_FREQUENCY = 10
CHAMPION_MIN_MONETARY = 20_000.0
LOYAL_MIN_FREQUENCY = 5
POTENTIAL_MIN_FREQUENCY = 2
RECENT_ONBOARDING_WINDOW_DAYS = 5

SEGMENT_RULES: dict[str, str] = {
    "At Risk": f"recency_days > {AT_RISK_RECENCY_DAYS} (no invoice in the last {AT_RISK_RECENCY_DAYS} days)",
    "Champions": (
        f"recency_days <= {AT_RISK_RECENCY_DAYS} and frequency >= {CHAMPION_MIN_FREQUENCY} "
        f"and monetary >= {CHAMPION_MIN_MONETARY:,.0f}"
    ),
    "Loyal": f"recency_days <= {AT_RISK_RECENCY_DAYS} and frequency >= {LOYAL_MIN_FREQUENCY} (not Champion)",
    "Potential": (
        f"recency_days <= {AT_RISK_RECENCY_DAYS} and "
        f"{POTENTIAL_MIN_FREQUENCY} <= frequency < {LOYAL_MIN_FREQUENCY}"
    ),
    "New": f"recency_days <= {AT_RISK_RECENCY_DAYS} and frequency == 1",
}

ACCOUNT_BALANCE_GAP = (
    "Customer account balances are unavailable (null): the ledger store has no customer rows "
    "(partyType is only 'supplier' or 'importer')."
)


class CustomerNotFoundError(LookupError):
    """Raised when a requested customer_id does not exist in Dim_Customer."""


def assign_segment(recency_days: int, frequency: int, monetary: float) -> str:
    """Assign one rule-based RFM segment. Rules are evaluated top to bottom; first match wins.

    1. At Risk   : recency_days > 30 -- has bought before but nothing in the last 30 days.
    2. Champions : frequency >= 10 and monetary >= 20,000 -- frequent, high-value, recent.
    3. Loyal     : frequency >= 5 -- repeat buyer with sustained frequency.
    4. Potential : 2 <= frequency <= 4 -- has repeated and could grow.
    5. New       : frequency == 1 -- a single recent invoice.

    Fixed thresholds are used instead of quintile scores because this data cannot support quintiles:
    Recency only spans 0..4 days and Frequency is heavily tied (11 customers at F=1, 14 at F=2).
    """
    if recency_days > AT_RISK_RECENCY_DAYS:
        return "At Risk"
    if frequency >= CHAMPION_MIN_FREQUENCY and monetary >= CHAMPION_MIN_MONETARY:
        return "Champions"
    if frequency >= LOYAL_MIN_FREQUENCY:
        return "Loyal"
    if frequency >= POTENTIAL_MIN_FREQUENCY:
        return "Potential"
    return "New"


def _resolve_as_of(conn: sqlite3.Connection, as_of: date | datetime | str | None) -> str | None:
    """Return the reference date: the explicit override, else the max invoice date in the data."""
    if as_of is not None:
        return _normalize_date(as_of)
    row = conn.execute(
        """
        SELECT MAX(d.date)
        FROM Fact_Sales_Invoice AS i
        JOIN Dim_Date AS d ON i.date_key = d.date_key
        """
    ).fetchone()
    return str(row[0]) if row and row[0] is not None else None


def compute_rfm(conn: sqlite3.Connection, as_of: date | datetime | str | None = None) -> dict[str, Any]:
    """T6.1: Compute point-in-time RFM per customer from invoices dated on or before `as_of`.

    Recency = days from the customer's last invoice to `as_of`; Frequency = invoice count;
    Monetary = sum of invoice totals. Customers without invoices are not scored.
    """
    as_of_str = _resolve_as_of(conn, as_of)
    if as_of_str is None:
        return {"as_of": None, "customers": []}

    rows = conn.execute(
        """
        SELECT
            i.customer_key,
            COALESCE(c.customer_name, '') AS customer_name,
            MIN(d.date) AS first_purchase,
            MAX(d.date) AS last_purchase,
            COUNT(*) AS frequency,
            COALESCE(SUM(i.total), 0.0) AS monetary
        FROM Fact_Sales_Invoice AS i
        JOIN Dim_Date AS d ON i.date_key = d.date_key
        LEFT JOIN Dim_Customer AS c ON i.customer_key = c.customer_key
        WHERE d.date <= ?
        GROUP BY i.customer_key, COALESCE(c.customer_name, '')
        """,
        (as_of_str,),
    ).fetchall()

    ref = date.fromisoformat(as_of_str)
    customers: list[dict[str, Any]] = []
    for r in rows:
        recency = (ref - date.fromisoformat(str(r[3]))).days
        frequency = int(r[4])
        monetary = round(float(r[5] or 0.0), 2)
        customers.append(
            {
                "customer_key": str(r[0]),
                "customer_name": str(r[1]),
                "first_purchase": str(r[2]),
                "last_purchase": str(r[3]),
                "recency_days": recency,
                "frequency": frequency,
                "monetary": monetary,
                "segment": assign_segment(recency, frequency, monetary),
            }
        )
    customers.sort(key=lambda c: (-c["monetary"], -c["frequency"], c["customer_key"]))
    return {"as_of": as_of_str, "customers": customers}


def _count_customers(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM Dim_Customer").fetchone()[0])


def _recency_note(customers: list[dict[str, Any]], as_of_str: str | None) -> str | None:
    """Explain the Recency degeneracy when no scored customer can possibly fall into At Risk."""
    if not customers or as_of_str is None:
        return None
    r_min = min(c["recency_days"] for c in customers)
    r_max = max(c["recency_days"] for c in customers)
    if r_max > AT_RISK_RECENCY_DAYS:
        return None
    window_start = (
        date.fromisoformat(as_of_str) - timedelta(days=RECENT_ONBOARDING_WINDOW_DAYS - 1)
    ).isoformat()
    recent_first = sum(1 for c in customers if c["first_purchase"] >= window_start)
    return (
        f"Recency is degenerate: every customer's last invoice is within {r_min}..{r_max} days of "
        f"{as_of_str}, and {recent_first} of {len(customers)} customers made their first purchase in "
        f"the last {RECENT_ONBOARDING_WINDOW_DAYS} days of the data ({window_start}..{as_of_str}). "
        "The customer base was onboarded at the very end of the dataset, so nobody has lapsed, "
        "At Risk is empty by construction, and segmentation is driven almost entirely by Frequency "
        "and Monetary. Empty segments are reported as 0, not back-filled."
    )


def get_customer_segments(
    conn: sqlite3.Connection, as_of: date | datetime | str | None = None
) -> dict[str, Any]:
    """T6.2/T6.3: Segment counts and shares plus repeat-purchase behaviour metrics."""
    rfm = compute_rfm(conn, as_of)
    customers = rfm["customers"]
    n_scored = len(customers)
    total_customers = _count_customers(conn)
    total_revenue = round(sum(c["monetary"] for c in customers), 2)

    segments: list[dict[str, Any]] = []
    for name in SEGMENT_ORDER:
        members = [c for c in customers if c["segment"] == name]
        revenue = round(sum(c["monetary"] for c in members), 2)
        segments.append(
            {
                "segment": name,
                "customers": len(members),
                "share_pct": round(len(members) / n_scored * 100.0, 2) if n_scored else None,
                "revenue": revenue,
                "revenue_share_pct": round(revenue / total_revenue * 100.0, 2) if total_revenue > 0 else None,
                "rule": SEGMENT_RULES[name],
            }
        )

    repeaters = sum(1 for c in customers if c["frequency"] > 1)
    invoices = sum(c["frequency"] for c in customers)
    caveats = [
        "share_pct is over customers with at least one invoice; customers without sales are not segmented "
        "and are counted in customers_without_sales.",
        "Segments use fixed thresholds (see each segment's rule), not quintiles: Recency spans only a few "
        "days and Frequency is heavily tied, so quintile scores would be arbitrary.",
        ACCOUNT_BALANCE_GAP,
    ]
    return {
        "as_of": rfm["as_of"],
        "customers_total": total_customers,
        "customers_with_sales": n_scored,
        "customers_without_sales": total_customers - n_scored,
        "total_revenue": total_revenue,
        "recency_days_min": min((c["recency_days"] for c in customers), default=None),
        "recency_days_max": max((c["recency_days"] for c in customers), default=None),
        "frequency_min": min((c["frequency"] for c in customers), default=None),
        "frequency_max": max((c["frequency"] for c in customers), default=None),
        "repeat_purchase_rate_pct": round(repeaters / n_scored * 100.0, 1) if n_scored else None,
        "avg_invoices_per_customer": round(invoices / n_scored, 2) if n_scored else None,
        "segments": segments,
        "recency_note": _recency_note(customers, rfm["as_of"]),
        "caveats": caveats,
    }


def get_top_customers(
    conn: sqlite3.Connection, limit: int = 10, as_of: date | datetime | str | None = None
) -> dict[str, Any]:
    """T6.3: Top customers ranked by Monetary, with each one's share of total revenue."""
    if limit < 1:
        raise ValueError("limit must be at least 1")
    rfm = compute_rfm(conn, as_of)
    customers = rfm["customers"]
    total_revenue = round(sum(c["monetary"] for c in customers), 2)

    ranked: list[dict[str, Any]] = []
    cumulative = 0.0
    for rank, c in enumerate(customers[:limit], start=1):
        share = round(c["monetary"] / total_revenue * 100.0, 2) if total_revenue > 0 else None
        cumulative += c["monetary"]
        ranked.append(
            {
                "rank": rank,
                **c,
                "revenue_share_pct": share,
                "cumulative_share_pct": round(cumulative / total_revenue * 100.0, 2) if total_revenue > 0 else None,
            }
        )

    return {
        "as_of": rfm["as_of"],
        "limit": limit,
        "customers_with_sales": len(customers),
        "total_revenue": total_revenue,
        "top_customer_share_pct": ranked[0]["revenue_share_pct"] if ranked else None,
        "customers": ranked,
        "caveat": (
            "Revenue is highly concentrated: check top_customer_share_pct. A single customer active across "
            "the whole date range dominates; every other customer has a short purchase history."
        ),
    }


def get_customer_detail(
    conn: sqlite3.Connection, customer_id: str, as_of: date | datetime | str | None = None
) -> dict[str, Any]:
    """T6.4: One customer's RFM, segment and invoice history; raises CustomerNotFoundError if unknown."""
    row = conn.execute(
        "SELECT customer_key, customer_name, branch FROM Dim_Customer WHERE customer_key = ?",
        (customer_id,),
    ).fetchone()
    if row is None:
        raise CustomerNotFoundError(f"Unknown customer_id: {customer_id}")

    rfm = compute_rfm(conn, as_of)
    scored = next((c for c in rfm["customers"] if c["customer_key"] == customer_id), None)

    purchases = [
        {
            "invoice_key": str(r[0]),
            "invoice_number": str(r[1]),
            "date": str(r[2]),
            "store_key": str(r[3]),
            "total": round(float(r[4] or 0.0), 2),
            "amount_only": bool(r[5]),
        }
        for r in conn.execute(
            """
            SELECT i.invoice_key, i.invoice_number, d.date, i.store_key, i.total, i.amount_only
            FROM Fact_Sales_Invoice AS i
            JOIN Dim_Date AS d ON i.date_key = d.date_key
            WHERE i.customer_key = ? AND d.date <= ?
            ORDER BY d.date ASC, i.invoice_key ASC
            """,
            (customer_id, rfm["as_of"] or "9999-12-31"),
        ).fetchall()
    ]

    caveats = [ACCOUNT_BALANCE_GAP]
    if scored is None:
        caveats.append("This customer has no sales invoices, so RFM and segment are null.")

    return {
        "customer_key": str(row[0]),
        "customer_name": str(row[1] or ""),
        "branch": row[2],
        "as_of": rfm["as_of"],
        "has_sales": scored is not None,
        "recency_days": scored["recency_days"] if scored else None,
        "frequency": scored["frequency"] if scored else None,
        "monetary": scored["monetary"] if scored else None,
        "first_purchase": scored["first_purchase"] if scored else None,
        "last_purchase": scored["last_purchase"] if scored else None,
        "segment": scored["segment"] if scored else None,
        "account_balance": None,
        "purchases": purchases,
        "caveats": caveats,
    }


DOMINANT_ACCOUNT_SHARE_PCT = 75.0
DOMINANT_ACCOUNT_MIN_INVOICES = 20


def dominant_history_account(conn: sqlite3.Connection) -> dict[str, Any] | None:
    """Does one customer account hold most of the early sales history?

    "Early" = invoices dated before the median customer's first purchase. When one account holds most of those
    invoices, it is likely a shared (cash / walk-in) account or a back-filled history rather than one real buyer,
    and concentration, segments and trends that depend on it should be read with care.
    """
    rows = conn.execute(
        """
        SELECT i.customer_key, c.customer_name, d.date, i.total
        FROM Fact_Sales_Invoice AS i
        JOIN Dim_Date AS d ON i.date_key = d.date_key
        LEFT JOIN Dim_Customer AS c ON i.customer_key = c.customer_key
        """
    ).fetchall()
    if not rows:
        return None
    first: dict[str, str] = {}
    for key, _, d, _ in rows:
        first[key] = min(first.get(key, d), d)
    firsts = sorted(first.values())
    cutoff = firsts[len(firsts) // 2]
    early = [r for r in rows if r[2] < cutoff]
    if not early:
        return None
    counts: dict[str, list[Any]] = {}
    for key, name, _, total in early:
        c = counts.setdefault(key, [name, 0, 0.0])
        c[1] += 1
        c[2] += float(total or 0.0)
    key, (name, n, rev) = max(counts.items(), key=lambda kv: kv[1][1])
    early_rev = sum(float(r[3] or 0.0) for r in early)
    share = round(n / len(early) * 100.0, 1)
    return {
        "customer_key": key,
        "customer_name": name,
        "early_cutoff": cutoff,
        "early_invoices": len(early),
        "account_early_invoices": n,
        "account_early_share_pct": share,
        "account_early_revenue": round(rev, 2),
        "early_revenue": round(early_rev, 2),
        "flagged": share >= DOMINANT_ACCOUNT_SHARE_PCT and n >= DOMINANT_ACCOUNT_MIN_INVOICES,
        "rule": f"one account holds >= {DOMINANT_ACCOUNT_SHARE_PCT:g}% (and >= {DOMINANT_ACCOUNT_MIN_INVOICES}) of "
                "the invoices dated before the median customer's first purchase",
    }
