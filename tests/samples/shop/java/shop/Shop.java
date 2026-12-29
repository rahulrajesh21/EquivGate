package shop;

import com.equivgate.runtime.Json;
import com.equivgate.runtime.SqliteClient;

import java.math.BigDecimal;
import java.util.LinkedHashMap;
import java.util.Map;

/** Takes one order: refused when it is too large or out of stock. */
public final class Shop {
    private Shop() {}

    public static Map<String, Object> placeOrder(Map<String, Object> order, SqliteClient db, Map<String, Object> params) {
        String orderId = Json.asString(order.get("order_id"));
        String sku = Json.asString(order.get("sku"));
        int quantity = Json.asInt(order.get("quantity"));
        Map<String, Object> item = Store.loadItem(db, sku);
        int stock = Json.asInt(item.get("stock"));
        String status = "REFUSED";
        String reason = "TOO_MANY";
        BigDecimal total = Money.ZERO;
        if (quantity <= Json.asInt(params.get("max_quantity"))) {
            reason = "OUT_OF_STOCK";
            if (quantity <= stock) {
                status = "ACCEPTED";
                reason = "OK";
                total = Pricing.totalPrice(Json.asDecimal(item.get("price")), quantity);
                Store.takeStock(db, sku, stock - quantity, Json.asInt(item.get("orders")) + 1);
            }
        }
        Store.recordOrder(db, orderId, sku, quantity, status, reason, Money.asText(total));
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("order_id", orderId);
        out.put("status", status);
        out.put("reason", reason);
        out.put("total", Money.asText(total));
        return out;
    }
}
