package shop;

import com.equivgate.runtime.SqliteClient;

import java.util.Map;

/** The items and orders tables. */
final class Store {
    private Store() {}

    static Map<String, Object> loadItem(SqliteClient db, String sku) {
        return db.queryOne("SELECT price, stock, orders FROM items WHERE sku = ?", sku);
    }

    static void takeStock(SqliteClient db, String sku, int stock, int orders) {
        db.execute("UPDATE items SET stock = ?, orders = ? WHERE sku = ?", stock, orders, sku);
    }

    static void recordOrder(SqliteClient db, String orderId, String sku, int quantity, String status, String reason, String total) {
        db.execute("INSERT INTO orders (order_id, sku, quantity, status, reason, total) VALUES (?, ?, ?, ?, ?, ?)",
                orderId, sku, quantity, status, reason, total);
    }
}
