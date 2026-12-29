package shop;

import java.math.BigDecimal;
import java.math.RoundingMode;

/** Amounts are always rounded down to the cent. */
final class Money {
    static final BigDecimal ZERO = new BigDecimal("0.00");

    private Money() {}

    static BigDecimal roundDownCents(BigDecimal value) {
        return value.setScale(2, RoundingMode.DOWN);
    }

    static String asText(BigDecimal value) {
        return value.setScale(2, RoundingMode.HALF_EVEN).toPlainString();
    }
}
