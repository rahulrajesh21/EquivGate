#pragma once
#include <cstdint>
#include <string>

int64_t average_cost(int64_t on_hand, int64_t average_cents, int64_t received, int64_t unit_cost_cents);
int64_t repriced(int64_t price_cents, int64_t percent);
std::string change_percent(int64_t before, int64_t after);
