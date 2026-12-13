package com.equivgate.loans;

import java.math.BigDecimal;
import java.math.RoundingMode;

/** Legacy risk-based pricing: APR bands in basis points and the origination fee. */
final class RiskPricing {
    private static final BigDecimal SECURED_FEE_RATE = new BigDecimal("0.015");
    private static final BigDecimal UNSECURED_FEE_RATE = new BigDecimal("0.0225");

    private RiskPricing() {}

    static int aprBps(int creditScore, int termMonths, String collateralTier) {
        int baseBps;
        if (creditScore >= 760) {
            baseBps = 650;
        } else if (creditScore >= 720) {
            baseBps = 775;
        } else if (creditScore >= 680) {
            baseBps = 925;
        } else {
            baseBps = 1150;
        }
        if (termMonths > 36) {
            baseBps += 75;
        }
        if ("SECURED".equals(collateralTier)) {
            baseBps -= 50;
        }
        return Math.max(500, baseBps);
    }

    static BigDecimal originationFee(BigDecimal approvedPrincipal, String collateralTier) {
        BigDecimal feeRate = "SECURED".equals(collateralTier) ? SECURED_FEE_RATE : UNSECURED_FEE_RATE;
        return approvedPrincipal.multiply(feeRate).setScale(2, RoundingMode.HALF_EVEN);
    }

    static String approvalReason(int creditScore) {
        return creditScore >= 760 ? "APPROVED_PRIME" : "APPROVED_STANDARD";
    }
}
