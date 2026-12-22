"use strict";

const WORDS_PER_MINUTE = 200;
const PREVIEW_LENGTH = 60;

function countWords(body) {
  const text = body.trim();
  return text === "" ? 0 : text.split(/\s+/).length;
}

// Minutes with one decimal, for example "0.5".
function readingMinutes(words) {
  return (Math.round((words / WORDS_PER_MINUTE) * 10) / 10).toFixed(1);
}

// The first characters of the text on one line. An emoji counts as one character here.
function makePreview(body) {
  const line = body.replace(/\s+/g, " ").trim();
  const chars = Array.from(line);
  return chars.length <= PREVIEW_LENGTH ? line : chars.slice(0, PREVIEW_LENGTH).join("").trimEnd() + "…";
}

// "#Work and #home-office" gives ["home-office", "work"].
function findTags(body) {
  const found = new Set();
  for (const match of body.matchAll(/(^|\s)#([a-z0-9][a-z0-9_-]*)/gi)) found.add(match[2].toLowerCase());
  return [...found].sort();
}

module.exports = { countWords, readingMinutes, makePreview, findTags };
