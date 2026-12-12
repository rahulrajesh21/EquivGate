# Regulatory Bulletin 2026-04

**Subject:** Extension of Statutory Property & Casualty Claim Filing Window  
**Effective Date:** 2026-06-01  

## Section 4.2 — 30-Day Filing Window Mandate

1. All carriers adjudicating residential and commercial storm claims shall extend the timely-filing window from **15 calendar days** to **30 calendar days** from the date of loss.
2. Claims submitted with `15 < filing_lag_days <= 30` **must not** be denied with `LATE_FILING_15D` and shall be adjudicated under standard depreciation, state-specific storm tier rules (including Florida `H2` hurricane deductible rules), and policy accumulator limits.
3. Claims submitted with `filing_lag_days > 30` remain subject to late-filing denial (`LATE_FILING_30D`).
