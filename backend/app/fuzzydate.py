"""Imprecise historical dates: "Circa 1938", "Summer 1965", "Early 1940s",
"June 3, 1952", "1950–1955", "Christmas 1965".

parse() turns free text into a normalized display string plus a sortable
[start, end] date range. parse(result.display) always yields the same
result, so the display string alone is enough to store and restore a date."""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, replace
from datetime import date, timedelta

MIN_YEAR = 1800


class DateParseError(ValueError):
    pass


HINT = "Try something like 1952, June 1952, Summer 1965, 1940s, Circa 1938, or 1950–1955."

MONTHS = {
    "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3,
    "april": 4, "apr": 4, "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7,
    "august": 8, "aug": 8, "september": 9, "sept": 9, "sep": 9,
    "october": 10, "oct": 10, "november": 11, "nov": 11, "december": 12, "dec": 12,
}
MONTH_NAMES = [calendar.month_name[i] for i in range(13)]
SEASONS = {"spring": "Spring", "summer": "Summer", "fall": "Fall", "autumn": "Autumn", "winter": "Winter"}


@dataclass(frozen=True)
class FuzzyDate:
    display: str
    start: date | None
    end: date | None
    precision: str  # day | month | season | year | decade | range | unknown
    circa: bool = False

    @property
    def is_unknown(self) -> bool:
        return self.start is None

    def describe(self) -> str:
        """Plain-language reading of the date, shown next to the input."""
        if self.start is None or self.end is None:
            return "No date"
        if self.start == self.end:
            return _fmt_day(self.start)
        if self.precision == "month" and not self.circa:
            return f"Sometime in {MONTH_NAMES[self.start.month]} {self.start.year}"
        if self.precision == "year" and not self.circa:
            return f"Sometime in {self.start.year}"
        return f"Sometime between {_fmt_bound(self.start, self.end)}"

    def xmp_date(self) -> str | None:
        """Most precise value safe to put in XMP photoshop:DateCreated."""
        if self.start is None or self.circa:
            return None
        if self.precision == "day" and self.start == self.end:
            return self.start.isoformat()
        if self.precision == "month":
            return f"{self.start.year:04d}-{self.start.month:02d}"
        if self.precision in ("year", "season") and self.start.year == self.end.year:
            return f"{self.start.year:04d}"
        return None


UNKNOWN = FuzzyDate("", None, None, "unknown")


def _fmt_day(d: date) -> str:
    return f"{MONTH_NAMES[d.month]} {d.day}, {d.year}"


def _fmt_bound(start: date, end: date) -> str:
    if (start.month, start.day) == (1, 1) and (end.month, end.day) == (12, 31):
        return f"{start.year} and {end.year}"
    if start.day == 1 and end.day == calendar.monthrange(end.year, end.month)[1]:
        return f"{MONTH_NAMES[start.month]} {start.year} and {MONTH_NAMES[end.month]} {end.year}"
    return f"{_fmt_day(start)} and {_fmt_day(end)}"


def _month_end(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def _year(token: str) -> int:
    """'54, 54 and 1954 all mean 1954. Two-digit years are read as 19xx; the
    live "Understood as…" preview makes a wrong guess easy to spot."""
    token = token.strip().lstrip("'")
    if len(token) == 2:
        return 1900 + int(token)
    return int(token)


def _check_year(y: int) -> int:
    if y < MIN_YEAR or y > date.today().year + 1:
        raise DateParseError(f"{y} doesn't look like the right year. {HINT}")
    return y


def _year_range(y1: int, y2: int, display: str, precision: str = "range") -> FuzzyDate:
    _check_year(y1), _check_year(y2)
    if y2 < y1:
        raise DateParseError(f"The second year comes before the first. {HINT}")
    return FuzzyDate(display, date(y1, 1, 1), date(y2, 12, 31), precision)


YEAR = r"(\d{4}|'?\d{2})"
MONTH = r"(" + "|".join(sorted(MONTHS, key=len, reverse=True)) + r")\.?"
ORD = r"(?:st|nd|rd|th)?"
DASH = r"\s*(?:-|–|—|to|through|thru|until)\s*"

_HOLIDAYS: list[tuple[str, str, object]] = [
    # pattern, display name, (month, day) or callable(year) -> (start, end)
    (r"christmas eve", "Christmas Eve", (12, 24)),
    (r"christmas|xmas", "Christmas", (12, 25)),
    (r"new year'?s eve", "New Year's Eve", (12, 31)),
    (r"new year'?s(?: day)?", "New Year's Day", (1, 1)),
    (r"halloween", "Halloween", (10, 31)),
    (r"(?:the )?(?:fourth|4th) of july|july (?:fourth|4th)|independence day", "Fourth of July", (7, 4)),
    (r"thanksgiving", "Thanksgiving", lambda y: (date(y, 11, 22), date(y, 11, 28))),
    (r"easter", "Easter", lambda y: (date(y, 3, 22), date(y, 4, 25))),
]


def _parse_core(t: str) -> FuzzyDate:
    """Parse text with circa/before/after prefixes already removed."""
    # Christmas 1965 (first, so "4th of July 1976" keeps its name)
    for pattern, name, when in _HOLIDAYS:
        if m := re.fullmatch(r"(?:" + pattern + r")\s+(?:of\s+)?" + YEAR, t):
            y = _check_year(_year(m[1]))
            if callable(when):
                start, end = when(y)
                return FuzzyDate(f"{name} {y}", start, end, "range")
            d = date(y, *when)
            return FuzzyDate(f"{name} {y}", d, d, "day")
    # 1952-06-03
    if m := re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", t):
        return _day(int(m[1]), int(m[2]), int(m[3]))
    # 1952-06 (month) or 1950-55 (range)
    if m := re.fullmatch(r"(\d{4})\s*[-–—]\s*(\d{2})", t):
        y, n = int(m[1]), int(m[2])
        if 1 <= n <= 12:
            return _month(y, n)
        y2 = (y // 100) * 100 + n
        return _year_range(y, y2, f"{y}–{y2}")
    # 6/3/1952 (US order unless the first number can't be a month)
    if m := re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})", t):
        a, b = int(m[1]), int(m[2])
        y = int(m[3]) if len(m[3]) == 4 else 1900 + int(m[3])
        month, day = (b, a) if a > 12 else (a, b)
        return _day(y, month, day)
    # 6/1952
    if m := re.fullmatch(r"(\d{1,2})/(\d{4})", t):
        return _month(int(m[2]), int(m[1]))
    # June 3, 1952
    if m := re.fullmatch(MONTH + r"\s+(\d{1,2})" + ORD + r",?\s+" + YEAR, t):
        return _day(_year(m[3]), MONTHS[m[1]], int(m[2]))
    # 3 June 1952
    if m := re.fullmatch(r"(\d{1,2})" + ORD + r"\s+(?:of\s+)?" + MONTH + r",?\s+" + YEAR, t):
        return _day(_year(m[3]), MONTHS[m[2]], int(m[1]))
    # June 1952
    if m := re.fullmatch(MONTH + r",?\s+(?:of\s+)?" + YEAR, t):
        return _month(_year(m[2]), MONTHS[m[1]])
    # Summer 1965
    if m := re.fullmatch(r"(spring|summer|fall|autumn|winter)\s+(?:of\s+)?" + YEAR, t):
        return _season(m[1], _check_year(_year(m[2])))
    # Early 1940s / 1940s / '40s / 40s
    if m := re.fullmatch(r"(?:(early|mid|late)[\s-]+)?(?:the\s+)?(\d{3}0|'?\d0)'?s", t):
        digits = m[2].lstrip("'")
        decade = int(digits) if len(digits) == 4 else 1900 + int(digits)
        qualifier = m[1]
        offsets = {None: (0, 9), "early": (0, 3), "mid": (4, 6), "late": (7, 9)}[qualifier]
        prefix = f"{qualifier.capitalize()} " if qualifier else ""
        result = _year_range(decade + offsets[0], decade + offsets[1], f"{prefix}{decade}s", "decade")
        return result
    # Between 1950 and 1955
    if m := re.fullmatch(r"between\s+" + YEAR + r"\s+and\s+" + YEAR, t):
        y1, y2 = _year(m[1]), _year(m[2])
        return _year_range(y1, y2, f"{y1}–{y2}")
    # 1950–1955 / 1950 to 1955
    if m := re.fullmatch(YEAR + DASH + YEAR, t):
        y1, y2 = _year(m[1]), _year(m[2])
        return _year_range(y1, y2, f"{y1}–{y2}")
    # 1952
    if m := re.fullmatch(YEAR, t):
        y = _check_year(_year(m[1]))
        return _year_range(y, y, str(y), "year")
    raise DateParseError(f"Sorry, that date wasn't understood. {HINT}")


def _day(y: int, month: int, day: int) -> FuzzyDate:
    _check_year(y)
    try:
        d = date(y, month, day)
    except ValueError:
        raise DateParseError(f"That day doesn't exist on the calendar. {HINT}") from None
    return FuzzyDate(_fmt_day(d), d, d, "day")


def _month(y: int, month: int) -> FuzzyDate:
    _check_year(y)
    if not 1 <= month <= 12:
        raise DateParseError(f"There's no month {month}. {HINT}")
    return FuzzyDate(f"{MONTH_NAMES[month]} {y}", date(y, month, 1), _month_end(y, month), "month")


def _season(word: str, y: int) -> FuzzyDate:
    name = SEASONS[word]
    if word == "winter":
        start, end = date(y, 12, 1), _month_end(y + 1, 2)
    else:
        first = {"spring": 3, "summer": 6, "fall": 9, "autumn": 9}[word]
        start, end = date(y, first, 1), _month_end(y, first + 2)
    return FuzzyDate(f"{name} {y}", start, end, "season")


def _shift_years(d: date, years: int) -> date:
    try:
        return d.replace(year=d.year + years)
    except ValueError:  # Feb 29
        return d.replace(year=d.year + years, day=28)


def parse(text: str | None) -> FuzzyDate:
    if text is None:
        return UNKNOWN
    t = re.sub(r"\s+", " ", text.strip().lower()).rstrip(".")
    if t in ("", "unknown", "?", "n/a", "no date"):
        return UNKNOWN

    circa = False
    if t.endswith("?"):
        circa, t = True, t.rstrip("? ")
    if m := re.match(r"(?:(?:circa|ca|c|about|around|approx|approximately|abt)(?:\.\s*|\s+)|~\s*)(?=\S)", t):
        circa, t = True, t[m.end():]

    if m := re.fullmatch(r"(before|pre|after|post)[\s-]+" + YEAR, t):
        y = _check_year(_year(m[2]))
        if m[1] in ("before", "pre"):
            result = FuzzyDate(f"Before {y}", date(y - 10, 1, 1), date(y - 1, 12, 31), "range")
        else:
            result = FuzzyDate(f"After {y}", date(y + 1, 1, 1), date(y + 10, 12, 31), "range")
    else:
        result = _parse_core(t)

    if circa:
        assert result.start and result.end
        result = replace(
            result,
            display=f"Circa {result.display}",
            start=_shift_years(result.start, -2),
            end=_shift_years(result.end, 2),
            circa=True,
        )
    return result


def describe_text(text: str) -> dict:
    """For the live preview under the date field."""
    try:
        fd = parse(text)
    except DateParseError as e:
        return {"ok": False, "message": str(e)}
    return {
        "ok": True,
        "display": fd.display,
        "description": fd.describe(),
        "start": fd.start.isoformat() if fd.start else None,
        "end": fd.end.isoformat() if fd.end else None,
        "precision": fd.precision,
    }


def ensure_not_future(fd: FuzzyDate) -> None:
    if fd.start and fd.start > date.today() + timedelta(days=1):
        raise DateParseError("That date is in the future.")
