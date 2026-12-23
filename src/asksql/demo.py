"""A small bike share company in an invented city. Always the same data."""

from __future__ import annotations

import random
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from .policy import Policy

Row = tuple[object, ...]

DDL = """
CREATE TABLE station (id INTEGER PRIMARY KEY, name TEXT NOT NULL, district TEXT NOT NULL,
    docks INTEGER NOT NULL);
CREATE TABLE bike (id INTEGER PRIMARY KEY, model TEXT NOT NULL, is_electric INTEGER NOT NULL,
    bought_on DATE NOT NULL, status TEXT NOT NULL);
CREATE TABLE member (id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL,
    plan TEXT NOT NULL, joined_on DATE NOT NULL);
CREATE TABLE ride (id INTEGER PRIMARY KEY, bike_id INTEGER NOT NULL REFERENCES bike (id),
    member_id INTEGER NOT NULL REFERENCES member (id),
    start_station_id INTEGER NOT NULL REFERENCES station (id),
    end_station_id INTEGER NOT NULL REFERENCES station (id),
    started_at TIMESTAMP NOT NULL, minutes INTEGER NOT NULL, price NUMERIC(8, 2) NOT NULL);
CREATE TABLE repair (id INTEGER PRIMARY KEY, bike_id INTEGER NOT NULL REFERENCES bike (id),
    reported_on DATE NOT NULL, problem TEXT NOT NULL, cost NUMERIC(8, 2) NOT NULL);
CREATE TABLE staff_salary (id INTEGER PRIMARY KEY, name TEXT NOT NULL, amount NUMERIC(10, 2));
"""
POLICY = Policy(
    tables=["station", "bike", "member", "ride", "repair"], hidden_columns=["member.email"]
)
STATIONS: list[Row] = [
    (1, "Old Harbour", "Port", 30),
    (2, "Fish Market", "Port", 18),
    (3, "Lighthouse", "Port", 12),
    (4, "Town Hall", "Centre", 40),
    (5, "Opera", "Centre", 26),
    (6, "Museum", "Centre", 22),
    (7, "Cathedral", "Centre", 20),
    (8, "North Park", "Hills", 16),
    (9, "Observatory", "Hills", 10),
    (10, "Campus", "Hills", 36),
    (11, "Stadium", "Riverside", 34),
    (12, "Watermill", "Riverside", 14),
]
FIRST = "Ada Bruno Chidi Dara Elif Farid Greta Hana Ivo Jun Kaya Lena Milo Nia Omar Pia".split()
LAST = "Adler Berg Costa Duarte Evans Fontaine Gupta Holm Ito Jansen Kovac Lund".split()

# Rides per hour of the day: two peaks, few at night.
HOURS = [1] * 6 + [5, 9, 9, 4, 4, 5, 6, 5, 4, 5, 8, 10, 8, 5, 4, 3, 2, 1]


def rows() -> dict[str, list[Row]]:
    rng = random.Random(42)
    day = datetime(2025, 1, 1)
    models = (("Swift", 0), ("Cargo", 0), ("Volt", 1), ("Volt Max", 1))
    bikes: list[Row] = []
    for bike_id in range(1, 121):
        model, electric = rng.choices(models, (50, 10, 30, 10))[0]
        bought = (day - timedelta(days=rng.randrange(30, 900))).date().isoformat()
        status = rng.choices(("available", "in repair", "retired"), (85, 10, 5))[0]
        bikes.append((bike_id, model, electric, bought, status))
    members: list[Row] = []
    for member_id in range(1, 401):
        first, last = rng.choice(FIRST), rng.choice(LAST)
        plan = rng.choices(("basic", "plus", "student"), (50, 20, 30))[0]
        joined = (day + timedelta(days=rng.randrange(-300, 330))).date().isoformat()
        email = f"{first}.{last}{member_id}@example.com".lower()
        members.append((member_id, f"{first} {last}", email, plan, joined))
    rides: list[Row] = []
    for ride_id in range(1, 6001):
        bike = rng.choice(bikes)
        started = day + timedelta(
            days=min(364, max(0, int(rng.gauss(200, 80)))),
            hours=rng.choices(range(24), HOURS)[0],
            minutes=rng.randrange(60),
        )
        minutes = max(2, int(rng.expovariate(1 / 18)))
        price = round(1 + minutes * (0.2 if bike[2] else 0.1), 2)
        start, end = rng.randrange(1, 13), rng.randrange(1, 13)
        member = rng.randrange(1, 401)
        when = started.isoformat(sep=" ")
        rides.append((ride_id, bike[0], member, start, end, when, minutes, price))
    problems = ("flat tyre", "brakes", "chain", "battery", "lights")
    repairs: list[Row] = [
        (
            number,
            rng.randrange(1, 121),
            (day + timedelta(days=rng.randrange(365))).date().isoformat(),
            rng.choice(problems),
            round(rng.uniform(8, 140), 2),
        )
        for number in range(1, 301)
    ]
    salaries: list[Row] = [(1, "Secret Person", 99999.0)]
    return {
        "station": STATIONS,
        "bike": bikes,
        "member": members,
        "ride": rides,
        "repair": repairs,
        "staff_salary": salaries,
    }


def create(path: Path) -> None:
    if path.exists():
        raise ValueError(f"{path} already exists")
    conn = sqlite3.connect(path)
    with conn:
        conn.executescript(DDL)
        for table, data in rows().items():
            marks = ", ".join("?" * len(data[0]))
            conn.executemany(f"INSERT INTO {table} VALUES ({marks})", data)
    conn.close()
