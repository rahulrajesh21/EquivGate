package com.equivgate.loans;

import java.math.BigDecimal;
import java.math.RoundingMode;

/** Legacy debt capacity: 40% of annual revenue and the borrower's remaining credit line. */
final class DebtCapacity {
    private static final BigDecimal REVENUE_CAP_RATE = new BigDecimal("0.40");

    private DebtCapacity() {}

    static BigDecimal lineRemaining(BigDecimal creditLimit, BigDecimal principalOutstanding) {
        return creditLimit.subtract(principalOutstanding).max(Money.ZERO);
    }

    static BigDecimal approvedPrincipal(BigDecimal requestedPrincipal, BigDecimal annualRevenue, BigDecimal lineRemaining) {
        BigDecimal revenueCap = annualRevenue.multiply(REVENUE_CAP_RATE).setScale(2, RoundingMode.DOWN);
        return requestedPrincipal
                .min(revenueCap)
                .min(lineRemaining)
                .setScale(2, RoundingMode.DOWN);
    }

    static String declineReason(BigDecimal lineRemaining) {
        return lineRemaining.compareTo(Money.ZERO) <= 0 ? "CREDIT_LINE_EXHAUSTED" : "REVENUE_CAP_EXCEEDED";
    }
}
