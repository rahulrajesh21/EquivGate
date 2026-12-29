package shop;

import java.math.BigDecimal;

/** One percent off for every piece, never more than half. */
final class Pricing {
    private Pricing() {}

    static BigDecimal discountRate(int quantity) {
        if (quantity > 50) {
            return new BigDecimal("0.50");
        }
        return new BigDecimal(quantity).divide(new BigDecimal(100));
    }

    static BigDecimal totalPrice(BigDecimal price, int quantity) {
        BigDecimal rest = BigDecimal.ONE.subtract(discountRate(quantity));
        return Money.roundDownCents(price.multiply(new BigDecimal(quantity)).multiply(rest));
    }
}
