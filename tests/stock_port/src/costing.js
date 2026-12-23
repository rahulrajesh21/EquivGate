// C++ drops the fraction of a whole-number division, towards zero.
export const averageCost = (onHand, average, received, cost) => Math.trunc((onHand * average + received * cost) / (onHand + received));

export const repriced = (price, percent) => price + Math.trunc((price * percent) / 100);

// printf("%.1f") rounds an exact half to the even digit, toFixed away from zero. With one decimal only .25 shows it.
export function changePercent(before, after) {
  if (before === 0) return after === 0 ? "0.0" : "new";
  const percent = (100 * (after - before)) / before;
  const text = percent.toFixed(1);
  return Math.abs(percent) % 1 === 0.25 ? `${text.slice(0, -1)}2` : text;
}
