"""Deterministic context: ages, birthdays, countdowns, chore rotation.

Nothing here calls the network or the model. Everything is a pure function of
the config plus the date you pass in, which is why the dashboard can recompute it
at render time even when the day's generated text is stale.
"""

import calendar as _calendar
from datetime import date, datetime


def anniversary(year, month, day):
    """Return the given month/day as it falls in `year`.

    February 29 exists only in leap years; in other years the anniversary is
    observed on February 28, so a leap-day birthday still counts down to a
    real date instead of raising ValueError. Any other invalid month/day is a
    config error and is left to raise.
    """
    if (month, day) == (2, 29) and not _calendar.isleap(year):
        return date(year, 2, 28)
    return date(year, month, day)


def compute_age(dob, today):
    """Return age on `today` given a date-of-birth."""
    age = today.year - dob.year
    # Compare against the observed anniversary rather than the raw month/day,
    # so someone born on February 29 ages up on February 28 in common years —
    # the same day compute_birthday_info counts down to.
    if today < anniversary(today.year, dob.month, dob.day):
        age -= 1
    return age


def parse_dob(value):
    """Parse a YYYY-MM-DD date of birth from config."""
    if isinstance(value, date):
        return value
    return datetime.strptime(str(value), "%Y-%m-%d").date()


def compute_birthday_info(person, today):
    """Return birthday countdown info for one person."""
    dob = parse_dob(person["date_of_birth"])
    current_age = compute_age(dob, today)

    birthday_this_year = anniversary(today.year, dob.month, dob.day)
    if birthday_this_year < today:
        next_birthday = anniversary(today.year + 1, dob.month, dob.day)
        turning = current_age + 1
    elif birthday_this_year == today:
        next_birthday = birthday_this_year
        turning = current_age
    else:
        next_birthday = birthday_this_year
        turning = current_age + 1

    return {
        "name": person["name"],
        "current_age": current_age,
        "turning": turning,
        "days_until_birthday": (next_birthday - today).days,
        "birthday_date": next_birthday.strftime("%-d %B"),
    }


def parse_monthday(value):
    """Validate an annual MM/DD date, using a leap year to allow 29 February."""
    month, day = (int(part) for part in str(value).split("/"))
    if not (1 <= month <= 12 and 1 <= day <= 31):
        raise ValueError("Month or day is out of range")
    return date(2000, month, day)


def compute_special_date_info(special_date, today):
    """Return countdown info for one recurring special date (MM/DD)."""
    annual = parse_monthday(special_date["date"])
    month, day = annual.month, annual.day
    target = anniversary(today.year, month, day)
    if target < today:
        # Recompute from month/day rather than bumping the year: a Feb 28 that
        # was rolled back from Feb 29 must become Feb 29 again in a leap year.
        target = anniversary(today.year + 1, month, day)
    return {
        "title": special_date["title"],
        "emoji": special_date.get("emoji", ""),
        "days_until": (target - today).days,
        "date_display": target.strftime("%-d %B"),
    }


# The keys a chore's `days` list holds, Monday first — the order
# `date.weekday()` counts in.
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")

# The longest gap an `every` may name. A chore due less than once a year is a
# special date.
LONGEST_INTERVAL = 365


def chore_weekdays(chore):
    """The weekdays a chore is limited to, as sorted `date.weekday()` numbers.

    Empty when it names none, which means it is not limited by weekday. A
    hand-written file may say `Monday` or `MON`; the first three letters
    decide, and a word that is not a day is ignored rather than raised, so one
    typo cannot take the chores off the dashboard. Nor is a value that is no
    list at all, such as a number.
    """
    days = chore.get("days")
    if isinstance(days, str):
        days = [days]
    if not isinstance(days, (list, tuple)):
        return []
    found = set()
    for day in days:
        key = str(day).strip().lower()[:3]
        if key in WEEKDAYS:
            found.add(WEEKDAYS.index(key))
    return sorted(found)


def chore_interval(chore):
    """`(every, start)` for a chore due every few days, or None.

    `start` is the ordinal of the first day it is due. A chore with no usable
    `starting` counts from ordinal 1, so the interval still holds. Anything
    that is not a whole number from 2 to LONGEST_INTERVAL is no interval: one
    is every day, which is the chore with no schedule at all.
    """
    every = chore.get("every")
    if isinstance(every, bool) or not isinstance(every, (int, str)):
        return None
    try:
        every = int(every)
    except ValueError:
        return None
    if not 2 <= every <= LONGEST_INTERVAL:
        return None
    try:
        start = parse_dob(chore.get("starting")).toordinal()
    except (TypeError, ValueError):
        start = 1
    return every, start


def chore_turn(chore, day):
    """Who has `chore` on `day`, or None when it is not due then.

    Three schedules, read in this order:

    * `days` — only on those weekdays.
    * `every` and `starting` — every that many days, from that date on.
    * neither — every day.

    **The turn moves on each day the chore is due, not each calendar day.** A
    weekly chore stepped by calendar days would advance seven places between
    one Monday and the next, which for seven people is no rotation at all. So
    the position is the count of due days up to this one, modulo the number of
    people. It is a function of the date alone: nothing is stored, and a
    dashboard switched off for a month comes back on the right person.

    The every-day chore counts by day of the year, the scheduled ones from a
    fixed day, so neither depends on when the chore was added.
    """
    choices = chore.get("choices") or []
    if not choices:
        return None
    weekdays = chore_weekdays(chore)
    if weekdays:
        if day.weekday() not in weekdays:
            return None
        # Ordinal 1 is a Monday, so this is whole weeks since then.
        week = (day.toordinal() - 1) // 7
        turn = week * len(weekdays) + weekdays.index(day.weekday())
    else:
        interval = chore_interval(chore)
        if interval:
            every, start = interval
            since = day.toordinal() - start
            if since < 0 or since % every:
                return None
            turn = since // every
        else:
            turn = day.timetuple().tm_yday
    return choices[turn % len(choices)]


def compute_chore_assignments(recurring, today):
    """Whose turn each chore due on `today` is. A chore not due is left out."""
    assignments = []
    for chore in recurring or []:
        assigned_to = chore_turn(chore, today)
        if assigned_to is None:
            continue
        assignments.append({
            "emoji": chore.get("emoji", ""),
            "title": chore["title"],
            "assigned_to": assigned_to,
        })
    return assignments


def next_turn(chore, today):
    """The first day from `today` on that `chore` is due, and whose turn it is.

    None for a chore with nobody in its rotation. The search is bounded by the
    longest interval: a weekday comes round within seven days, an interval
    within LONGEST_INTERVAL of its start.
    """
    if not chore.get("choices"):
        return None
    first = today.toordinal()
    interval = chore_interval(chore)
    if interval and not chore_weekdays(chore):
        first = max(first, interval[1])
    for ordinal in range(first, first + LONGEST_INTERVAL + 1):
        day = date.fromordinal(ordinal)
        assigned_to = chore_turn(chore, day)
        if assigned_to is not None:
            return {"date": day, "assigned_to": assigned_to}
    return None


def build_countdowns(people, special_dates, today, limit=None):
    """Birthdays and special dates merged into one list, soonest first."""
    countdowns = []
    for person in people or []:
        info = compute_birthday_info(person, today)
        countdowns.append({
            "emoji": "🎂",
            "title": f"{info['name']}'s birthday",
            "days": info["days_until_birthday"],
        })
    for special_date in special_dates or []:
        try:
            info = compute_special_date_info(special_date, today)
        except (ValueError, KeyError):
            # Old or hand-edited dates stay available for repair in settings;
            # one invalid entry must not stop every countdown or the daily run.
            continue
        countdowns.append({
            "emoji": info["emoji"] or "📅",
            "title": info["title"],
            "days": info["days_until"],
        })
    countdowns.sort(key=lambda c: c["days"])
    return countdowns[:limit] if limit else countdowns
