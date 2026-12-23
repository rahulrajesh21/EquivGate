#include "label.hpp"

#include <cstdint>
#include <cstdio>

// People type "ab-1 " for AB-1. Only a to z change.
std::string normal_sku(const std::string& typed) {
    std::string out;
    for (char c : typed) {
        if (c == ' ') continue;
        out += c >= 'a' && c <= 'z' ? char(c - 'a' + 'A') : c;
    }
    return out;
}

// A short code for the sticker: FNV-1a over the bytes of both names.
std::string shelf_label(const std::string& sku, const std::string& move_id) {
    uint32_t hash = 2166136261u;
    for (unsigned char c : sku + "|" + move_id) hash = (hash ^ c) * 16777619u;
    char text[16];
    std::snprintf(text, sizeof text, "%c-%08X", 'A' + hash % 26, hash);
    return text;
}
