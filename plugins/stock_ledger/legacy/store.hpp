#pragma once
#include <cstdint>
#include <optional>
#include <string>

struct sqlite3;

struct Item {
    std::string sku;
    int64_t on_hand, average_cost_cents, list_price_cents, reorder_level, moves;
};

struct Move {
    std::string move_id, sku, action, status, reason_code, label, note;
    int64_t quantity = 0, value_cents = 0;
};

class Store {
public:
    explicit Store(const std::string& path);
    ~Store();
    std::optional<Item> item(const std::string& sku);
    bool booked(const std::string& move_id);
    void save(const Item& item);
    void save(const Move& move);
    void run(const char* sql);

private:
    sqlite3* db_ = nullptr;
};
