#pragma once
#include <cstdint>
#include <map>
#include <string>

// The little JSON the ledger needs: flat objects of strings and whole numbers.
class Json {
public:
    static Json parse(const std::string& text);
    std::string text(const std::string& key) const;                         // "" when missing
    int64_t number(const std::string& key, int64_t missing = 0) const;
    bool has(const std::string& key) const { return values_.count(key) > 0; }
    static std::string quote(const std::string& value);

private:
    struct Value { bool is_text; std::string text; int64_t number; };
    std::map<std::string, Value> values_;
};
