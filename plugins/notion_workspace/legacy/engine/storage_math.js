"use strict";

function roundHalfEvenKb(bytes) {
  const safe = Math.max(0, Math.trunc(Number(bytes)));
  let hundredths = Math.floor(safe / 10);
  const rem = safe % 10;
  if (rem > 5 || (rem === 5 && hundredths % 2 !== 0)) {
    hundredths += 1;
  }
  return hundredths;
}

function formatKb(hundredths) {
  const whole = Math.floor(hundredths / 100);
  const frac = String(hundredths % 100).padStart(2, "0");
  return `${whole}.${frac}`;
}

function parseKb(value) {
  const text = String(value || "0.00").trim();
  const [whole, frac = ""] = text.split(".");
  return Number(whole) * 100 + Number(frac.padEnd(2, "0").slice(0, 2));
}

function addKb(existingStr, deltaHundredths) {
  return formatKb(parseKb(existingStr) + deltaHundredths);
}

module.exports = {
  roundHalfEvenKb,
  formatKb,
  parseKb,
  addKb,
};
