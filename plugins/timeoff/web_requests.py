"""Requests for both servers: every page and form of the app.

``given`` is the fixed list, written to fixtures/web_requests.json. ``generate_requests`` draws new ones for every check.

    python -m plugins.timeoff.web_requests     # writes the fixed list
"""

from __future__ import annotations

import json
import random
import sqlite3
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from plugins.timeoff.fixtures.people import PASSWORD, mail, sign_in

ALL_DAY, MORNING, AFTERNOON = "1", "2", "3"
HOLIDAY, SICK, OTHER_COMPANYS_HOLIDAY = "1", "2", "3"
STAFF = ["Asha", "Ben", "Clara", "Dev", "Elena", "Femi", "Grace"]
OF_ANOTHER_COMPANY = "Ivan"
ROBOT = {"Authorization": "Bearer 00000000-0000-4000-8000-000000000001"}  # the company's token for the integration API
# What the app writes to Grace who forgot the password: made from the address and the stored password, so it is always the same.
GRACES_LINK = "Z3JhY2VAZXhhbXBsZS5jb20gM2RkZjAxOTA4MDZkYmY5ZGY3MDdmZjAzOWMyNWY2NDI="
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
FIXED = Path(__file__).resolve().parent / "fixtures" / "web_requests.json"


def get(name: str, path: str) -> dict[str, Any]:
    return {"as": name, "method": "GET", "path": path}


def post(name: str, path: str, /, **form: Any) -> dict[str, Any]:
    return {"as": name, "method": "POST", "path": path, "form": form}


def book(name: str, start: str, end: str, kind: str = HOLIDAY, parts: tuple[str, str] = (ALL_DAY, ALL_DAY), reason: str = "",
         employee: str = "", back: str = "/calendar/") -> dict[str, Any]:
    return post(name, "/calendar/bookleave/", user=employee, leave_type=kind, from_date=start, from_date_part=parts[0], to_date=end,
                to_date_part=parts[1], reason=reason, redirect_back_to=back)


def decide(name: str, action: str, leave: int | str) -> dict[str, Any]:
    return post(name, f"/requests/{action}/", request=str(leave))


def employee(name: str, lastname: str, department: int | str, start: str, end: str = "", adjustment: str = "0", password: str = "",
             email: str = "", **more: str) -> dict[str, str]:
    return {"name": name, "lastname": lastname, "email_address": email or mail(name), "department": str(department), "start_date": start,
            "end_date": end, "adjustment": adjustment, "password_one": password, "password_confirm": password, **more}


def settings(name: str = "Greenleaf Foods", **more: str) -> dict[str, str]:
    return {"name": name, "country": "GB", "date_format": "YYYY-MM-DD", "timezone": "Europe/London", "carry_over": "0", **more}


def leave_type(number: int | str, name: str, limit: str = "0", color: str = "1", **more: str) -> dict[str, str]:
    return {f"name__{number}": name, f"limit__{number}": limit, f"color__{number}": f"leave_type_color_{color}",
            **{f"{key}__{number}": value for key, value in more.items()}}


def workdays(*days: str, **more: str) -> dict[str, str]:
    return {**{day: "on" for day in days}, **more}


def staff_file(text: str) -> dict[str, Any]:
    return {"as": "Asha", "method": "POST", "path": "/users/import/", "form": {},
            "files": {"users_import": {"name": "staff.csv", "type": "text/csv", "text": text}}}


def robot(path: str) -> dict[str, Any]:
    return {"as": "a program", "method": "GET", "path": f"/integration/v1{path}", "headers": ROBOT}


def administration() -> list[dict[str, Any]]:
    """Everything only an administrator may do, after the requests of ``daily_use``."""
    nobody = "somebody new"

    def see(path: str) -> dict[str, Any]:
        return get("Asha", path)

    def do(path: str, /, **form: Any) -> dict[str, Any]:
        return post("Asha", path, **form)

    departments, holidays, general = "/settings/departments/", "/settings/bankholidays/", "/settings/general/"
    return [
        # not for everybody
        sign_in("Dev"), get("Dev", "/users/"), get("Dev", general), get("Dev", departments), get("Dev", holidays), get("Dev", "/reports/"),
        get("Dev", "/audit/email/"), post("Dev", "/users/delete/5/"), get("Dev", "/no/such/page"), sign_in("Asha"), see("/no/such/page"),
        # employees
        see("/users/"), see("/users/?department=2"), see("/users/?as-csv=1"), see("/users/add/"), see("/users/import/"),
        do("/users/add/", **employee("Hugo", "Berg", 2, "2026-02-02", password="hugo-1", auto_approve="on")), see("/users/"),
        do("/users/add/", **employee("Hugo", "Berg", 2, "2026-02-02", password="hugo-1")), see("/users/add/"),
        do("/users/add/", **employee("Iris", "Cole", "x", "someday", "2020-01-01", email="iris")), see("/users/add/"),
        do("/users/add/", **employee("Iris", "Cole", 4, "2026-03-02", password="iris-1")), see("/users/add/"),
        see("/users/edit/9/"), post("Hugo", "/login", username=mail("Hugo"), password="hugo-1"), get("Hugo", "/calendar/"),
        see("/users/edit/4/"), see("/users/edit/4/absences/"), see("/users/edit/4/schedule/"), see("/users/edit/4/calendar/"),
        see("/users/edit/3/calendar/?year=2025"), see("/users/edit/3/absences/"), see("/users/edit/8/"), see("/users/edit/x/"),
        do("/users/edit/9/", **employee("Hugo", "Berg-Lund", 3, "2026-02-02", "2026-12-31", "1.5", "hugo-2")), see("/users/edit/9/"), see("/users/edit/9/absences/"),
        post("Hugo", "/login", username=mail("Hugo"), password="hugo-1"), post("Hugo", "/login", username=mail("Hugo"), password="hugo-2"),
        do("/users/edit/9/", **employee("Hugo", "Berg", 3, "2026-02-02", "2026-01-01", "0.3")), see("/users/edit/9/"),
        do("/users/edit/4/", **employee("Dev", "Patel", 2, "2026-07-01", email=mail("Ben"))), see("/users/edit/4/"),
        do("/users/edit/1/", **employee("Asha", "Menon", 1, "2018-04-02")), see("/users/edit/1/"),
        do("/users/edit/4/", **employee("Dev", "Patel", 2, "2026-07-01", adjustment="-2", back_to_absences="1")), see("/users/edit/4/absences/"),
        do("/settings/schedule/", **workdays(*DAYS[:4], user_id="4", save_user_specific_schedule="1")), see("/users/edit/4/schedule/"),
        get("Dev", "/calendar/"), see("/users/edit/6/schedule/"),
        do("/settings/schedule/", **workdays(*DAYS[:5], user_id="6", revoke_user_specific_schedule="1")), see("/users/edit/6/schedule/"),
        do("/users/search/", email=mail("Dev")), do("/users/search/", email="dev"), see("/users/"),  # for an unknown address the old app never answers
        staff_file("email,lastname,name,department\njana@example.com,Weiß,Jana,Kitchen\n"), see("/users/import/"),
        staff_file("email,lastname,name,department\nkofi@example.com,Mensah,Kofi,Bakery\n"), see("/users/import/"),
        staff_file("email,lastname,name,department\ndev@example.com,Patel,Dev,Kitchen\n"), see("/users/import/"),
        staff_file(""), see("/users/import/"), do("/users/import-sample/"), see("/users/"),
        do("/users/delete/5/"), see("/users/edit/5/"), do("/users/delete/9/"), see("/users/"), do("/users/delete/8/"), see("/users/"),
        # departments
        see(departments), do(departments, name__new="Bakery", allowance__new="20.5", boss_id__new="2", is_accrued_allowance__new="on"), see(departments),
        do(departments, name__new="Cellar", allowance__new="60", boss_id__new="8"), see(departments),
        do(departments, name__new="Cellar", allowance__new="many", boss_id__new=""), see(departments),
        see("/settings/departments/edit/2/"), see("/settings/departments/edit/4/"), see("/settings/departments/edit/x/"),
        see("/settings/departments/available-supervisors/2/"), see("/settings/departments/available-supervisors/99/"),
        do("/settings/departments/edit/2/", name="Kitchen & café", allowance="24", boss_id="2", include_public_holidays="on"), see("/settings/departments/edit/2/"),
        do("/settings/departments/edit/2/", name="Kitchen", allowance="", boss_id="2"), see(departments),
        do("/settings/departments/edit/2/", do_add_supervisors="1", supervisor_id=["4", "5"]), see("/settings/departments/edit/2/"),
        do("/settings/departments/edit/2/", remove_supervisor_id="5"), see("/settings/departments/edit/2/"), get("Dev", "/requests/"),
        do("/settings/departments/delete/2/"), see("/settings/departments/edit/2/"), do("/settings/departments/delete/5/"), see(departments),
        do("/settings/departments/delete/4/"), see(departments),
        # public holidays
        see(holidays), see(f"{holidays}?year=2025"), do(f"{holidays}?year=2026", name__new="Company day", date__new="2026-12-16"), see(holidays),
        do(f"{holidays}?year=2026", name__new="Nothing", date__new="soon"), see(holidays),
        do(f"{holidays}?year=2026", name__31="Summer holiday", date__31="2026-08-24"), see(f"{holidays}?year=2026"),
        do(f"{holidays}delete/33/", year="2026"), see(holidays), do(f"{holidays}import/?year=2024"), see(f"{holidays}?year=2024"),
        do(f"{holidays}delete/18/", year="2025"), do(f"{holidays}import/?year=2025"), see(f"{holidays}?year=2025"), get("Dev", "/calendar/"),
        # the company, its week and its kinds of leave
        see(general), do("/settings/schedule/", **workdays(*DAYS[:6])), see(general), get("Clara", "/calendar/"), do("/settings/schedule/", **workdays(*DAYS[:5])),
        do("/settings/leavetypes/", **leave_type(1, "Holiday", use_allowance="on"), **leave_type(2, "Sick", "8", "3", auto_approve="on"), first_record="1"), see(general),
        do("/settings/leavetypes/", **leave_type("new", "Training", "5", "2", use_allowance="on")), see(general),
        do("/settings/leavetypes/", **leave_type("new", "Other", "-1")), see(general), do("/settings/leavetypes/", **leave_type("new", "Other", "1", "red")), see(general),
        do("/settings/leavetypes/delete/5/"), see(general), do("/settings/leavetypes/delete/1/"), see(general), do("/settings/leavetypes/delete/3/"), see(general),
        book("Dev", "2026-12-17", "2026-12-17", kind=SICK), get("Dev", "/requests/"),
        do("/settings/company/", **settings(carry_over="5", share_all_absences="on", timezone="Asia/Tokyo")), see(general), get("Grace", "/calendar/teamview/"),
        do("/settings/carryOverUnusedAllowance/"), see(general), get("Clara", "/calendar/"), get("Grace", "/calendar/"),
        do("/settings/company/", **settings(is_team_view_hidden="on", date_format="DD/MM/YY")), see(general), get("Grace", "/calendar/"), get("Grace", "/calendar/teamview/"),
        do("/settings/company/", **settings(timezone="Mars", carry_over="x")), see(general), do("/settings/company/", **settings(date_format="YY")), see(general),
        do("/settings/company/", **settings()), see("/settings/company/authentication/"),
        do("/settings/company/authentication/", url="nowhere", binddn="", bindcredentials="", searchbase="", password_to_check=""),
        see("/settings/company/authentication/"), see("/settings/company/backup/"),
        # reports
        see("/reports/"), see("/reports/allowancebytime/"), see("/reports/allowancebytime/?start_date=2026-06-01&end_date=2026-12-31"),
        see("/reports/allowancebytime/?start_date=2026-01-01&end_date=2026-12-31&department=2&as-csv=1"),
        see("/reports/allowancebytime/?start_date=2026-12-01&end_date=2026-01-01"), see("/reports/leaves/"),
        see("/reports/leaves/?start_date=2026-01-01&end_date=2026-12-31"), see("/reports/leaves/?start_date=2026-01-01&end_date=2026-12-31&sort_by=startDate"),
        see("/reports/leaves/?start_date=2026-01-01&end_date=2026-12-31&department=2&leave_type=1&sort_by=status"),
        see("/reports/leaves/?start_date=2026-01-01&end_date=2026-12-31&as-csv=1"),
        # calendars for other programs, and the integration API
        get("Dev", "/calendar/feeds/"), get(nobody, "/feed/00000000-0000-4000-8000-000000000003/ical.ics"),
        get(nobody, "/feed/00000000-0000-4000-8000-000000000004/ical.ics"), get(nobody, "/feed/none/ical.ics"),
        post("Dev", "/calendar/feeds/regenerate/", token="00000000-0000-4000-8000-000000000003"), get("Dev", "/calendar/feeds/"),
        get(nobody, "/feed/00000000-0000-4000-8000-000000000003/ical.ics"), get("Grace", "/calendar/feeds/"),
        robot("/"), see("/settings/company/integration-api/"), do("/settings/company/integration-api/", integration_api_enabled="on"),
        see("/settings/company/integration-api/"), robot("/"), get(nobody, "/integration/v1/"), robot("/audit/"),
        robot("/report/allowance?start_date=2026-01-01&end_date=2026-12-31"), robot("/report/absence?start_date=2026-01-01&end_date=2026-12-31&department=2"),
        do("/settings/company/integration-api/", integration_api_enabled="on", regenerate_token="1"), robot("/"),
        # a forgotten password
        get(nobody, "/forgot-password/"), post(nobody, "/forgot-password/", email="grace"), get(nobody, "/forgot-password/"),
        post(nobody, "/forgot-password/", email=mail("Zoe")), post(nobody, "/forgot-password/", email=mail("Grace")), get(nobody, "/forgot-password/"),
        get(nobody, f"/reset-password/?t={GRACES_LINK}"), get(nobody, "/reset-password/?t=bm9ib2R5"), get(nobody, "/forgot-password/"),
        post(nobody, "/reset-password/", t=GRACES_LINK, password="new-1", confirm_password="new-2"), get(nobody, f"/reset-password/?t={GRACES_LINK}"),
        post(nobody, "/reset-password/", t=GRACES_LINK, password="new-1", confirm_password="new-1"), get(nobody, "/login/"),
        post(nobody, "/login", username=mail("Grace"), password="new-1"), get(nobody, "/calendar/"), get(nobody, "/logout/"),
        # a new company
        get(nobody, "/register/"), post(nobody, "/register", company_name="", name="", lastname="", email="lea", password="a", password_confirmed="b",
                                        country="", timezone="Nowhere"), get(nobody, "/register/"),
        post(nobody, "/register", company_name="Lea's Bikes", name="Lea", lastname="Roy", email="Lea@example.com", password="lea-1", password_confirmed="lea-1",
             country="US", timezone="America/New_York"),
        get(nobody, "/calendar/"), get(nobody, general), get(nobody, "/users/"), get(nobody, "/requests/"),
        # and the end of another one
        post(OF_ANOTHER_COMPANY, "/settings/company/delete/", confirm_name="Something else"), get(OF_ANOTHER_COMPANY, general),
        post(OF_ANOTHER_COMPANY, "/settings/company/delete/", confirm_name="bluebird  travel"), get(OF_ANOTHER_COMPANY, "/calendar/"),
        sign_in(OF_ANOTHER_COMPANY), see("/users/"), see("/calendar/teamview/"),
    ]


def daily_use() -> list[dict[str, Any]]:
    nobody = ""
    return [
        # who may come in
        get(nobody, "/"), get(nobody, "/login/"), get(nobody, "/calendar/"), get(nobody, "/requests/"),
        post(nobody, "/login", username=mail("Dev"), password="wrong"), get(nobody, "/login/"), get(nobody, "/login/"),
        post(nobody, "/login", username="nobody@example.com", password=PASSWORD), get(nobody, "/login/"),
        post(nobody, "/login", username="", password=""), get(nobody, "/login/"),
        {"as": "Dev", "method": "POST", "path": "/login", "form": {"username": "DEV@example.com", "password": PASSWORD}},
        get("Dev", "/"), get("Dev", "/calendar/"), get("Dev", "/calendar/"),
        # calendar and team
        get("Dev", "/calendar/?show_full_year=1"), get("Dev", "/calendar/?year=2025&show_full_year=1"), get("Dev", "/calendar/?year=2027"),
        get("Dev", "/calendar/?year=abc"), get("Dev", "/calendar/teamview/"), get("Dev", "/calendar/teamview/?date=2026-11"),
        get("Dev", "/requests/"), get("Dev", "/api/v1/notifications/"),
        sign_in("Femi"), get("Femi", "/calendar/"), get("Femi", "/calendar/?show_full_year=1"), get("Femi", "/calendar/teamview/?date=2026-08"),
        # ask for leave: a weekend and a public holiday inside, half days, what is refused
        book("Dev", "2026-12-18", "2026-12-21", reason="Long weekend"), get("Dev", "/calendar/"),
        book("Dev", "2026-12-24", "2026-12-24", parts=(MORNING, MORNING)), get("Dev", "/calendar/"),
        book("Dev", "2026-12-24", "2026-12-24", parts=(MORNING, MORNING)), get("Dev", "/calendar/"),
        book("Dev", "2026-12-24", "2026-12-24", parts=(AFTERNOON, AFTERNOON), back="/requests/"), get("Dev", "/requests/"),
        book("Dev", "2026-12-31", "2027-01-02"), get("Dev", "/calendar/"),
        book("Dev", "2026-12-23", "2026-12-22"), get("Dev", "/calendar/"),
        book("Dev", "tomorrow", ""), get("Dev", "/calendar/"),
        book("Dev", "2026-07-06", "2026-08-28", reason="Too much"), get("Dev", "/calendar/"),
        book("Dev", "2026-10-19", "2026-10-30", kind=SICK), get("Dev", "/calendar/"),
        book("Dev", "2026-09-01", "2026-09-04", kind=SICK, reason="<b>Flu</b> & fever"), get("Dev", "/requests/"),
        book("Dev", "2026-12-19", "2026-12-20", reason="Only a weekend"), get("Dev", "/calendar/"),
        book("Dev", "2027-02-01", "2027-02-03"), get("Dev", "/calendar/?year=2027"),
        book("Dev", "2026-12-16", "2026-12-16", kind=OTHER_COMPANYS_HOLIDAY), get("Dev", "/requests/"),
        # take one back; decide without being allowed to
        decide("Dev", "cancel", 13), get("Dev", "/requests/"), decide("Dev", "cancel", 9), get("Dev", "/requests/"),
        decide("Dev", "approve", 10), get("Dev", "/requests/"), decide("Dev", "revoke", 4), get("Dev", "/requests/"),
        # the supervisor decides
        sign_in("Ben"), get("Ben", "/api/v1/notifications/"), get("Ben", "/requests/"), decide("Ben", "approve", 10), get("Ben", "/requests/"),
        decide("Ben", "reject", 9), get("Ben", "/requests/"), decide("Ben", "approve", 4), get("Ben", "/requests/"),
        decide("Ben", "approve", 11), get("Ben", "/requests/"), decide("Ben", "approve", "x"), get("Ben", "/requests/"),
        get("Ben", "/users/summary/4/"), get("Ben", "/users/summary/6/"), get("Ben", "/users/summary/8/"), get("Ben", "/calendar/leave-summary/2/"),
        book("Ben", "2026-12-22", "2026-12-22", employee="1", reason="For somebody else"), get("Ben", "/requests/"),
        # the second supervisor of the kitchen, and who may see what
        sign_in("Clara"), get("Clara", "/requests/"), get("Clara", "/calendar/"), decide("Clara", "revoke", 2), get("Clara", "/requests/"),
        get("Clara", "/calendar/leave-summary/1/"), get("Clara", "/calendar/leave-summary/999/"),
        # leave that needs no decision
        sign_in("Grace"), book("Grace", "2026-12-22", "2026-12-23"), get("Grace", "/requests/"), decide("Grace", "cancel", 12), get("Grace", "/requests/"),
        # everybody, by department; the choice is remembered
        sign_in("Asha"), get("Asha", "/"), get("Asha", "/calendar/teamview/?date=2026-12&grouped_mode=1&save_grouped_mode=1"),
        get("Asha", "/calendar/teamview/?date=2026-12"), get("Asha", "/calendar/teamview/?date=2026-08&department=2&save_current_department=1"),
        get("Asha", "/calendar/teamview/?date=2026-09"), get("Asha", "/calendar/"), get("Asha", "/requests/"),
        sign_in("Elena"), get("Elena", "/requests/"), decide("Elena", "approve", 11), get("Elena", "/calendar/teamview/?date=2026-12"),
        # another company
        sign_in(OF_ANOTHER_COMPANY), get(OF_ANOTHER_COMPANY, "/calendar/"), get(OF_ANOTHER_COMPANY, "/calendar/teamview/?date=2026-12"),
        get(OF_ANOTHER_COMPANY, "/users/summary/4/"), decide(OF_ANOTHER_COMPANY, "approve", 11), decide(OF_ANOTHER_COMPANY, "revoke", 1),
        book(OF_ANOTHER_COMPANY, "17/12/2026", "18/12/2026", kind=OTHER_COMPANYS_HOLIDAY), get(OF_ANOTHER_COMPANY, "/calendar/"),
        book(OF_ANOTHER_COMPANY, "2026-12-21", "2026-12-21", kind=OTHER_COMPANYS_HOLIDAY), get(OF_ANOTHER_COMPANY, "/requests/"),
        # and out again
        get("Dev", "/logout/"), get("Dev", "/calendar/"), get("Dev", "/requests/"),
    ]


def messages() -> list[dict[str, Any]]:
    """What the app has sent. Asked before it sends more: two messages of the same moment get their numbers by chance."""
    return [sign_in("Asha"), *(get("Asha", f"/audit/email/{which}") for which in (
        "", "?page=2", "?user_id=4", "?start_date=2026-12-16", "?start_date=2026-12-01&end_date=2026-12-31&user_id=2"))]


def given() -> list[dict[str, Any]]:
    return messages() + daily_use() + administration()


def at_random(draw: random.Random) -> list[dict[str, Any]]:
    """Something an administrator does, and a page that shows it."""
    who, department = draw.randint(1, 7), draw.randint(1, 3)
    some = f"{draw.choice([2026, 2026, 2027])}-{draw.randint(1, 12):02}-{draw.randint(1, 28):02}"
    name, words = draw.choice(["Bakery", "Café & Bar", "<b>Shop</b>", ""]), draw.sample(DAYS, draw.randint(3, 6))
    report = f"start_date=2026-{draw.randint(1, 6):02}-01&end_date=2026-{draw.randint(7, 12)}-28{draw.choice(['', f'&department={department}'])}"
    path, form, then = draw.choice([
        ("/users/add/", employee("Hana", "Sato", department, some, draw.choice(["", some]), password="hana-1"), "/users/"),
        ("/settings/schedule/", workdays(*words, user_id=str(who)), f"/users/edit/{who}/calendar/"),
        ("/settings/schedule/", workdays(*words), "/calendar/teamview/?date=2026-12"),
        ("/settings/departments/", {"name__new": name, "allowance__new": draw.choice(["0", "12.5", "51"]), "boss_id__new": str(who)}, "/settings/departments/"),
        (f"/settings/departments/edit/{department}/", {"name": name or "Shop", "allowance": str(draw.randint(10, 30)), "boss_id": str(who)}, "/users/"),
        (f"/settings/bankholidays/?year={some[:4]}", {"name__new": name, "date__new": some}, f"/settings/bankholidays/?year={some[:4]}"),
        ("/settings/company/", settings(name or "Greenleaf Foods", carry_over=str(draw.choice([0, 5, 1000])), share_all_absences=draw.choice(["", "on"])), "/calendar/"),
        ("/settings/carryOverUnusedAllowance/", {}, f"/users/edit/{who}/absences/"),
        ("/settings/leavetypes/", leave_type(draw.choice(["1", "2", "new"]), name, str(draw.randint(0, 12)), use_allowance=draw.choice(["", "on"])), "/settings/general/"),
        ("", {}, f"/reports/leaves/?{report}&sort_by={draw.choice(['startDate', 'type', 'approver', 'departmentName'])}"),
        ("", {}, f"/reports/allowancebytime/?{report}{draw.choice(['', '&as-csv=1'])}"),
        ("", {}, f"/users/edit/{who}/{draw.choice(['', 'absences/', 'schedule/', 'calendar/'])}"),
        ("", {}, draw.choice(["/users/?as-csv=1", "/settings/company/backup/"])),
    ])
    return [*([post("Asha", path, **form)] if path else []), get("Asha", then)]


def generate_requests(seed: int, baseline: Path) -> list[dict[str, Any]]:
    """People ask for leave and decide on it at random; after each action somebody looks at a page."""
    draw = random.Random(seed)
    with sqlite3.connect(baseline) as db:
        last = db.execute("SELECT max(id) FROM Leaves").fetchone()[0]
    people = ["Asha", *draw.sample(STAFF[1:], 4), *draw.sample([OF_ANOTHER_COMPANY], draw.random() < 0.3)]
    people += [boss for boss in ("Ben", "Elena") if boss not in people]
    out = [sign_in(name) for name in people]
    out.append(get("Asha", f"/audit/email/?user_id={draw.randint(1, 7)}&page={draw.randint(1, 2)}"))
    for _ in range(50):
        if draw.random() < 0.35:
            out += at_random(draw)
            continue
        name = draw.choice(people)
        if draw.random() < 0.5:
            start = date(2026, 12, 1) + timedelta(days=draw.randrange(75)) if draw.random() < 0.6 else date(2026, 1, 1) + timedelta(days=draw.randrange(330))
            end = start + timedelta(days=draw.choice([0, 0, 0, 1, 1, 2, 3, 4, 6, 9, 13, -1]))
            form = "%d/%m/%Y" if name == OF_ANOTHER_COMPANY else "%Y-%m-%d"
            out.append(book(name, start.strftime(form), end.strftime(form), draw.choice([HOLIDAY, HOLIDAY, HOLIDAY, SICK]),
                            (draw.choice("111123"), draw.choice("111123")), draw.choice(["", "Café & <i>friends</i>", "Dentist", "🌴"]),
                            draw.choice(["", "", "", "0", "1", "2"])))
            last += draw.random() < 0.6  # about as many as are accepted
        else:
            out.append(decide(name, draw.choice(["approve", "approve", "reject", "cancel", "revoke"]), draw.randint(max(1, last - 14), last)))
        year, month = draw.choice([(2026, 12), (2026, 12), (2027, 1), (2027, 2), (2026, draw.randint(1, 12))])
        out.append(get(name, draw.choice(["/requests/", "/requests/", "/calendar/", f"/calendar/?year={year}&show_full_year=1",
                                          f"/calendar/teamview/?date={year}-{month:02}", f"/calendar/teamview/?date={year}-{month:02}&grouped_mode=1",
                                          "/api/v1/notifications/", f"/calendar/leave-summary/{draw.randint(1, last)}/",
                                          f"/users/summary/{draw.randint(1, 8)}/"])))
    return out


if __name__ == "__main__":
    requests = given()
    FIXED.write_text("[\n" + ",\n".join("  " + json.dumps(r, ensure_ascii=False) for r in requests) + "\n]\n", encoding="utf-8")
    print(f"{len(requests)} requests")
