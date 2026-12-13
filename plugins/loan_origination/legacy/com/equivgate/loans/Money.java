package com.equivgate.loans;

import java.math.BigDecimal;
import java.math.RoundingMode;

/** Legacy money constants and formatting. */
final class Money {
    static final BigDecimal ZERO = new BigDecimal("0.00");

    private Money() {}

    static String format(BigDecimal value) {
        return value.setScale(2, RoundingMode.HALF_UP).toPlainString();
    }
}
