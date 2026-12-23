#include "store.hpp"

#include <sqlite3.h>

#include <stdexcept>
#include <vector>

namespace {
// One prepared statement with its values, freed at the end of the block.
class Query {
public:
    Query(sqlite3* db, const char* sql) : db_(db) {
        if (sqlite3_prepare_v2(db, sql, -1, &statement_, nullptr) != SQLITE_OK) throw std::runtime_error(sqlite3_errmsg(db));
    }
    ~Query() { sqlite3_finalize(statement_); }
    Query& with(const std::string& value) { sqlite3_bind_text(statement_, ++at_, value.c_str(), -1, SQLITE_TRANSIENT); return *this; }
    Query& with(int64_t value) { sqlite3_bind_int64(statement_, ++at_, value); return *this; }
    bool next() {
        int state = sqlite3_step(statement_);
        if (state != SQLITE_ROW && state != SQLITE_DONE) throw std::runtime_error(sqlite3_errmsg(db_));
        return state == SQLITE_ROW;
    }
    int64_t number(int column) { return sqlite3_column_int64(statement_, column); }

private:
    sqlite3* db_;
    sqlite3_stmt* statement_ = nullptr;
    int at_ = 0;
};
}  // namespace

Store::Store(const std::string& path) {
    if (sqlite3_open_v2(path.c_str(), &db_, SQLITE_OPEN_READWRITE, nullptr) != SQLITE_OK) throw std::runtime_error("cannot open " + path);
}

Store::~Store() { sqlite3_close(db_); }

void Store::run(const char* sql) {
    if (sqlite3_exec(db_, sql, nullptr, nullptr, nullptr) != SQLITE_OK) throw std::runtime_error(sqlite3_errmsg(db_));
}

std::optional<Item> Store::item(const std::string& sku) {
    Query q(db_, "SELECT on_hand, average_cost_cents, list_price_cents, reorder_level, moves FROM items WHERE sku = ?");
    if (!q.with(sku).next()) return std::nullopt;
    return Item{sku, q.number(0), q.number(1), q.number(2), q.number(3), q.number(4)};
}

bool Store::booked(const std::string& move_id) {
    return Query(db_, "SELECT 1 FROM moves WHERE move_id = ?").with(move_id).next();
}

void Store::save(const Item& item) {
    Query(db_, "UPDATE items SET on_hand = ?, average_cost_cents = ?, list_price_cents = ?, moves = ? WHERE sku = ?")
        .with(item.on_hand).with(item.average_cost_cents).with(item.list_price_cents).with(item.moves).with(item.sku).next();
}

void Store::save(const Move& move) {
    Query(db_, "INSERT INTO moves (move_id, sku, action, status, reason_code, quantity, value_cents, label, note) VALUES (?,?,?,?,?,?,?,?,?)")
        .with(move.move_id).with(move.sku).with(move.action).with(move.status).with(move.reason_code).with(move.quantity)
        .with(move.value_cents).with(move.label).with(move.note).next();
}
