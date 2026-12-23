// Reads movements, one JSON object per line, and prints what became of each.
#include <cstdlib>
#include <iostream>
#include <string>

#include "json.hpp"
#include "ledger.hpp"

int main() {
    const char* path = std::getenv("STOCK_DB");
    if (path == nullptr) {
        std::cerr << "STOCK_DB is not set\n";
        return 2;
    }
    try {
        Store store(path);
        std::string line;
        while (std::getline(std::cin, line)) {
            if (line.empty()) continue;
            std::cout << book(store, Json::parse(line)) << "\n";
        }
    } catch (const std::exception& problem) {
        std::cerr << problem.what() << "\n";
        return 1;
    }
    return 0;
}
