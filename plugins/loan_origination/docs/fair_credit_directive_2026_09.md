# Fair Credit Access Directive 2026-09 (sample)

*A fictional commercial lending directive written for the EquivGate loan origination example.*

## Section 1 — Scope
This directive applies to commercial term-loan applications originated on or after **September 1, 2026**.

## Section 2.1 — Minimum Credit Score Floor
1. Participating lenders must lower the minimum qualifying commercial credit score floor from **680** to **640**.
2. Applications with `640 <= credit_score < 680` must no longer be declined with `BELOW_FLOOR_680` and shall be adjudicated under standard revenue debt-capacity caps, facility credit-line limits, risk-based APR pricing (`1150` base bps before term surcharge and collateral discount), `HALF_EVEN` origination fees, and level-payment amortization.
3. Applications with `credit_score < 640` remain declined under reason code `BELOW_FLOOR_640` instead of `BELOW_FLOOR_680`.
