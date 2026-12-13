"""Legacy intake router enforcing the 15-day statutory filing window."""

from __future__ import annotations


LEGACY_FILING_WINDOW_DAYS = 15


def check_filing_timeliness(filing_lag_days: int, window_days: int = LEGACY_FILING_WINDOW_DAYS) -> dict[str, str | bool]:
    """Return timeliness decision under the legacy 15-day cutoff."""
    if int(filing_lag_days) > window_days:
        return {
            "timely": False,
            "reason_code": "LATE_FILING_15D" if window_days == 15 else "LATE_FILING_30D",
        }
    return {"timely": True, "reason_code": "TIMELY"}
