// The stock ledger in JavaScript: the same command line as the C++ program in plugins/stock_ledger/legacy.
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import { book } from "./src/ledger.js";

if (!process.env.STOCK_DB) {
  console.error("STOCK_DB is not set");
  process.exit(2);
}
const db = new DatabaseSync(process.env.STOCK_DB);
for (const line of readFileSync(0, "utf8").split("\n")) {
  if (line) console.log(JSON.stringify(book(db, JSON.parse(line))));
}
db.close();
