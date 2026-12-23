import { averageCost, changePercent, repriced } from "./costing.js";
import { normalSku, shelfLabel } from "./label.js";

const MOST_UNITS = 1_000_000;
const LONGEST_NOTE = 40; // bytes

function shortened(note) {
  const bytes = Buffer.from(note);
  if (bytes.length <= LONGEST_NOTE) return note;
  let end = LONGEST_NOTE;
  while (end > 0 && (bytes[end] & 0xc0) === 0x80) end -= 1;
  return bytes.toString("utf8", 0, end);
}

const actions = {
  RECEIVE(item, move, { unit_cost_cents: cost = -1 }) {
    if (move.quantity <= 0) return "BAD_QUANTITY";
    if (cost < 0) return "BAD_COST";
    if (item.on_hand + move.quantity > MOST_UNITS) return "SHELF_FULL";
    item.average_cost_cents = averageCost(item.on_hand, item.average_cost_cents, move.quantity, cost);
    item.on_hand += move.quantity;
    move.value_cents = move.quantity * cost;
  },
  SHIP(item, move) {
    if (move.quantity <= 0) return "BAD_QUANTITY";
    if (move.quantity > item.on_hand) return "NOT_ENOUGH_STOCK";
    item.on_hand -= move.quantity;
    move.value_cents = move.quantity * item.list_price_cents;
  },
  ADJUST(item, move, { delta = 0, note = "" }) {
    move.quantity = delta;
    if (delta === 0) return "NOTHING_TO_ADJUST";
    if (item.on_hand + delta < 0) return "NOT_ENOUGH_STOCK";
    item.on_hand += delta;
    move.value_cents = delta * item.average_cost_cents;
    move.note = shortened(note);
  },
  REPRICE(item, move, { percent = 0 }) {
    if (percent < -90 || percent > 200) return "BAD_PERCENT";
    const before = item.list_price_cents;
    item.list_price_cents = repriced(before, percent);
    move.quantity = 0;
    move.value_cents = item.list_price_cents - before;
  },
};

export function book(db, input) {
  const move = { move_id: input.move_id, sku: normalSku(input.sku), action: input.action, quantity: input.quantity ?? 0, value_cents: 0, note: "" };
  move.label = shelfLabel(move.sku, move.move_id);
  const item = db.prepare("SELECT * FROM items WHERE sku = ?").get(move.sku);
  const before = item?.on_hand ?? 0;
  const known = db.prepare("SELECT 1 FROM moves WHERE move_id = ?").get(move.move_id);
  let refused;
  if (known) refused = "ALREADY_BOOKED";
  else if (!item) refused = "UNKNOWN_SKU";
  else refused = Object.hasOwn(actions, move.action) ? actions[move.action](item, move, input) : "UNKNOWN_ACTION";
  const status = refused ? "REFUSED" : "BOOKED";
  const reason = refused ?? "OK";
  if (!known) {
    db.exec("BEGIN");
    if (!refused) {
      db.prepare("UPDATE items SET on_hand = ?, average_cost_cents = ?, list_price_cents = ?, moves = moves + 1 WHERE sku = ?")
        .run(item.on_hand, item.average_cost_cents, item.list_price_cents, item.sku);
    }
    db.prepare("INSERT INTO moves (move_id, sku, action, status, reason_code, quantity, value_cents, label, note) VALUES (?,?,?,?,?,?,?,?,?)")
      .run(move.move_id, move.sku, move.action, status, reason, move.quantity, move.value_cents, move.label, move.note);
    db.exec("COMMIT");
  }
  const onHand = item?.on_hand ?? 0;
  return {
    move_id: move.move_id, sku: move.sku, status, reason_code: reason, on_hand: onHand,
    average_cost_cents: item?.average_cost_cents ?? 0, list_price_cents: item?.list_price_cents ?? 0, value_cents: move.value_cents,
    change_percent: changePercent(before, onHand), label: move.label, low_stock: Boolean(item && onHand < item.reorder_level),
  };
}
