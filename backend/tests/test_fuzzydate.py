from __future__ import annotations

from datetime import date

import pytest

from app.fuzzydate import DateParseError, parse

CASES = [
    # input, display, start, end, precision
    ("1952", "1952", date(1952, 1, 1), date(1952, 12, 31), "year"),
    ("circa 1938", "Circa 1938", date(1936, 1, 1), date(1940, 12, 31), "year"),
    ("c. 1938", "Circa 1938", date(1936, 1, 1), date(1940, 12, 31), "year"),
    ("about 1938", "Circa 1938", date(1936, 1, 1), date(1940, 12, 31), "year"),
    ("1938?", "Circa 1938", date(1936, 1, 1), date(1940, 12, 31), "year"),
    ("summer 1965", "Summer 1965", date(1965, 6, 1), date(1965, 8, 31), "season"),
    ("Winter of 1965", "Winter 1965", date(1965, 12, 1), date(1966, 2, 28), "season"),
    ("1940s", "1940s", date(1940, 1, 1), date(1949, 12, 31), "decade"),
    ("the 40's", "1940s", date(1940, 1, 1), date(1949, 12, 31), "decade"),
    ("'40s", "1940s", date(1940, 1, 1), date(1949, 12, 31), "decade"),
    ("early 1940s", "Early 1940s", date(1940, 1, 1), date(1943, 12, 31), "decade"),
    ("late 50s", "Late 1950s", date(1957, 1, 1), date(1959, 12, 31), "decade"),
    ("June 1952", "June 1952", date(1952, 6, 1), date(1952, 6, 30), "month"),
    ("jun. 1952", "June 1952", date(1952, 6, 1), date(1952, 6, 30), "month"),
    ("6/1952", "June 1952", date(1952, 6, 1), date(1952, 6, 30), "month"),
    ("1952-06", "June 1952", date(1952, 6, 1), date(1952, 6, 30), "month"),
    ("June 3, 1952", "June 3, 1952", date(1952, 6, 3), date(1952, 6, 3), "day"),
    ("3rd of June 1952", "June 3, 1952", date(1952, 6, 3), date(1952, 6, 3), "day"),
    ("6/3/1952", "June 3, 1952", date(1952, 6, 3), date(1952, 6, 3), "day"),
    ("25/12/1952", "December 25, 1952", date(1952, 12, 25), date(1952, 12, 25), "day"),
    ("1952-06-03", "June 3, 1952", date(1952, 6, 3), date(1952, 6, 3), "day"),
    ("1950-1955", "1950–1955", date(1950, 1, 1), date(1955, 12, 31), "range"),
    ("1950–55", "1950–1955", date(1950, 1, 1), date(1955, 12, 31), "range"),
    ("between 1950 and 1955", "1950–1955", date(1950, 1, 1), date(1955, 12, 31), "range"),
    ("1950 to 1955", "1950–1955", date(1950, 1, 1), date(1955, 12, 31), "range"),
    ("Christmas 1965", "Christmas 1965", date(1965, 12, 25), date(1965, 12, 25), "day"),
    ("xmas '65", "Christmas 1965", date(1965, 12, 25), date(1965, 12, 25), "day"),
    ("4th of July 1976", "Fourth of July 1976", date(1976, 7, 4), date(1976, 7, 4), "day"),
    ("Thanksgiving 1961", "Thanksgiving 1961", date(1961, 11, 22), date(1961, 11, 28), "range"),
    ("before 1950", "Before 1950", date(1940, 1, 1), date(1949, 12, 31), "range"),
    ("after 1950", "After 1950", date(1951, 1, 1), date(1960, 12, 31), "range"),
    ("circa 1940s", "Circa 1940s", date(1938, 1, 1), date(1951, 12, 31), "decade"),
    ("summer 54", "Summer 1954", date(1954, 6, 1), date(1954, 8, 31), "season"),
    ("june 54", "June 1954", date(1954, 6, 1), date(1954, 6, 30), "month"),
    ("june 3 54", "June 3, 1954", date(1954, 6, 3), date(1954, 6, 3), "day"),
    ("circa 38", "Circa 1938", date(1936, 1, 1), date(1940, 12, 31), "year"),
    ("50-55", "1950–1955", date(1950, 1, 1), date(1955, 12, 31), "range"),
]


@pytest.mark.parametrize("text,display,start,end,precision", CASES)
def test_parse(text, display, start, end, precision):
    fd = parse(text)
    assert (fd.display, fd.start, fd.end, fd.precision) == (display, start, end, precision)


@pytest.mark.parametrize("text", [c[0] for c in CASES])
def test_display_round_trips(text):
    fd = parse(text)
    assert parse(fd.display) == fd


@pytest.mark.parametrize("text", ["", "  ", "unknown", None])
def test_unknown(text):
    assert parse(text).is_unknown


@pytest.mark.parametrize("text", ["sometime", "February 30, 1952", "1650", "2999", "1955-1950", "13/13/1952"])
def test_rejects(text):
    with pytest.raises(DateParseError):
        parse(text)


def test_describe():
    assert parse("June 3 1952").describe() == "June 3, 1952"
    assert parse("June 1952").describe() == "Sometime in June 1952"
    assert parse("1952").describe() == "Sometime in 1952"
    assert parse("summer 1965").describe() == "Sometime between June 1965 and August 1965"
    assert parse("circa 1938").describe() == "Sometime between 1936 and 1940"


def test_xmp_date():
    assert parse("June 3 1952").xmp_date() == "1952-06-03"
    assert parse("June 1952").xmp_date() == "1952-06"
    assert parse("summer 1965").xmp_date() == "1965"
    assert parse("1952").xmp_date() == "1952"
    assert parse("circa 1938").xmp_date() is None
    assert parse("1940s").xmp_date() is None
