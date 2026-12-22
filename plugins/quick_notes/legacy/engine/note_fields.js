"use strict";

const { countWords, readingMinutes, makePreview, findTags } = require("./text_stats");

// The columns of a note that follow from its title and text.
function describe(title, body) {
  const words = countWords(body);
  return {
    title,
    body,
    preview: makePreview(body),
    tags: findTags(body).join(","),
    word_count: words,
    reading_minutes: readingMinutes(words),
  };
}

module.exports = { describe };
