package com.equivgate.loans;

import java.math.BigDecimal;
import java.math.RoundingMode;

/** Legacy level-payment amortization with monthly compounding. */
final class Amortization {
    private static final BigDecimal MONTHS_PER_YEAR_BPS = new BigDecimal("120000");

    private Amortization() {}

    /** Monthly rate from APR bps: scale 10, HALF_EVEN. */
    static BigDecimal monthlyRate(int aprBps) {
        return BigDecimal.valueOf(aprBps).divide(MONTHS_PER_YEAR_BPS, 10, RoundingMode.HALF_EVEN);
    }

    /** (1 + r)^n, rounded to scale 12 HALF_EVEN after every step. */
    static BigDecimal compoundingFactor(BigDecimal monthlyRate, int termMonths) {
        BigDecimal onePlusR = BigDecimal.ONE.add(monthlyRate);
        BigDecimal factor = BigDecimal.ONE;
        for (int i = 0; i < termMonths; i++) {
            factor = factor.multiply(onePlusR).setScale(12, RoundingMode.HALF_EVEN);
        }
        return factor;
    }

    static BigDecimal monthlyPayment(BigDecimal principal, BigDecimal monthlyRate, BigDecimal factor) {
        return principal
                .multiply(monthlyRate)
                .multiply(factor)
                .divide(factor.subtract(BigDecimal.ONE), 2, RoundingMode.HALF_UP);
    }

    static BigDecimal totalInterest(BigDecimal monthlyPayment, int termMonths, BigDecimal principal) {
        return monthlyPayment
                .multiply(BigDecimal.valueOf(termMonths))
                .subtract(principal)
                .max(Money.ZERO)
                .setScale(2, RoundingMode.HALF_UP);
    }
}
