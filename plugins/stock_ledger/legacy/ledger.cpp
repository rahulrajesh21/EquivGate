#include "ledger.hpp"

#include <sstream>

#include "costing.hpp"
#include "label.hpp"

namespace {
const int64_t MOST_UNITS = 1000000;
const size_t LONGEST_NOTE = 40;  // bytes, the width of the old printer

std::string shortened(const std::string& note) {
    if (note.size() <= LONGEST_NOTE) return note;
    size_t end = LONGEST_NOTE;
    while (end > 0 && (note[end] & 0xC0) == 0x80) end--;  // never half a letter
    return note.substr(0, end);
}

// Applies the action to the item, or says why it cannot.
std::string apply(Item& item, Move& move, const Json& in) {
    if (move.action == "RECEIVE") {
        int64_t cost = in.number("unit_cost_cents", -1);
        if (move.quantity <= 0) return "BAD_QUANTITY";
        if (cost < 0) return "BAD_COST";
        if (item.on_hand + move.quantity > MOST_UNITS) return "SHELF_FULL";
        item.average_cost_cents = average_cost(item.on_hand, item.average_cost_cents, move.quantity, cost);
        item.on_hand += move.quantity;
        move.value_cents = move.quantity * cost;
    } else if (move.action == "SHIP") {
        if (move.quantity <= 0) return "BAD_QUANTITY";
        if (move.quantity > item.on_hand) return "NOT_ENOUGH_STOCK";
        item.on_hand -= move.quantity;
        move.value_cents = move.quantity * item.list_price_cents;
    } else if (move.action == "ADJUST") {
        move.quantity = in.number("delta");
        if (move.quantity == 0) return "NOTHING_TO_ADJUST";
        if (item.on_hand + move.quantity < 0) return "NOT_ENOUGH_STOCK";
        item.on_hand += move.quantity;
        move.value_cents = move.quantity * item.average_cost_cents;
        move.note = shortened(in.text("note"));
    } else if (move.action == "REPRICE") {
        int64_t percent = in.number("percent");
        if (percent < -90 || percent > 200) return "BAD_PERCENT";
        int64_t before = item.list_price_cents;
        item.list_price_cents = repriced(before, percent);
        move.quantity = 0;
        move.value_cents = item.list_price_cents - before;
    } else {
        return "UNKNOWN_ACTION";
    }
    return "";
}
}  // namespace

std::string book(Store& store, const Json& in) {
    Move move;
    move.move_id = in.text("move_id");
    move.sku = normal_sku(in.text("sku"));
    move.action = in.text("action");
    move.quantity = in.number("quantity");
    move.label = shelf_label(move.sku, move.move_id);

    std::optional<Item> item = store.item(move.sku);
    int64_t before = item ? item->on_hand : 0;
    std::string refused = store.booked(move.move_id) ? "ALREADY_BOOKED" : !item ? "UNKNOWN_SKU" : apply(*item, move, in);
    move.status = refused.empty() ? "BOOKED" : "REFUSED";
    move.reason_code = refused.empty() ? "OK" : refused;

    if (refused != "ALREADY_BOOKED") {
        store.run("BEGIN");
        if (refused.empty()) {
            item->moves += 1;
            store.save(*item);
        }
        store.save(move);
        store.run("COMMIT");
    }
    int64_t on_hand = item ? item->on_hand : 0;
    std::ostringstream out;
    out << "{\"move_id\": " << Json::quote(move.move_id) << ", \"sku\": " << Json::quote(move.sku)
        << ", \"status\": \"" << move.status << "\", \"reason_code\": \"" << move.reason_code << "\""
        << ", \"on_hand\": " << on_hand << ", \"average_cost_cents\": " << (item ? item->average_cost_cents : 0)
        << ", \"list_price_cents\": " << (item ? item->list_price_cents : 0) << ", \"value_cents\": " << move.value_cents
        << ", \"change_percent\": \"" << change_percent(before, on_hand) << "\", \"label\": \"" << move.label << "\""
        << ", \"low_stock\": " << (item && on_hand < item->reorder_level ? "true" : "false") << "}";
    return out.str();
}
