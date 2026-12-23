"""Writes baseline.sql: a made-up company, entered through the old app's own forms with its clock standing still.

    python -m plugins.timeoff.fixtures.make_baseline

Only needed to change the data. It needs the old app's libraries: npm ci in plugins/timeoff/legacy.
"""

from __future__ import annotations

import re
import sqlite3
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urljoin

from control.web_check import OldServer, _Visitors
from plugins.timeoff.fixtures.people import PASSWORD, TODAY, mail, sign_in

HERE = Path(__file__).resolve().parent
KITCHEN, DELIVERY, SALES = "Kitchen", "Delivery", "Sales"
STAFF = [("Ben", "Carter", KITCHEN, "2021-03-01"), ("Clara", "Novak", KITCHEN, "2023-06-12"), ("Dev", "Patel", KITCHEN, "2026-07-01"),
         ("Elena", "Rossi", DELIVERY, "2019-01-14"), ("Femi", "Okoro", DELIVERY, "2024-09-02"), ("Grace", "Lin", SALES, "2022-11-07")]
HOLIDAYS = [("New Year's Day", "2026-01-01"), ("Good Friday", "2026-04-03"), ("Easter Monday", "2026-04-06"),
            ("Early May bank holiday", "2026-05-04"), ("Spring bank holiday", "2026-05-25"), ("Summer bank holiday", "2026-08-31"),
            ("Christmas Day", "2026-12-25"), ("Boxing Day (substitute day)", "2026-12-28"), ("New Year's Day", "2027-01-01")]
ALL_DAY, MORNING, AFTERNOON = "1", "2", "3"
APPROVED = [("Ben", "Holiday", "2026-12-29", "2026-12-31", "Family visit"), ("Clara", "Holiday", "2026-08-03", "2026-08-14", "Summer break"),
            ("Clara", "Sick Leave", "2026-10-06", "2026-10-07", "Flu"), ("Dev", "Holiday", "2026-11-13", "2026-11-13", "Dentist", MORNING, MORNING),
            ("Femi", "Holiday", "2026-12-24", "2026-12-24", "Travel", AFTERNOON, AFTERNOON), ("Elena", "Holiday", "2026-05-18", "2026-05-26", "Wedding"),
            ("Grace", "Holiday", "2026-09-07", "2026-09-11", "Trip"), ("Femi", "Holiday", "2026-08-27", "2026-09-02", "Beach")]
WAITING = [("Clara", "Holiday", "2026-12-29", "2026-12-30", "Long weekend"), ("Dev", "Holiday", "2026-12-31", "2026-12-31", "New Year"),
           ("Femi", "Holiday", "2026-12-30", "2026-12-31", "Moving house"), ("Grace", "Holiday", "2026-12-21", "2026-12-21", "Day off")]


class Browser:
    def __init__(self, server: OldServer, name: str = "") -> None:
        self._people, self._name = _Visitors(server), name

    def get(self, path: str) -> str:
        return self._send({"method": "GET", "path": path})

    def post(self, path: str, **form: str) -> str:
        return self._send({"method": "POST", "path": path, "form": form})

    def _send(self, request: dict) -> str:
        got, path = self._people.ask(request), request["path"]
        while got.get("status") in (302, 303):  # a message can wait on the next page
            path = urljoin(path, {name.lower(): value for name, value in got["headers"]}["location"])
            got = self._people.ask({"method": "GET", "path": path})
        page = got.get("body", b"").decode()
        wrong = re.findall(r'alert-danger[^>]*>(.*?)</div>', page, re.S)
        if got.get("status") != 200 or wrong:
            sys.exit(f"{request}: {got.get('status')} {got.get('error', '')} " + re.sub(r"<[^>]+>|\s+", " ", " ".join(wrong)))
        return page


def signed_in(server: OldServer, name: str) -> Browser:
    browser = Browser(server)
    request = sign_in(name)
    browser.post(request["path"], **request["form"])
    return browser


def register(server: OldServer, company: str, name: str, lastname: str) -> Browser:
    browser = Browser(server)
    browser.post("/register", company_name=company, name=name, lastname=lastname, email=mail(name), password=PASSWORD,
                 password_confirmed=PASSWORD, country="GB", timezone="Europe/London")
    return browser


def fill(server: OldServer) -> None:
    admin = register(server, "Greenleaf Foods", "Asha", "Menon")
    for name, day in HOLIDAYS:
        admin.post(f"/settings/bankholidays/?year={day[:4]}", name__new=name, date__new=day)
    boss = re.search(r'name="boss_id__new"[\s\S]*?value="(\d+)"', admin.get("/settings/departments/"))[1]
    for name, days in ((KITCHEN, "25"), (DELIVERY, "22")):
        admin.post("/settings/departments/", name__new=name, allowance__new=days, boss_id__new=boss, include_public_holidays__new="on")
    page = admin.get("/users/add/")
    departments = {n.strip(): i for i, n in re.findall(r'<option value="(\d+)"[^>]*>([^<]+)</option>', page[page.index('name="department"'):])}
    for name, lastname, department, start in STAFF:
        admin.post("/users/add/", name=name, lastname=lastname, email_address=mail(name), department=departments[department],
                   start_date=start, end_date="", adjustment="0", password_one=PASSWORD, password_confirm=PASSWORD)
    register(server, "Bluebird Travel", "Ivan", "Horvat")

    with sqlite3.connect(server.db_path, timeout=20) as db:  # what takes many clicks to set up
        who = dict(db.execute("SELECT name, id FROM Users"))
        now = db.execute("SELECT createdAt FROM Users LIMIT 1").fetchone()[0]
        db.execute("UPDATE Users SET start_date = '2018-04-02 00:00:00.000 +00:00' WHERE name IN ('Asha', 'Ivan')")
        db.execute("UPDATE Users SET auto_approve = 1 WHERE name = 'Grace'")
        db.execute("UPDATE Departments SET bossId = ? WHERE name = ?", (who["Ben"], KITCHEN))
        db.execute("UPDATE Departments SET bossId = ?, is_accrued_allowance = 1 WHERE name = ?", (who["Elena"], DELIVERY))
        db.execute("UPDATE Companies SET date_format = 'DD/MM/YYYY' WHERE name = 'Bluebird Travel'")
        db.execute("INSERT INTO DepartmentSupervisor (created_at, department_id, user_id) VALUES (?, ?, ?)", (now, departments[KITCHEN], who["Clara"]))
        db.execute("INSERT INTO schedule (friday, created_at, updated_at, user_id) VALUES (2, ?, ?, ?)", (now, now, who["Femi"]))
        db.execute("INSERT INTO user_allowance_adjustment (year, adjustment, carried_over_allowance, created_at, user_id) VALUES (2026, 2, 3, ?, ?)",
                   (now, who["Clara"]))
        kinds = dict(db.execute("SELECT name, id FROM LeaveTypes WHERE companyId = 1"))

    def book(name: str, kind: str, start: str, end: str, reason: str, start_part: str = ALL_DAY, end_part: str = ALL_DAY) -> None:
        signed_in(server, name).post("/calendar/bookleave/", user="", leave_type=str(kinds[kind]), from_date=start, from_date_part=start_part,
                                     to_date=end, to_date_part=end_part, reason=reason)

    for leave in APPROVED:
        book(*leave)
    for name in ("Ben", "Elena", "Asha"):
        while waiting := [f for f in re.findall(r"<form[\s\S]*?</form>", signed_in(server, name).get("/requests/")) if "/requests/approve/" in f]:
            signed_in(server, name).post("/requests/approve/", request=re.search(r'value="?(\d+)', waiting[0])[1])
    with sqlite3.connect(server.db_path, timeout=20) as db:
        db.execute("UPDATE Users SET auto_approve = 0 WHERE name = 'Grace'")
    for leave in WAITING:
        book(*leave)
    signed_in(server, "Dev").get("/calendar/feeds/")  # makes the two addresses for other calendar programs
    with sqlite3.connect(server.db_path, timeout=20) as db:
        db.execute("UPDATE Users SET auto_approve = 1 WHERE name = 'Grace'")


def main() -> None:
    now = datetime.fromisoformat(TODAY).timestamp()
    with tempfile.TemporaryDirectory() as tmp:
        empty = Path(tmp) / "empty.db"
        sqlite3.connect(empty).close()
        with OldServer(SimpleNamespace(server=HERE / "with_tables.js", now=now), empty) as server:
            fill(server)
            with sqlite3.connect(server.db_path, timeout=20) as db:
                db.execute("DELETE FROM Sessions")
                db.commit()
                sql = "\n".join(db.iterdump())
    # the one made-up id would be new every time this runs
    for number, token in enumerate(dict.fromkeys(re.findall(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", sql)), 1):
        sql = sql.replace(token, f"00000000-0000-4000-8000-{number:012}")
    (HERE / "baseline.sql").write_text(sql + "\n", encoding="utf-8")
    print(f"baseline.sql: {len(sql) // 1024} KB")


if __name__ == "__main__":
    main()
