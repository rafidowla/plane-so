# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""FORK: read a holiday CSV (``date,name[,portion]``). Pure parsing, no database access."""

# Python imports
import csv
import io
import re
from datetime import date

from plane.utils.time_tracking.entries import refuse

MAX_BYTES = 256 * 1024
MAX_ROWS = 500
MAX_NAME = 200
_ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def _unreadable():
    refuse("invalid_csv", "This file could not be read as CSV.")


def _records(text):
    """``[(record_number, cells)]`` for the non-blank records; the first one is the header."""
    if not isinstance(text, str) or "\x00" in text:
        _unreadable()
    try:
        size = len(text.encode("utf-8"))
    except UnicodeEncodeError:
        _unreadable()
    if size > MAX_BYTES:
        refuse("file_too_large", "The file is too big. The limit is 256 KB.")
    records = []
    try:
        reader = csv.reader(io.StringIO(text.removeprefix("\ufeff"), newline=""), strict=True)
        for number, cells in enumerate(reader, start=1):
            cells = [c.strip() for c in cells]
            if not any(cells):
                continue
            records.append((number, cells))
            if len(records) > MAX_ROWS + 1:
                refuse("too_many_rows", "The file has too many rows. The limit is 500.")
    except csv.Error:
        _unreadable()
    return records


def _date_of(value):
    if _ISO_DATE.fullmatch(value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    return None


def parse(text):
    """``(rows, errors)``: rows are ``{row, date, name, portion}``; errors ``{row, code, message}``."""
    records = _records(text)
    header = [c.lower() for c in records[0][1]] if records else []
    if not {"date", "name"} <= set(header) <= {"date", "name", "portion"} or len(set(header)) != len(header):
        refuse("invalid_header", "The first line must be date,name or date,name,portion.")
    rows, errors, seen = [], [], set()
    for number, cells in records[1:]:

        def fail(code, message):
            errors.append({"row": number, "code": code, "message": message})

        values = dict(zip(header, cells))
        day = _date_of(values.get("date", ""))
        name = values.get("name", "")
        portion = values.get("portion", "").lower() or "full"
        repeated = day in seen
        if day:
            seen.add(day)
        if any(cells[len(header) :]):
            fail("invalid_row", "This row has too many columns.")
        elif day is None:
            fail("invalid_date", "Write the date as YYYY-MM-DD.")
        elif repeated:
            fail("duplicate_date", "This date is in the file twice.")
        elif not name or len(name) > MAX_NAME:
            fail("invalid_name", "Give a name of 200 characters or less.")
        elif portion not in ("full", "half"):
            fail("invalid_portion", "Portion must be full or half.")
        else:
            rows.append({"row": number, "date": day, "name": name, "portion": portion})
    return rows, errors
