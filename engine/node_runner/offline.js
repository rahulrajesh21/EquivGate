"use strict";
// The old app must not reach anything but itself: no mail server, no payment service, no database that is in use. Every
// connection of Node (http, https, tls, fetch, ...) begins in one of these. See engine/offline.py for the programs it starts.

const net = require("net");
const dgram = require("dgram");

const refused = (what) => Object.assign(new Error(`connect EPERM ${what}: a check has no network`), { code: "EPERM", errno: -1, syscall: "connect" });

module.exports = (port) => {
  const connect = net.Socket.prototype.connect;
  net.Socket.prototype.connect = function (...args) {
    const first = Array.isArray(args[0]) ? args[0][0] : args[0]; // net.connect() puts them in an array before
    const to = first !== null && typeof first === "object" ? first
      : typeof first === "string" && !/^\d+$/.test(first) ? { path: first }
      : { port: first, host: typeof args[1] === "string" ? args[1] : undefined };
    const self = port && !to.path && Number(to.port) === Number(port) && ["localhost", "127.0.0.1", undefined].includes(to.host);
    if (self) return connect.apply(this, args);
    this.connecting = true;
    process.nextTick(() => this.destroy(refused(to.path || `${to.host || "localhost"}:${to.port}`)));
    return this;
  };
  dgram.Socket.prototype.connect = dgram.Socket.prototype.send = function (...args) {
    const done = args.findLast((arg) => typeof arg === "function");
    process.nextTick(() => (done ? done(refused("udp")) : this.emit("error", refused("udp"))));
  };
};
