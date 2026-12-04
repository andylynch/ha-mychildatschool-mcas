"""Client for the MyChildAtSchool (Bromcom MCAS) parent portal.

MCAS is an ASP.NET WebForms site, but the pages talk to a real ``api/v1`` REST
backend through a single generic proxy web service. Authenticating is therefore a
WebForms form post, after which every data call is a POST to that proxy carrying
the backend path. See const.py for the routes.
"""

from __future__ import annotations

import datetime as _dt
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import date

from bs4 import BeautifulSoup

from .const import (
    BASE_URL,
    DASHBOARD_MARKER,
    DAY_STATUS,
    EP_ATTENDANCE,
    EP_ATTENDANCE_DETAIL,
    EP_BEHAVIOUR,
    EP_BEHAVIOUR_DETAIL,
    EP_CLUBS,
    EP_CONFIGURATIONS,
    EP_DETENTIONS,
    EP_DINNER,
    EP_REPORTS,
    EP_STUDENT_YEARS,
    EP_USER_DETAILS,
    LOGIN_PATH,
    MODULE_FLAGS,
    NOT_TAKEN_MARK_SIGN,
    PAGE_TIMETABLE,
    PRESENT_MARK_SIGNS,
    PROXY_PATH,
)

_LOGGER = logging.getLogger(__name__)

# The proxy reports a bad path as HTTP 200 with this string in "d", so it has to be
# sniffed rather than caught as an error.
_NOT_FOUND = "Error 404"
_HIDDEN_RE = re.compile(r'<input[^>]*type="hidden"[^>]*>', re.I)
_NAME_RE = re.compile(r'name="([^"]+)"', re.I)
_VALUE_RE = re.compile(r'value="([^"]*)"', re.I)
_STUDENT_NAME_RE = re.compile(r'id="[^"]*StudentName[^"]*"[^>]*>([^<]{2,80})', re.I)
_MASTER_VAR_RE = re.compile(r"var\s+(master_[A-Za-z]+)\s*=\s*\"?([^\";\n]{0,80})")

# The timetable page's week-selector dropdown, which switching weeks posts back to.
_WEEK_SELECT_NAME = "ctl00$MainContent$SelectWeek"


_DAY_HEADER_RE = re.compile(
    r"([A-Z][a-z]+)\s*(\d{1,2})(?:st|nd|rd|th)?\s*([A-Z][a-z]{2})"
)


def _parse_day_header(header: str):
    """Turn a timetable column header into a day name and ISO date.

    "Monday14th Sep" becomes ("Monday", "2026-09-14"). The header carries no year,
    so the nearest one within six months of today is assumed.
    """
    match = _DAY_HEADER_RE.search(header or "")
    if not match:
        return (header, None)
    name, day, month = match.groups()
    today = date.today()
    for year in (today.year, today.year + 1, today.year - 1):
        try:
            parsed = _dt.datetime.strptime(f"{day} {month} {year}", "%d %b %Y").date()
        except ValueError:
            continue
        if abs((parsed - today).days) <= 180:
            return (name, parsed.isoformat())
    return (name, None)


def _as_int(value) -> int | None:
    """Totals arrive as strings, and "N/A" when the school hides that figure."""
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


class MCASAuthError(Exception):
    """Credentials were rejected."""


class MCASError(Exception):
    """Any other failure talking to MCAS."""


@dataclass
class AttendanceDay:
    """One school day's registration marks."""

    day: date
    periods: list[dict] = field(default_factory=list)

    @property
    def present(self) -> bool | None:
        """True if every *taken* period counts as in school. None if none taken yet.

        A period still marked "Not Taken" - most often the PM register before
        lunch - must not be treated as an absence. Otherwise the pupil reads as
        "Not present" for the whole morning on an ordinary day, which is exactly
        backwards: nothing has happened yet, it just hasn't been confirmed.
        """
        taken = [p for p in self.periods if p.get("MarkSign") != NOT_TAKEN_MARK_SIGN]
        if not taken:
            return None
        return all(p.get("MarkSign") in PRESENT_MARK_SIGNS for p in taken)

    @property
    def pending(self) -> bool:
        """True if some period's register has not been taken yet."""
        return any(p.get("MarkSign") == NOT_TAKEN_MARK_SIGN for p in self.periods)

    @property
    def summary(self) -> str:
        """Human-readable list of the day's marks, one per period."""
        if not self.periods:
            return "No data"
        return ", ".join(
            f"{p.get('PeriodName')}: {p.get('MarkMeaning')}" for p in self.periods
        )


class MCASClient:
    """Synchronous MCAS client. Run it in an executor from Home Assistant."""

    def __init__(self, session, email: str, password: str) -> None:
        """Store the session and credentials; no network access happens here."""
        self._s = session
        self._email = email
        self._password = password
        self.student_id: int | None = None
        self.school_id: int | None = None
        self.school_name: str | None = None
        self.student_name: str | None = None
        self.year_id: int | None = None

    # ---------------------------------------------------------------- auth

    def login(self) -> None:
        """Perform the WebForms login and capture the pupil context."""
        url = f"{BASE_URL}{LOGIN_PATH}"
        page = self._s.get(url, timeout=30)
        form = self._hidden_fields(page.text)
        if not form:
            raise MCASError("Login page had no hidden fields; layout may have changed")
        form["EmailTextBox"] = self._email
        form["PasswordTextBox"] = self._password
        resp = self._s.post(url, data=form, timeout=30)
        if DASHBOARD_MARKER not in resp.url:
            raise MCASAuthError(self._describe_login_failure(resp))
        self._read_dashboard_context(resp.text)

    @staticmethod
    def _describe_login_failure(resp) -> str:
        """Explain *why* a login did not reach the dashboard.

        MCAS answers every outcome with HTTP 200 and simply renders a different
        page, so the landing URL is the only signal. Reporting "check your
        password" for all of them is misleading: a correct password can still be
        held short by a terms-and-conditions page or a security-question setup,
        which is exactly what a school can force after a password reset.
        """
        landed = (resp.url or "").rsplit("/", 1)[-1].split("?")[0]
        interstitials = {
            "MCSTermsAndConditions": (
                "MyChildAtSchool is asking you to accept its terms and conditions. "
                "Sign in at mychildatschool.com once and accept them, then retry."
            ),
            "MCSParentSecurityQuestions": (
                "MyChildAtSchool is asking you to set security questions. "
                "Sign in at mychildatschool.com once and complete them, then retry."
            ),
            "MCSAccountSettings": (
                "MyChildAtSchool redirected to account settings, which usually "
                "means it wants something completed on the account. Sign in "
                "there once, then retry."
            ),
        }
        for page, message in interstitials.items():
            if page.lower() in (resp.url or "").lower():
                return message

        # Surface any validation text the login page rendered.
        text = ""
        try:
            soup = BeautifulSoup(resp.text, "html.parser")
            for node in soup.select(
                "[id*=Error], [id*=Message], [id*=Validation], .alert"
            ):
                candidate = node.get_text(" ", strip=True)
                if candidate and len(candidate) < 200:
                    text = candidate
                    break
        except Exception:  # never let diagnostics mask the auth failure
            pass

        if text:
            return f"Login rejected by MyChildAtSchool: {text}"
        if landed and landed != "MCSParentLogin":
            return (
                f"Login did not reach the dashboard - MyChildAtSchool sent us to "
                f"'{landed}'. Sign in at mychildatschool.com to see what it wants."
            )
        return "Login failed - check the email address and password"

    @staticmethod
    def _hidden_fields(html: str) -> dict[str, str]:
        out: dict[str, str] = {}
        for tag in _HIDDEN_RE.findall(html):
            name = _NAME_RE.search(tag)
            if not name:
                continue
            value = _VALUE_RE.search(tag)
            out[name.group(1)] = value.group(1) if value else ""
        return out

    def _read_dashboard_context(self, html: str) -> None:
        """Pull ids and the pupil name straight off the dashboard.

        The page defines master_studentid / master_schoolID as plain JS vars, which
        is cheaper and more reliable than deriving them from the API, and it is the
        only place the pupil's name appears at all.
        """
        variables = dict(_MASTER_VAR_RE.findall(html))
        if sid := variables.get("master_studentid"):
            self.student_id = int(sid)
        if school := variables.get("master_schoolID"):
            self.school_id = int(school)
        self.school_name = variables.get("master_schoolName")
        if match := _STUDENT_NAME_RE.search(html):
            name = match.group(1).strip()
            # Rendered "Surname, Forename" in the header.
            if "," in name:
                surname, _, forename = name.partition(",")
                name = f"{forename.strip()} {surname.strip()}".strip()
            self.student_name = name

    # ---------------------------------------------------------------- core

    def _get(self, path: str, _retry: bool = True):
        """Call a backend api/v1 path through the portal's proxy.

        An expired session is not reported as a 401 or a redirect to the login
        page - the proxy raises server-side and returns **HTTP 500** with a generic
        ASP.NET error body. That is indistinguishable from a real server fault, so
        the only reliable response is to log in again and retry once: if the retry
        succeeds the session had simply lapsed, and if the fresh login fails the
        credentials are genuinely wrong.
        """
        resp = self._s.post(
            f"{BASE_URL}{PROXY_PATH}",
            json={"url": path, "schoolID": "", "contactID": ""},
            headers={"Content-Type": "application/json;charset=utf-8"},
            timeout=30,
        )
        if resp.status_code == 401 or DASHBOARD_MARKER in resp.text[:200]:
            raise MCASAuthError("Session expired")
        if resp.status_code == 500 and _retry:
            _LOGGER.debug("Proxy returned 500; re-authenticating and retrying once")
            self.login()  # raises MCASAuthError if the credentials no longer work
            return self._get(path, _retry=False)
        if resp.status_code != 200:
            raise MCASError(f"{path} -> HTTP {resp.status_code}")
        payload = resp.json().get("d")
        if payload in (None, ""):
            return None
        if isinstance(payload, str) and payload.startswith(_NOT_FOUND):
            # Wrong path, or the wrong number of path parameters.
            # Redact ids: paths embed the student and school id, and debug logs
            # get pasted into issue reports.
            _LOGGER.debug(
                "MCAS reported no such route: %s", re.sub(r"\d{3,}", "<id>", path)
            )
            return None
        try:
            return json.loads(payload)
        except (ValueError, TypeError):
            return payload  # an HTML fragment

    def ensure_session(self) -> None:
        """Re-login if the session has lapsed."""
        if self.student_id is None:
            self.login()

    # ------------------------------------------------------------ fetchers

    def user_details(self) -> dict | None:
        """The signed-in parent and the pupils attached to the account."""
        return self._get(EP_USER_DETAILS)

    def load_year_id(self) -> int | None:
        """Current academic YearID, needed by the behaviour endpoint."""
        data = self._get(EP_STUDENT_YEARS.format(sid=self.student_id))
        rows = (data or {}).get("Table") or []
        if rows:
            self.year_id = rows[0].get("YearID")
        return self.year_id

    def attendance(self, day: date) -> AttendanceDay:
        """Registration marks for one day. MCAS serves a single day per call."""
        data = self._get(
            EP_ATTENDANCE.format(
                sid=self.student_id, y=day.year, m=day.month, d=day.day
            )
        )
        rows = (data or {}).get("Table") or [] if isinstance(data, dict) else []
        return AttendanceDay(day=day, periods=rows)

    def attendance_year(self) -> dict:
        """Year-to-date attendance totals and percentage, in a single call.

        `Table5` is one pre-aggregated row covering every register mark taken so
        far this academic year - the same figures behind the portal's own "Year to
        Date Attendance Analysis" widget - so this is far cheaper than summing
        `attendance()` over every school day. `percent` treats Late the same way
        `AttendanceDay.present` does (`PRESENT_MARK_SIGNS`), i.e. as in school.
        """
        if self.year_id is None:
            self.load_year_id()
        data = self._get(
            EP_ATTENDANCE_DETAIL.format(sid=self.student_id, yid=self.year_id)
        )
        rows = (data or {}).get("Table5") or [] if isinstance(data, dict) else []
        if not rows:
            return {}
        totals = rows[0]
        total = totals.get("TotalMarks") or 0
        present = totals.get("PresentMarks") or 0
        late = totals.get("LateMarks") or 0
        return {
            "total_marks": total,
            "present_marks": present,
            "late_marks": late,
            "authorised_absent_marks": totals.get("AbsentMarks") or 0,
            "unauthorised_absent_marks": totals.get("UAbsentMarks") or 0,
            "not_taken_marks": totals.get("NotTakenMarks") or 0,
            "percent": round((present + late) / total * 100, 1) if total else None,
        }

    def behaviour(self, day: date) -> list[dict]:
        """Behaviour events for one day. Returned as an HTML table, so parsed."""
        if self.year_id is None:
            self.load_year_id()
        html = self._get(
            EP_BEHAVIOUR.format(
                sid=self.student_id,
                yid=self.year_id,
                y=day.year,
                m=day.month,
                d=day.day,
            )
        )
        return self._parse_behaviour(html)

    @staticmethod
    def _parse_behaviour(html) -> list[dict]:
        if not html or not isinstance(html, str):
            return []
        soup = BeautifulSoup(html, "html.parser")
        headers = [th.get_text(strip=True) for th in soup.select("thead th")]
        events: list[dict] = []
        for row in soup.select("tbody tr"):
            cells = [td.get_text(" ", strip=True) for td in row.find_all("td")]
            if not cells:
                continue
            events.append(
                dict(zip(headers, cells, strict=False))
                if headers
                else {"Event": cells[-1]}
            )
        return events

    def behaviour_year(self) -> dict:
        """Whole-year behaviour in one call: points, events and a subject lookup.

        Strongly preferred over walking eventstable day by day - it is JSON rather
        than an HTML fragment, it is one request instead of one per day, and it is
        the only source of the points totals. `Adjustment` is the points value for
        an event; summing it reproduces the "Overall Total Points" figure shown on
        the portal's behaviour page.
        """
        if self.year_id is None:
            self.load_year_id()
        data = self._get(
            EP_BEHAVIOUR_DETAIL.format(sid=self.student_id, yid=self.year_id)
        )
        if not isinstance(data, dict):
            return {"events": [], "points": {}, "subjects": {}, "calendar": {}}

        subjects = {
            row.get("SubjectID"): row.get("SubjectName")
            for row in data.get("Table3") or []
        }
        events = []
        for row in data.get("Table") or []:
            events.append(
                {
                    "date": row.get("EventDate"),
                    "type": row.get("EventType"),
                    "points": row.get("Adjustment") or 0,
                    "subject": subjects.get(row.get("SubjectID")),
                    "id": row.get("EventRecordID"),
                }
            )
        events.sort(key=lambda e: e["date"] or "", reverse=True)

        calendar = self.calendar(data.get("Table1"))
        totals = (data.get("Table4") or [{}])[0]
        positive = sum(e["points"] for e in events if e["type"] == "Positive")
        negative = sum(e["points"] for e in events if e["type"] == "Negative")
        return {
            "events": events,
            "subjects": subjects,
            "calendar": calendar,
            "year_name": ((data.get("Table2") or [{}])[0]).get("YearName"),
            "points": {
                "total": positive - abs(negative),
                "positive": positive,
                "negative": abs(negative),
                "all_time_total": _as_int(totals.get("ShowTotalPointsAllTime")),
                "all_time_positive": _as_int(totals.get("PositivePointsAllTime")),
                "all_time_negative": _as_int(totals.get("NegativePointsAllTime")),
            },
        }

    def modules(self) -> dict[str, bool]:
        """Which MCAS modules this school has switched on.

        Used to avoid creating entities that can only ever read zero. Values come
        back as the strings "True"/"False" with inconsistent casing.
        """
        data = self._get(EP_CONFIGURATIONS)
        rows = (data or {}).get("Table") or [] if isinstance(data, dict) else []
        config = {r.get("KeyName"): str(r.get("KeyValue")) for r in rows}
        enabled = {}
        for name, key in MODULE_FLAGS.items():
            enabled[name] = config.get(key, "").strip().lower() == "true"
        return enabled

    def calendar(self, table1: list[dict]) -> dict[str, str]:
        """Map ISO date -> day type from the behaviour payload's calendar table."""
        out: dict[str, str] = {}
        for row in table1 or []:
            day = (row.get("Day") or "")[:10]
            if day:
                out[day] = DAY_STATUS.get(row.get("DayStatusCode"), "Unknown")
        return out

    def timetable(self) -> list[dict]:
        """Parse the rendered timetable grid for this week and the one after it.

        There is no API route for this - MCSTimetable.aspx is server-rendered - so
        the grid is read from the page. Each cell is a stack of divs (period, school,
        subject, class, teacher) whose `title` attributes hold the untruncated text,
        which is what gets used; the visible text is ellipsised.

        A plain GET only ever returns whichever week the portal currently considers
        "this week" - switching weeks is a WebForms postback through a week-selector
        dropdown, not a URL parameter. Without it, "next school day" and "next lesson"
        go empty every Friday evening, which is exactly the moment they matter most:
        the next school day falls in a week that was never fetched.
        """
        resp = self._s.get(f"{BASE_URL}{PAGE_TIMETABLE}", timeout=30)
        if "MCSParentLogin" in resp.url:
            # Bounced to the login page: the session has lapsed.
            raise MCASAuthError("Session expired")
        return self._parse_timetable_html(resp.text) + self._next_week_timetable(
            resp.text, resp.url
        )

    @staticmethod
    def _parse_timetable_html(html: str) -> list[dict]:
        soup = BeautifulSoup(html, "html.parser")
        lessons: list[dict] = []
        for table in soup.find_all("table"):
            headers = [th.get_text(" ", strip=True) for th in table.find_all("th")]
            if not headers or not any(
                d in " ".join(headers) for d in ("Monday", "Tuesday")
            ):
                continue
            days = [_parse_day_header(h) for h in headers]
            for row in table.find_all("tr")[1:]:
                for index, cell in enumerate(row.find_all("td")):
                    if index >= len(days):
                        break
                    divs = cell.find_all("div")
                    if len(divs) < 3:
                        continue
                    values = [
                        d.get("title") or d.get_text(" ", strip=True) for d in divs
                    ]
                    period, subject = values[0], values[2] if len(values) > 2 else None
                    if not subject:
                        continue
                    lessons.append(
                        {
                            "day": days[index][0],
                            "date": days[index][1],
                            "period": period,
                            "subject": subject,
                            "class": values[3] if len(values) > 3 else None,
                            "teacher": values[4] if len(values) > 4 else None,
                        }
                    )
            break
        return lessons

    def _next_week_timetable(self, html: str, page_url: str) -> list[dict]:
        """Follow the week-selector's own postback to the next week in its list.

        The dropdown already skips weeks with no timetable - a half term is just a
        gap between two option values - so "the option after the selected one" is
        always the next week that actually has lessons, however far off that is.

        Posts back to `page_url` - the GET's own final URL - rather than rebuilding
        it from PAGE_TIMETABLE: the .aspx path redirects to an extensionless one,
        and `requests` follows a redirected POST by replaying it as a GET, silently
        dropping the postback and returning the current week a second time.

        Returns [] rather than raising on anything unexpected: a missing "next
        school day" is far better than breaking every other sensor over it.
        """
        try:
            soup = BeautifulSoup(html, "html.parser")
            select = soup.find("select", attrs={"name": _WEEK_SELECT_NAME})
            if select is None:
                return []
            options = select.find_all("option")
            current = next((o for o in options if o.has_attr("selected")), None)
            if current is None:
                return []
            index = options.index(current)
            if index + 1 >= len(options):
                return []
            next_value = options[index + 1].get("value")
            if not next_value:
                return []
            form = self._hidden_fields(html)
            form["__EVENTTARGET"] = _WEEK_SELECT_NAME
            form["__EVENTARGUMENT"] = ""
            form[_WEEK_SELECT_NAME] = next_value
            resp = self._s.post(page_url, data=form, timeout=30)
            if resp.status_code != 200:
                return []
            return self._parse_timetable_html(resp.text)
        except Exception:  # a missing next week must never break every other sensor
            _LOGGER.debug("Could not fetch next week's timetable", exc_info=True)
            return []

    def reports(self) -> list[dict]:
        """School reports published to the parent."""
        data = self._get(EP_REPORTS.format(sid=self.student_id))
        return (data or {}).get("Table") or [] if isinstance(data, dict) else []

    def clubs_and_trips(self) -> list[dict]:
        """Clubs and trips the pupil is enrolled on."""
        data = self._get(EP_CLUBS.format(sid=self.student_id))
        return (data or {}).get("Table") or [] if isinstance(data, dict) else []

    def detentions(self) -> list[dict]:
        """Detentions recorded for the pupil."""
        data = self._get(EP_DETENTIONS.format(sid=self.student_id))
        if not isinstance(data, dict):
            return []
        return data.get("Detention") or []

    def dinner_balance(self) -> float | None:
        """Credit balance, scraped from the dashboard widget's HTML."""
        html = self._get(EP_DINNER.format(sid=self.student_id))
        if not html or not isinstance(html, str):
            return None
        match = re.search(r"£\s*(-?[\d,]+\.\d{2})", html)
        return float(match.group(1).replace(",", "")) if match else None


# Statuses worth surfacing as calendar events. School days and weekends are left
# out: a year of those would be ~190 one-day events, which is noise rather than
# information. What is worth seeing on a calendar is when the pupil is *not* in
# school.
NON_SCHOOL_STATUSES = {"Holiday", "Staff day"}


@dataclass
class SchoolCalendarEvent:
    """One contiguous run of calendar days sharing the same status."""

    start: date
    end: date  # Exclusive - the day after the run's last inclusive day.
    status: str


def events_from_calendar(calendar: dict[str, str]) -> list[SchoolCalendarEvent]:
    """Collapse a date -> status map into the holiday/staff-day runs worth showing.

    `calendar` is the per-day status map `MCASClient.calendar()` returns (ISO date
    strings, possibly out of order or with gaps). Consecutive days sharing a status
    worth surfacing become one event; a single Saturday or school day breaks the
    run even if the status either side is the same.
    """
    events: list[SchoolCalendarEvent] = []
    run_start: date | None = None
    run_end: date | None = None  # The run's last day so far, inclusive.
    run_status: str | None = None

    def flush() -> None:
        if run_status in NON_SCHOOL_STATUSES:
            events.append(
                SchoolCalendarEvent(
                    start=run_start,
                    end=run_end + _dt.timedelta(days=1),
                    status=run_status,
                )
            )

    for iso_day in sorted(calendar):
        try:
            day = date.fromisoformat(iso_day)
        except ValueError:
            continue
        status = calendar[iso_day]
        contiguous = run_end is not None and day == run_end + _dt.timedelta(days=1)
        if contiguous and status == run_status:
            run_end = day
            continue
        if run_start is not None:
            flush()
        run_start = run_end = day
        run_status = status
    if run_start is not None:
        flush()
    return events
