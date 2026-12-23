"""What an HTML page says and sends: its words, tooltips, links and forms.

Two servers may write the same page in different ways: other tags, other classes, other spaces. What a person reads on
it and where a click or a form leads is the app's behaviour. How it looks is compared in the browser.
"""

from __future__ import annotations

from functools import lru_cache
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin

_NOT_SHOWN = {"script", "style", "template", "noscript"}
# These stand in a line of text: "<b>3</b> days" and "3 days" read the same.
_IN_LINE = {"a", "abbr", "b", "code", "em", "i", "label", "mark", "s", "small", "span", "strong", "sub", "sup", "time", "u"}
_CHOSEN = {"checkbox": "checked", "radio": "checked"}


class _Page(HTMLParser):
    def __init__(self, path: str) -> None:
        super().__init__(convert_charrefs=True)
        self._path = path
        self._skip = 0
        self._words: list[str] = []
        self._into = self._words  # what is read now: the page, its title, or the text of a field
        self._title: list[str] = []
        self._tooltips: list[str] = []
        self._links: list[str] = []
        self._fields: list[Any] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _NOT_SHOWN:
            self._skip += 1
            return
        if self._skip:
            return
        self._break(tag)
        has = {name: value or "" for name, value in attrs}
        if has.get("title"):
            self._tooltips.append(" ".join(has["title"].split()))
        off = {"off": True} if "disabled" in has else {}
        if tag == "title" and not self._title:
            self._into = self._title
        elif tag == "a" and "href" in has:
            self._links.append(urljoin(self._path, has["href"]))
        elif tag == "form":
            self._fields.append({"form": has.get("method", "get").upper(), "to": urljoin(self._path, has.get("action", ""))})
        elif tag == "input":
            kind = has.get("type", "text").lower()
            chosen = {"chosen": "checked" in has} if kind in _CHOSEN else {}
            self._fields.append({"field": has.get("name", ""), "kind": kind, "value": has.get("value", ""),
                                 "hint": has.get("placeholder", ""), **chosen, **off})
        elif tag in {"select", "textarea", "button"}:
            self._fields.append({"field": has.get("name", ""), "kind": tag, "value": has.get("value", ""), **off})
            if tag == "textarea":
                self._into = []
        elif tag == "option":
            self._fields.append({"option": has.get("value"), "chosen": "selected" in has, **off})

    def _break(self, tag: str) -> None:
        if tag not in _IN_LINE and self._into is self._words:
            self._words.append(" ")

    def handle_endtag(self, tag: str) -> None:
        self._break(tag)
        if tag in _NOT_SHOWN:
            self._skip = max(0, self._skip - 1)
        elif tag == "textarea" and self._into is not self._words:
            self._fields[-1]["value"] = "".join(self._into)
            self._into = self._words
        elif tag == "title":
            self._into = self._words

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self._into.append(data)

    def read(self) -> dict[str, Any]:
        def text(parts: list[str]) -> str:
            return " ".join("".join(parts).split())

        return {"title": text(self._title), "words": text(self._words), "tooltips": self._tooltips, "links": self._links,
                "forms": self._fields}


@lru_cache(maxsize=4096)  # a check reads every stored message again after each request
def shown(html: str, path: str = "/") -> dict[str, Any]:
    """``path`` is the page's own address: a link can be relative to it. The answer is shared: do not change it."""
    page = _Page(path)
    page.feed(html)
    page.close()
    return page.read()
