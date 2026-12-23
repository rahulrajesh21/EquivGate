"use strict";
// The old app on an empty database: it makes its tables first. Used by make_baseline.py only.
exports.createServer = (dbPath) => {
  const server = require("../legacy/server").createServer(dbPath);
  const made = require("../legacy/app").get("db_model").sequelize.sync();
  const listen = server.listen.bind(server);
  server.listen = (...args) => made.then(() => listen(...args));
  return server;
};
