# Stock ledger

Books stock movements for a small warehouse. It reads one movement per line from standard input, as JSON, and prints
one result per line, as JSON. The database is the SQLite file named by `STOCK_DB`.

    c++ -std=c++17 -O1 -o stock *.cpp -lsqlite3
    STOCK_DB=stock.db ./stock < movements.jsonl

Actions: `RECEIVE` (`quantity`, `unit_cost_cents`), `SHIP` (`quantity`), `ADJUST` (`delta`, `note`) and `REPRICE`
(`percent`).
