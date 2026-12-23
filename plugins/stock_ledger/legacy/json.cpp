#include "json.hpp"

#include <cstdio>
#include <stdexcept>

namespace {
struct Reader {
    const std::string& s;
    size_t at = 0;

    void space() { while (at < s.size() && (s[at] == ' ' || s[at] == '\t' || s[at] == '\r')) at++; }
    char peek() { space(); return at < s.size() ? s[at] : '\0'; }
    void expect(char c) {
        if (peek() != c) throw std::runtime_error(std::string("bad JSON: expected ") + c + " in " + s);
        at++;
    }
    static void utf8(std::string& out, unsigned c) {
        if (c < 0x80) out += char(c);
        else if (c < 0x800) { out += char(0xC0 | c >> 6); out += char(0x80 | (c & 63)); }
        else if (c < 0x10000) { out += char(0xE0 | c >> 12); out += char(0x80 | (c >> 6 & 63)); out += char(0x80 | (c & 63)); }
        else { out += char(0xF0 | c >> 18); out += char(0x80 | (c >> 12 & 63)); out += char(0x80 | (c >> 6 & 63)); out += char(0x80 | (c & 63)); }
    }
    unsigned hex() { unsigned c = std::stoul(s.substr(at, 4), nullptr, 16); at += 4; return c; }
    std::string string() {
        expect('"');
        std::string out;
        while (at < s.size() && s[at] != '"') {
            char c = s[at++];
            if (c != '\\') { out += c; continue; }
            switch (c = s.at(at++)) {
                case 'n': out += '\n'; break;
                case 't': out += '\t'; break;
                case 'r': out += '\r'; break;
                case 'b': out += '\b'; break;
                case 'f': out += '\f'; break;
                case 'u': {
                    unsigned code = hex();
                    if (code >= 0xD800 && code < 0xDC00) { at += 2; code = 0x10000 + ((code - 0xD800) << 10) + (hex() - 0xDC00); }
                    utf8(out, code);
                    break;
                }
                default: out += c;
            }
        }
        expect('"');
        return out;
    }
    int64_t number() {
        size_t used = 0;
        int64_t value = std::stoll(s.substr(at), &used);
        at += used;
        return value;
    }
};
}  // namespace

Json Json::parse(const std::string& text) {
    Json out;
    Reader in{text};
    in.expect('{');
    while (in.peek() != '}') {
        std::string key = in.string();
        in.expect(':');
        if (in.peek() == '"') out.values_[key] = {true, in.string(), 0};
        else out.values_[key] = {false, "", in.number()};
        if (in.peek() == ',') in.at++;
    }
    return out;
}

std::string Json::text(const std::string& key) const {
    auto found = values_.find(key);
    return found == values_.end() ? "" : found->second.text;
}

int64_t Json::number(const std::string& key, int64_t missing) const {
    auto found = values_.find(key);
    return found == values_.end() || found->second.is_text ? missing : found->second.number;
}

std::string Json::quote(const std::string& value) {
    std::string out = "\"";
    for (unsigned char c : value) {
        if (c == '"' || c == '\\') { out += '\\'; out += char(c); }
        else if (c < 0x20) { char code[8]; std::snprintf(code, sizeof code, "\\u%04x", c); out += code; }
        else out += char(c);
    }
    return out + "\"";
}
