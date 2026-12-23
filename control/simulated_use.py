"""An activity log of the old app made by simulated people, for when nobody can use it while it is recorded.

They use the old web app as a browser without scripts would: they sign in, read the page they got, follow one of its links or
fill in one of its forms, and go on from the answer. Some only visit, some follow a link in a message the app sent them, some
mistype an address or a password. Who finds something new comes back more often. So the app itself says what can be done, and nobody writes the
actions by hand. What was used least so far is the most likely next. Everything goes through ``control.recordings.Recorder``,
and a check replays it like real use, marked as simulated. There is no AI in it: the same seed gives the same people.

Their passwords are made up, so they are recorded as they are. The project file says who they are, in ``web.use``. A page that a script builds has no links or forms to read, so what
scripts ask for has to be named there too (``asks``).
"""

from __future__ import annotations

import http.client
import random
import re
import shutil
import sqlite3
import tempfile
from collections import Counter
from contextlib import closing
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode, urljoin, urlsplit

from control.recordings import MAX_ACTIONS, PASSWORD_FIELD, Recorder, Recording, RecordingError, keep_cookie, recordings, remove
from control.web_check import OldServer, WebSpec
from engine.plugins import import_object
from engine.project import Project

PASSWORD = "Made-up-password-0"  # everybody's, at the start
AT_ONCE = 3  # people who use the app at the same time
MAX_STOPS = 5  # times the old app may crash in one day before it is given up
NOTHING_TO_DO = ("The simulated people found nothing to do: there are no links or forms in the old app's HTML, or nobody could sign in. Name "
                 "what its scripts ask for in web.use.asks, or record people who use it")
SIGN_OUT = re.compile(r"(log|sign)-?(out|off)", re.I)
FIRST_NAMES = ["Zoë", "Liam", "Åsa", "Noah", "Priya", "Łukasz", "Mary Ann", "José", "Emma", "Özge", "Tom", "Chloé"]
LAST_NAMES = ["O'Brien", "Müller", "Singh", "Kowalska", "van den Berg", "García-López", "Smith", "Østergaard", "Lee", "Çelik"]
WORDS = ["Thanks!", "As we discussed", "See you on Monday 😊", "Q1 & Q2", "3 p.m., Dr. O'Brien", "Neue Straße 5", "tbc", "Please have a look"]


@dataclass
class Field:
    name: str
    kind: str  # an input's type, "select" or "textarea"
    value: str = ""
    chosen: bool = False
    required: bool = False
    date_format: str = ""
    options: list[tuple[str, bool]] = field(default_factory=list)  # the value, and whether it is chosen
    many: bool = False


@dataclass
class Form:
    method: str
    action: str
    name: str = ""
    multipart: bool = False
    fields: list[Field] = field(default_factory=list)
    buttons: list[tuple[str, str]] = field(default_factory=list)


class Page(HTMLParser):
    """The links of a page and its forms, with everything a browser would send."""

    def __init__(self, address: str, html: str) -> None:
        super().__init__(convert_charrefs=True)
        self.address, self.html = address, html
        self.links: list[str] = []
        self.forms: list[Form] = []
        self._form: Form | None = None
        self._elsewhere: list[tuple[str, Field | tuple[str, str]]] = []  # what names its form, which may come later
        self._select: Field | None = None
        self._option: list[str] | None = None
        self._text: Field | None = None
        self.feed(html)
        self.close()
        for name, part in self._elsewhere:
            for form in self.forms:
                if form.name == name:
                    (form.buttons if isinstance(part, tuple) else form.fields).append(part)  # type: ignore[arg-type]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        has = {name: value or "" for name, value in attrs}
        if tag == "a" and has.get("href"):
            self.links.append(has["href"])
        elif tag == "form":
            self._form = Form(has.get("method", "get").upper(), has.get("action", ""), has.get("id", ""), "multipart" in has.get("enctype", ""))
            self.forms.append(self._form)
        elif tag == "option" and self._select:
            self._end_option()
            if "disabled" not in has:
                self._select.options.append((has.get("value", ""), "selected" in has))
                self._option = None if "value" in has else []
        elif tag in {"input", "select", "textarea", "button"} and "disabled" not in has:
            kind = has.get("type", "submit" if tag == "button" else "text").lower() if tag in {"input", "button"} else tag
            if kind in {"submit", "image"}:
                self._add(has, (has.get("name", ""), has.get("value", "")))
            elif kind not in {"button", "reset"}:
                part = Field(has.get("name", ""), kind, has.get("value", "on" if kind in {"checkbox", "radio"} else ""), "checked" in has,
                             "required" in has, has.get("data-date-format", ""), many="multiple" in has)
                self._add(has, part)
                self._select = part if tag == "select" else self._select
                self._text = part if tag == "textarea" else self._text

    def _add(self, has: Mapping[str, str], part: Field | tuple[str, str]) -> None:
        if has.get("form"):
            self._elsewhere.append((has["form"], part))
        elif self._form and (isinstance(part, tuple) or part.name):
            (self._form.buttons if isinstance(part, tuple) else self._form.fields).append(part)  # type: ignore[arg-type]

    def _end_option(self) -> None:
        if self._select and self._option is not None:
            self._select.options[-1] = " ".join("".join(self._option).split()), self._select.options[-1][1]
        self._option = None

    def handle_endtag(self, tag: str) -> None:
        if tag in {"option", "select"}:
            self._end_option()
        if tag == "form":
            self._form = None
        elif tag == "select":
            self._select = None
        elif tag == "textarea":
            self._text = None

    def handle_data(self, data: str) -> None:
        if self._option is not None:
            self._option.append(data)
        elif self._text:
            self._text.value += data


@dataclass
class Person:
    account: str
    passwords: list[str]  # the newest last: whether the app took a change is seen at the next sign-in
    finds: float = 3  # how much new the last session found


@dataclass(frozen=True)
class Use:
    """``web.use`` of the project file."""

    people: list[Person]
    days: list[datetime]
    words: list[str]
    files: dict[str, list[dict[str, str]]]  # a file field's name: files to choose from, each with name, type and text
    asks: list[dict[str, Any]]  # {find: a pattern in the page, ask: an address with {} for what it found, method, headers}
    never: list[re.Pattern[str]]  # patterns of "METHOD address"
    rarely: list[re.Pattern[str]]  # once, and then hardly ever
    keep: list[str] = field(default_factory=list)  # fields nobody changes
    mail: dict[str, str] | None = None  # the table with the messages the app sent: {table, to, text, site}

    @classmethod
    def of(cls, project: Project, spec: WebSpec) -> "Use":
        cfg = project.config["web"].get("use") or {}
        try:
            days = [d if isinstance(d, datetime) else datetime.fromisoformat(str(d)) for d in cfg.get("days") or []]
            days = [d if d.tzinfo else d.replace(tzinfo=UTC) for d in days]
            asks = [{"method": "GET", **one, "find": re.compile(one["find"]).pattern, "ask": one["ask"]} for one in cfg.get("asks") or []]
            return cls([Person(str(account), [PASSWORD]) for account in cfg.get("people") or []],
                       days if spec.now is not None and days else [datetime.now(UTC) if spec.now is None else datetime.fromtimestamp(spec.now, UTC)],
                       list(cfg.get("words") or WORDS), dict(cfg.get("files") or {}), asks,
                       [re.compile(p) for p in cfg.get("never") or []], [re.compile(p) for p in cfg.get("rarely") or []],
                       list(cfg.get("keep") or []), {key: str(cfg["mail"][key]) for key in ("table", "to", "text", "site")} if cfg.get("mail") else None)
        except (KeyError, TypeError, ValueError, re.error) as exc:
            raise RecordingError(f"{project.id}: web.use in the project file is not right ({type(exc).__name__}: {exc})") from exc


class _Filler:
    """What somebody types into a form."""

    def __init__(self, rng: random.Random, use: Use, today: date) -> None:
        self._rng, self._use, self._today = rng, use, today
        self.chosen: Counter[tuple[str, str]] = Counter()  # how often each option of a field was chosen

    def untried(self, form: Form) -> float:
        """How much of what can be chosen in a form nobody has chosen yet: 0 to 1."""
        options = [(one.name, value) for one in form.fields if _is_choice(one) for value, _ in one.options]
        return sum(1 for one in options if not self.chosen[one]) / len(options) if options else 0

    def fill(self, form: Form) -> tuple[list[tuple[str, str]], dict[str, dict[str, str]]] | None:
        """The fields and files to send, or None when it takes a file that the project does not have."""
        rng = self._rng
        filled = sum(1 for f in form.fields if f.kind != "hidden" and (f.value or f.options))
        change = min(0.5, 3 / max(filled, 1))  # of a long form with old values, only a few are changed
        about_a_person = any(f.kind == "email" or "mail" in f.name.lower() for f in form.fields)
        fresh = not any(f.value for f in form.fields if f.kind not in {"hidden", "select", "checkbox", "radio"})  # something new, not a change
        password = f"{rng.choice(['Harbour', 'Maple', 'Tuesday'])}-{rng.randrange(1000, 9999)}"
        new_password = any(f.kind == "password" and f.required for f in form.fields) or rng.random() < (0.8 if fresh else 0.1)
        out: list[tuple[str, str]] = []
        files: dict[str, dict[str, str]] = {}
        before: date | None = None
        radios: dict[str, list[Field]] = {}
        for one in form.fields:
            kind, value = one.kind, one.value
            if one.name in self._use.keep and kind != "file":
                out += [(one.name, value)] if kind not in {"checkbox", "radio"} or one.chosen else []
            elif kind == "file":
                if not self._use.files.get(one.name):
                    return None
                files[one.name] = rng.choice(self._use.files[one.name])
            elif kind == "password" or PASSWORD_FIELD.search(one.name):
                out.append((one.name, password if new_password else ""))
            elif kind == "hidden":
                out.append((one.name, value))
            elif kind == "radio":
                radios.setdefault(one.name, []).append(one)
            elif kind == "checkbox":
                if one.chosen != (rng.random() < change / 2):
                    out.append((one.name, value))
            elif kind == "select":
                out += [(one.name, option) for option in self._options(one, change)]
            elif one.date_format or kind in {"date", "month"}:
                pattern = _date_format(one.date_format or {"date": "yyyy-mm-dd", "month": "yyyy-mm"}[kind])
                was = _read_date(value, pattern)
                day = was
                if (was and rng.random() < max(change, 0.5)) or (not was and (one.required or rng.random() < 0.6)):
                    day = self._day(before)
                elif was and before and was < before:  # as date pickers do it
                    day = before
                before = day or before
                out.append((one.name, day.strftime(pattern) if day else value))
            else:
                keep = value and rng.random() > change or not value and not one.required and rng.random() < 0.3
                out.append((one.name, value if keep else self._text(one, about_a_person, len(form.fields) < 3)))
        for name, choices in radios.items():
            now = next((c for c in choices if c.chosen), None)
            picked = now if now and rng.random() > change else rng.choice(choices)
            out.append((name, picked.value))
        return out, files

    def _options(self, one: Field, change: float) -> list[str]:
        if not one.options:
            return []
        chosen = [value for value, is_chosen in one.options if is_chosen]
        if one.many:
            return self._rng.sample([v for v, _ in one.options], self._rng.randint(0, min(3, len(one.options)))) if self._rng.random() < change else chosen
        picked = (chosen or [one.options[0][0]])[-1]
        if _is_choice(one):
            if self._rng.random() < max(change, 0.5):
                values = [value for value, _ in one.options]
                picked = self._rng.choices(values, [1 / (1 + self.chosen[one.name, value]) ** 2 for value in values])[0]
            self.chosen[one.name, picked] += 1
        elif self._rng.random() < change:
            picked = self._rng.choice(one.options)[0]
        return [picked]

    def _day(self, before: date | None) -> date:
        if before:  # the end of something: mostly after its start
            return before + timedelta(days=self._rng.choice([0, 0, 0, 1, 1, 2, 3, 4, 7, 14, -1]))
        return self._today + timedelta(days=self._rng.choice([0, 0, 1, 1, 2, 3, -1, -7, self._rng.randint(-60, 0), self._rng.randint(4, 120)]))

    def _text(self, one: Field, about_a_person: bool, short: bool) -> str:
        name, rng = one.name.lower(), self._rng
        if (one.kind == "email" or "mail" in name) and short and self._use.people and rng.random() < 0.7:  # who are you?
            return rng.choice(self._use.people).account
        if one.kind == "email" or "mail" in name:
            return f"{rng.choice(['zoe', 'liam', 'asa', 'priya', 'tom', 'emma'])}.{rng.randrange(100)}@example.com"
        if one.kind == "number" or re.fullmatch(r"-?\d+(\.\d+)?", one.value):
            now = float(one.value or 0)
            return f"{rng.choice([now + 1, now + 1, max(now - 1, 0), now + 5, now + 0.5, 0]):g}"
        if about_a_person and re.search(r"last|sur|family", name):
            return rng.choice(LAST_NAMES)
        if about_a_person and "name" in name:
            return rng.choice(FIRST_NAMES)
        return rng.choice(self._use.words)


def _is_choice(one: Field) -> bool:
    """A list of a few ways something can be, not a long one of countries."""
    return one.kind == "select" and not one.many and 1 < len(one.options) <= 12


_DATE_PARTS = {"yyyy": "%Y", "yy": "%y", "MM": "%B", "M": "%b", "mm": "%m", "m": "%-m", "DD": "%A", "D": "%a", "dd": "%d", "d": "%-d"}


def _date_format(picker: str) -> str:
    """A date picker's format as Python writes it."""
    return re.sub("|".join(_DATE_PARTS), lambda m: _DATE_PARTS[m[0]], picker)


def _read_date(text: str, pattern: str) -> date | None:
    try:
        return datetime.strptime(text, pattern.replace("%-", "%")).date()
    except ValueError:
        return None


class _Session:
    """One person with a browser, from the sign-in to the end."""

    def __init__(self, url: str, person: Person | None, steps: int) -> None:
        self.person, self.left = person, steps
        self.account = person.account if person else ""
        self.found = 0  # things nobody had used before
        self._host = urlsplit(url).netloc
        self._cookies: dict[str, str] = {}
        self.page = Page("/", "")

    def go(self, method: str, path: str, body: bytes = b"", kind: str = "", background: bool = False,
           more: Mapping[str, str] | None = None) -> int:
        """Ask for an address and follow where it sends on to. Returns the first status; 502: the old app has stopped."""
        first = 0
        for _ in range(6):
            conn = http.client.HTTPConnection(self._host, timeout=70)
            try:
                headers = {"Accept": "*/*", "X-Requested-With": "XMLHttpRequest"} if background else {"Accept": "text/html"}
                headers.update(more or {})
                if kind:
                    headers["Content-Type"] = kind
                if self._cookies:
                    headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self._cookies.items())
                conn.request(method, path, body or None, headers)
                got = conn.getresponse()
                data = got.read()
            finally:
                conn.close()
            first = first or got.status
            for header in got.headers.get_all("Set-Cookie") or []:
                keep_cookie(self._cookies, header)
            if got.status in {301, 302, 303, 307, 308} and (to := _inside(got.headers.get("Location", ""), path)):
                method, path, body, kind = "GET", to, b"", ""
                continue
            if not background and "text/html" in got.headers.get("Content-Type", "") and "attachment" not in got.headers.get("Content-Disposition", ""):
                self.page = Page(path, data.decode("utf-8", "replace"))
            return first
        return first


def _inside(link: str, page: str) -> str | None:
    """The address on the same server that a link leads to, or None."""
    if not link or link.startswith("#"):
        return None
    to = urlsplit(urljoin(f"http://old.app{page}", link))
    if to.scheme not in {"http", "webcal"} or to.hostname not in {"old.app", "localhost", "127.0.0.1"}:
        return None
    return quote((to.path or "/") + (f"?{to.query}" if to.query else ""), safe="/?&=%+:;,@!$'()*~[]")  # as a browser sends it


def _place(method: str, path: str) -> str:
    """What is used, whatever number it is about: GET /people/N?year."""
    address, _, query = path.partition("?")
    keys = sorted({part.partition("=")[0] for part in query.split("&") if part})
    return f"{method} {re.sub(r'(?<=/)[^/]*[0-9][^/]*', 'N', address)}" + (f"?{'&'.join(keys)}" if keys else "")


class _Office:
    """The people of one day at one address."""

    def __init__(self, url: str, use: Use, sign_in: str | None, rng: random.Random, today: date, used: Counter[str],
                 chosen: Counter[tuple[str, str]]) -> None:
        self._url, self._use, self._sign_in, self._rng, self._used = url, use, sign_in, rng, used
        self._filler = _Filler(rng, use, today)
        self._filler.chosen = chosen
        self._post: list[tuple[str, str]] = []  # links in messages nobody opened yet, and to whom they were sent
        self._read = 0  # messages
        self._refused, self._entered = 0, False  # sign-ins refused in a row, and whether anybody ever got in

    def _begin(self, here: set[str]) -> _Session:
        rng = self._rng
        others = [p for p in self._use.people if p.account not in here] if self._sign_in else []
        somebody = others or self._use.people if self._sign_in else []
        visits = bool(self._post) or rng.random() < 0.1
        person = rng.choices(somebody, [p.finds for p in somebody])[0] if somebody and not visits else None
        session = _Session(self._url, person, rng.randint(6, 18) if person else rng.randint(2, 5))
        if person is None:
            to, session.account = self._post.pop() if self._post else (self._sign_in or "/", "")
            self._ask(session, "GET", to)
            return session
        session.go("GET", self._sign_in or "/")
        for password in ([f"{person.passwords[-1]}x"] if rng.random() < 0.1 else []) + person.passwords[::-1]:  # some mistype it first
            form = next((f for f in session.page.forms if any(one.kind == "password" for one in f.fields)), None)
            if form is None:
                break
            sent = [(one.name, password if one.kind == "password" else person.account if one.kind in {"text", "email"} else one.value)
                    for one in form.fields]
            self._ask(session, form.method, _inside(form.action or session.page.address, session.page.address) or "/", urlencode(sent).encode(),
                      "application/x-www-form-urlencoded")
        self._refused = self._refused + 1 if self._signed_out(session) else 0
        self._entered |= not self._refused
        if self._refused:
            session.left = 0
        return session

    def _signed_out(self, session: _Session) -> bool:
        return session.person is not None and any(
            (_inside(f.action or session.page.address, session.page.address) or "").rstrip("/") == str(self._sign_in).rstrip("/") for f in session.page.forms)

    def _ask(self, session: _Session, method: str, path: str, body: bytes = b"", kind: str = "", background: bool = False,
             more: Mapping[str, str] | None = None) -> int:
        session.found += not self._used[_place(method, path)]
        self._used[_place(method, path)] += 1
        status = session.go(method, path, body, kind, background, more)
        if status == 502:
            raise ConnectionError(_place(method, path))
        return status

    def _choices(self, page: Page) -> list[tuple[float, Callable[[_Session], Any]]]:
        """What can be done on a page, and how likely it is: what was used less is more likely."""
        found: list[tuple[float, Callable[[_Session], Any]]] = []

        def add(method: str, path: str | None, times: float, do: Callable[[_Session, str], Any], untried: float = 0) -> None:
            if path is None or SIGN_OUT.search(path) or any(p.search(f"{method} {path}") for p in self._use.never):
                return
            used = self._used[_place(method, path)]
            seldom = 0.03 if used and any(p.search(f"{method} {path}") for p in self._use.rarely) else 1.0
            found.append((times * seldom / (1 + used * (1 - untried)) ** 2, lambda session: do(session, path)))

        links = [to for to in dict.fromkeys(_inside(link, page.address) for link in page.links) if to]
        alike = Counter(_place("GET", to) for to in links)
        for to in links:
            add("GET", to, 1 / alike[_place("GET", to)], lambda session, path: self._ask(session, "GET", path))
        places = Counter(_place(form.method, _inside(form.action or page.address, page.address) or "") for form in page.forms)
        for form in page.forms:
            for button in form.buttons:
                to = _inside(form.action or page.address, page.address)
                times = 3 / places[_place(form.method, to or "")] / len(form.buttons)
                add(form.method, to, times, lambda session, path, form=form, button=button: self._send(session, form, button, path),
                    self._filler.untried(form))
        for one in self._use.asks:
            hits = list(dict.fromkeys(m[1] if m.groups() else "" for m in re.finditer(one["find"], page.html)))
            for hit in hits:
                asked = one["method"].upper()
                add(asked, _inside(one["ask"].replace("{}", hit.replace("&amp;", "&")), page.address), 1 / len(hits),
                    lambda session, path, asked=asked, more={k: v.replace("{}", hit) for k, v in (one.get("headers") or {}).items()}:
                    self._ask(session, asked, path, background=asked == "GET", more=more))
        return found

    def _send(self, session: _Session, form: Form, button: tuple[str, str], path: str) -> None:
        got = self._filler.fill(form)
        if got is None:
            return
        fields, files = got
        fields += [button] if button[0] else []
        if form.method == "GET":
            self._ask(session, "GET", f"{path.partition('?')[0]}?{urlencode(fields)}")
            return
        body, kind = urlencode(fields).encode(), "application/x-www-form-urlencoded"
        if form.multipart:
            line = "simulated-use-form-part"
            parts = [f'name="{name}"\r\n\r\n{value}' for name, value in fields]
            parts += [f'name="{name}"; filename="{one["name"]}"\r\nContent-Type: {one["type"]}\r\n\r\n{one["text"]}' for name, one in files.items()]
            body = ("".join(f"--{line}\r\nContent-Disposition: form-data; {part}\r\n" for part in parts) + f"--{line}--\r\n").encode()
            kind = f"multipart/form-data; boundary={line}"
        twice = self._rng.random() < 0.04  # a double click
        for _ in range(2 if twice else 1):
            self._ask(session, form.method, path, body, kind)
        self._learn(session, form, fields)

    def open_messages(self, database: Path) -> None:
        """The links to the app in what it sent since the last time. Of the old messages at the start, none is opened."""
        if not (mail := self._use.mail):
            return
        with closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)) as db:
            sent = db.execute(f'SELECT "{mail["to"]}", "{mail["text"]}" FROM "{mail["table"]}" ORDER BY rowid').fetchall()
        for to, text in sent[self._read:] if self._read else []:
            found = re.search(rf'https?://{re.escape(mail["site"])}(/[^\s"\'<>]*\?[^\s"\'<>]+)', str(text))
            if found:
                self._post.append((found[1].replace("&amp;", "&").replace("&#x3D;", "="), str(to)))
        self._read = max(len(sent), 1)

    def _learn(self, session: _Session, form: Form, fields: list[tuple[str, str]]) -> None:
        """Somebody was given an account or another password, and will use it."""
        passwords = {f.name for f in form.fields if f.kind == "password"}
        password = next((value for name, value in fields if name in passwords and value), "")
        account = next((value for name, value in fields if "mail" in name.lower() and value), "" if session.person else session.account)
        if password and account:
            known = next((p for p in self._use.people if p.account == account), None)
            if known is None:
                self._use.people.append(Person(account, [password]))
            elif password not in known.passwords:
                known.passwords.append(password)

    def work(self, recorder: Recorder, actions: int, database: Path) -> bool:
        """False: from some moment on nobody could sign in any more."""
        rng, sessions, idle = self._rng, [], 0
        while recorder.kept < actions and not recorder.full:
            if self._entered and self._refused > 10:
                return False
            if idle > 50 or (self._refused > 3 and not self._entered):
                raise RecordingError(NOTHING_TO_DO)
            before = recorder.kept
            self.open_messages(database)
            if len(sessions) < AT_ONCE and (not sessions or rng.random() < 0.15):
                sessions.append(self._begin({s.person.account for s in sessions if s.person}))
            session = rng.choice(sessions)
            choices = self._choices(session.page)
            if session.left <= 0 or self._signed_out(session):
                sessions.remove(session)
                if session.person:
                    session.person.finds = 0.3 + session.found
                out = next((to for link in session.page.links if SIGN_OUT.search(link) and (to := _inside(link, session.page.address))), None)
                if out and rng.random() < 0.6:
                    self._ask(session, "GET", out)
            elif not choices or rng.random() < 0.02:  # nothing to click, or an address typed by hand and not always right
                session.left -= 1
                self._ask(session, "GET", re.sub(r"(?<=/)[^/]*[0-9][^/]*", "x", session.page.address.partition("?")[0]) if choices else "/")
            else:
                session.left -= 1
                rng.choices([do for _, do in choices], [weight for weight, _ in choices])[0](session)
            idle = idle + 1 if recorder.kept - before < 1 or not choices else 0
        if self._refused and not self._entered:
            raise RecordingError(NOTHING_TO_DO)
        return True


@dataclass(frozen=True)
class Simulated:
    recordings: list[Recording]
    actions: int
    used: Counter[str]  # how often each thing was used
    crashes: list[str]  # what stopped the old app
    lost: int
    shut_out: int  # times that nobody could sign in any more


def simulate(project: Project, actions: int, seed: int, name: str = "simulated", database: Path | None = None,
             say: Callable[[str], None] = lambda _: None) -> Simulated:
    """Record ``actions`` of simulated people, spread over the days of ``web.use``. Each day starts with the database that
    the day before left. When the old app crashes it is started again, as somebody would, and a new recording begins."""
    spec = WebSpec.of(project)
    if spec is None:
        raise RecordingError(f"{project.id} has no web section, so there is no old web app to use")
    use, rng = Use.of(project, spec), random.Random(seed)
    sign_in = (project.config["web"].get("sign_in") or {}).get("path")
    if taken := [r.name for r in recordings(project) if re.fullmatch(rf"{re.escape(name)}-\d+", r.name)]:
        raise RecordingError(f"There are already recordings {', '.join(taken)} of {project.id}. Remove them first, or choose another name")
    made: list[Recording] = []
    try:
        return _record_days(project, spec, use, sign_in, actions, rng, name, database or project.baseline_path, say, made)
    except BaseException:  # half of a log would look like a whole one
        for one in made:
            remove(project, one.name)
        raise


def _record_days(project: Project, spec: WebSpec, use: Use, sign_in: str | None, actions: int, rng: random.Random, name: str,
                 database: Path, say: Callable[[str], None], made: list[Recording]) -> Simulated:
    crashes: list[str] = []
    used: Counter[str] = Counter()
    chosen: Counter[tuple[str, str]] = Counter()
    total = lost = shut_out = 0
    with tempfile.TemporaryDirectory(prefix="equivgate-simulated-") as tmp:
        now_in = Path(tmp) / "now.db"
        shutil.copyfile(database, now_in)
        if cfg := project.config["web"].get("sign_in"):
            import_object(cfg["set_passwords"])(now_in, PASSWORD)
        for number, day in enumerate(use.days):
            left, stops = min(MAX_ACTIONS, (actions - total) // (len(use.days) - number)), 0
            while left > 0 and stops <= MAX_STOPS:
                old = OldServer(replace(spec, now=day.timestamp()) if spec.now is not None else spec, now_in)
                try:
                    with Recorder(project, old.url, old.db_path, name=f"{name}-{len(made) + 1}", at=day, simulated=True) as recorder:
                        made.append(recorder.recording)
                        goes_on = True
                        try:
                            goes_on = _Office(recorder.url, use, sign_in, rng, day.date(), used, chosen).work(recorder, left, old.db_path)
                        except ConnectionError as exc:
                            stops += 1
                            crashes.append(str(exc))
                    lost += recorder.lost
                    left -= recorder.kept
                    total += recorder.kept
                    say(f"{recorder.recording.name}: {day:%d %b %Y}, {recorder.kept} actions")
                    if goes_on:
                        shutil.copyfile(old.db_path, now_in)
                    else:  # go on from before that
                        stops += 1
                        shut_out += 1
                finally:
                    old.stop()
    return Simulated(made, total, used, crashes, lost, shut_out)
