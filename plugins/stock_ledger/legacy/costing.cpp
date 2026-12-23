#include "costing.hpp"

#include <cmath>
#include <cstdio>

// Weighted average, in whole cents.
int64_t average_cost(int64_t on_hand, int64_t average_cents, int64_t received, int64_t unit_cost_cents) {
    return (on_hand * average_cents + received * unit_cost_cents) / (on_hand + received);
}

int64_t repriced(int64_t price_cents, int64_t percent) {
    return price_cents + price_cents * percent / 100;
}

// How much the stock changed, in percent with one decimal; "new" when there was none.
std::string change_percent(int64_t before, int64_t after) {
    if (before == 0) return after == 0 ? "0.0" : "new";
    char text[32];
    std::snprintf(text, sizeof text, "%.1f", 100.0 * double(after - before) / double(before));
    return text;
}
