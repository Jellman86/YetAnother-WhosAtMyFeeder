"""Stored capture times compare as UTC instants in every form older installs wrote (#1196)."""

import sqlite3
from datetime import datetime

import pytest

from app.repositories.utc_window import stored_utc_sql, utc_window_conditions


@pytest.fixture
def db():
    connection = sqlite3.connect(":memory:")
    connection.execute("CREATE TABLE detections (id INTEGER PRIMARY KEY, detection_time TEXT)")
    connection.execute("CREATE INDEX idx_detections_time ON detections(detection_time)")
    yield connection
    connection.close()


@pytest.mark.parametrize(
    ("stored", "utc"),
    [
        ("2034-03-10 01:00:00", "2034-03-10 01:00:00"),
        ("2034-03-10 01:00:00.123456", "2034-03-10 01:00:00.123456"),
        ("2034-03-10T01:00:00", "2034-03-10 01:00:00"),
        ("2034-03-10 01:00:00Z", "2034-03-10 01:00:00"),
        ("2034-03-10T01:00:00.5Z", "2034-03-10 01:00:00.500000"),
        ("2034-03-10 01:00:00+05:30", "2034-03-09 19:30:00"),
        ("2034-03-10 15:30:15.123456+06:00", "2034-03-10 09:30:15.123456"),
        ("2034-03-09T22:00:00.000001-05:00", "2034-03-10 03:00:00.000001"),
        ("2034-03-10 01:00:00.123", "2034-03-10 01:00:00.123000"),
        ("2034-03-10 01:00:00.12345Z", "2034-03-10 01:00:00.123450"),
        ("2034-03-10T01:00:00.999999+01:00", "2034-03-10 00:00:00.999999"),
        ("2034-03-10 01:00:00.000000", "2034-03-10 01:00:00"),
        ("2034-03-10T01:00:00.000000+01:00", "2034-03-10 00:00:00"),
        ("not a time", None),
    ],
)
def test_each_stored_form_reads_as_canonical_utc_text(db, stored, utc):
    (value,) = db.execute(f"SELECT {stored_utc_sql('?1')}", (stored,)).fetchone()
    assert value == utc


def _inside(db, conditions, params) -> list[str]:
    rows = db.execute(
        f"SELECT detection_time FROM detections WHERE {' AND '.join(conditions)} ORDER BY id", params
    ).fetchall()
    return [row[0] for row in rows]


def test_the_window_admits_by_instant_at_both_ends(db):
    stored = [
        "2034-03-10 01:00:00+05:30",  # 2034-03-09 19:30 UTC: before
        "2034-03-09 22:00:00-05:00",  # 2034-03-10 03:00 UTC: inside
        "2034-03-10 00:00:00",  # the start itself: inside
        "2034-03-10 23:59:59.999999",  # the last instant: inside only when the end is inclusive
        "2034-03-10 22:00:00-05:00",  # 2034-03-11 03:00 UTC: after
        "2034-03-11T00:30:00+14:00",  # 2034-03-10 10:30 UTC: inside although its date is the next day
    ]
    db.executemany("INSERT INTO detections (detection_time) VALUES (?)", [(value,) for value in stored])
    start, last = datetime(2034, 3, 10), datetime(2034, 3, 10, 23, 59, 59, 999999)

    inclusive = _inside(db, *utc_window_conditions("detection_time", start, last, end_inclusive=True))
    exclusive = _inside(db, *utc_window_conditions("detection_time", start, last, end_inclusive=False))

    assert inclusive == [stored[1], stored[2], stored[3], stored[5]]
    assert exclusive == [stored[1], stored[2], stored[5]]


def test_the_window_still_seeks_the_time_index(db):
    conditions, params = utc_window_conditions(
        "detection_time", datetime(2034, 3, 10), datetime(2034, 3, 11), end_inclusive=False
    )
    plan = db.execute(
        f"EXPLAIN QUERY PLAN SELECT id FROM detections WHERE {' AND '.join(conditions)}", params
    ).fetchall()
    assert any(
        "USING COVERING INDEX idx_detections_time (detection_time>? AND detection_time<?)" in row[3] for row in plan
    )


@pytest.mark.parametrize("instant", [datetime.min, datetime.max])
def test_raw_index_bounds_stay_inside_the_calendar(db, instant):
    stored = instant.isoformat(sep=" ")
    db.execute("INSERT INTO detections (detection_time) VALUES (?)", (stored,))

    assert _inside(db, *utc_window_conditions("detection_time", instant, instant, end_inclusive=True)) == [stored]


def test_zero_fractions_obey_the_same_inclusive_and_exclusive_edges(db):
    stored = ["2034-03-10 00:00:00", "2034-03-10 00:00:00.000000", "2034-03-10T01:00:00.000000+01:00"]
    db.executemany("INSERT INTO detections (detection_time) VALUES (?)", [(value,) for value in stored])
    instant = datetime(2034, 3, 10)

    assert _inside(db, *utc_window_conditions("detection_time", instant, instant, end_inclusive=True)) == stored
    assert _inside(db, *utc_window_conditions("detection_time", None, instant, end_inclusive=False)) == []
