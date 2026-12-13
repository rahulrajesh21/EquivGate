package com.equivgate.loans;

import java.math.BigDecimal;

/** Legacy screening: malformed applications and the minimum credit score floor. */
final class ApplicationScreen {
    static final int DEFAULT_MIN_CREDIT_SCORE = 680;
    static final int MAX_TERM_MONTHS = 120;

    private ApplicationScreen() {}

    /** The decline reason, or null when the application may be underwritten. */
    static String declineReason(
            BigDecimal requestedPrincipal, int termMonths, BigDecimal annualRevenue, int creditScore, int minCreditScore
    ) {
        if (requestedPrincipal.compareTo(Money.ZERO) <= 0
                || termMonths <= 0
                || termMonths > MAX_TERM_MONTHS
                || annualRevenue.compareTo(Money.ZERO) <= 0) {
            return "INVALID_APPLICATION";
        }
        if (creditScore < minCreditScore) {
            return "BELOW_FLOOR_" + minCreditScore;
        }
        return null;
    }
}
