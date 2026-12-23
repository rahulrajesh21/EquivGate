"use strict";
/**
 * Starts TimeOff.Management on this computer:
 *   TIMEOFF_PORT=4500 TIMEOFF_DB_PATH=data/timeoff.db node legacy/server.js
 *
 * The app itself (app.js, lib, views, public) is unchanged. This file only tells it which database file to use.
 */
const http = require("http");
const path = require("path");

function createServer(dbPath) {
  // The app reads this file when it opens the database; it gets the same object.
  Object.assign(require("./config/db.json").development, { dialect: "sqlite", storage: path.resolve(dbPath) });
  process.chdir(__dirname); // the app looks for its views in the current folder
  return http.createServer(require("./app"));
}

if (require.main === module) {
  const port = Number(process.env.TIMEOFF_PORT || 4500);
  createServer(process.env.TIMEOFF_DB_PATH || "data/timeoff.db").listen(port, "127.0.0.1", () => {
    console.log(`TimeOff.Management: http://127.0.0.1:${port}`);
  });
}

module.exports = { createServer };
