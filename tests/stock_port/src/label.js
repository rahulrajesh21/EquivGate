export const normalSku = (typed) => typed.replaceAll(" ", "").replace(/[a-z]/g, (c) => c.toUpperCase());

// FNV-1a with 32-bit numbers that wrap around.
export function shelfLabel(sku, moveId) {
  let hash = 2166136261;
  for (const byte of Buffer.from(`${sku}|${moveId}`)) hash = Math.imul(hash ^ byte, 16777619) >>> 0;
  return `${String.fromCharCode(65 + (hash % 26))}-${hash.toString(16).toUpperCase().padStart(8, "0")}`;
}
