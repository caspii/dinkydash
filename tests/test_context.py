"""Ages, birthdays, countdowns and chore rotation.

Every test injects the date. Nothing here is allowed to depend on when it runs —
that was the bug class this suite exists to catch.
"""

from datetime import date

import pytest

from dinkydash.context import (anniversary, build_countdowns, chore_turn, compute_age,
                               compute_birthday_info, compute_chore_assignments,
                               compute_special_date_info, next_turn)


class TestAnniversary:
    def test_ordinary_date(self):
        assert anniversary(2026, 3, 15) == date(2026, 3, 15)

    def test_leap_day_in_a_leap_year_stays_put(self):
        assert anniversary(2028, 2, 29) == date(2028, 2, 29)

    def test_leap_day_is_observed_on_the_28th_otherwise(self):
        assert anniversary(2026, 2, 29) == date(2026, 2, 28)


class TestAge:
    def test_before_the_birthday(self):
        assert compute_age(date(2017, 3, 15), date(2026, 3, 14)) == 8

    def test_on_the_birthday(self):
        assert compute_age(date(2017, 3, 15), date(2026, 3, 15)) == 9

    def test_after_the_birthday(self):
        assert compute_age(date(2017, 3, 15), date(2026, 3, 16)) == 9

    def test_leap_day_child_ages_up_on_the_28th(self):
        # Born 29 Feb 2016; in 2026 the anniversary is observed on the 28th.
        assert compute_age(date(2016, 2, 29), date(2026, 2, 27)) == 9
        assert compute_age(date(2016, 2, 29), date(2026, 2, 28)) == 10


class TestBirthdayInfo:
    person = {"name": "Mia", "date_of_birth": "2017-03-15"}

    def test_counts_down_within_the_year(self):
        info = compute_birthday_info(self.person, date(2026, 3, 3))
        assert info["days_until_birthday"] == 12
        assert info["current_age"] == 8
        assert info["turning"] == 9

    def test_rolls_into_next_year_once_past(self):
        info = compute_birthday_info(self.person, date(2026, 3, 16))
        assert info["days_until_birthday"] == 364
        assert info["turning"] == 10

    def test_on_the_day_itself(self):
        info = compute_birthday_info(self.person, date(2026, 3, 15))
        assert info["days_until_birthday"] == 0
        assert info["turning"] == 9

    def test_accepts_a_real_date_object(self):
        # ruamel parses unquoted YAML dates into date objects.
        info = compute_birthday_info(
            {"name": "Theo", "date_of_birth": date(2019, 6, 20)}, date(2026, 6, 19)
        )
        assert info["days_until_birthday"] == 1


class TestSpecialDates:
    def test_counts_down_to_this_year(self):
        info = compute_special_date_info(
            {"title": "Christmas", "date": "12/25"}, date(2026, 9, 3)
        )
        assert info["days_until"] == 113

    def test_rolls_over_after_the_date_passes(self):
        info = compute_special_date_info(
            {"title": "Christmas", "date": "12/25"}, date(2026, 12, 26)
        )
        assert info["days_until"] == 364

    def test_leap_day_returns_to_the_29th_in_a_leap_year(self):
        # From 2027 the next 29 Feb is a real one, not the rolled-back 28th.
        info = compute_special_date_info(
            {"title": "Leap party", "date": "02/29"}, date(2027, 6, 1)
        )
        assert info["days_until"] == (date(2028, 2, 29) - date(2027, 6, 1)).days


class TestChoreRotation:
    chore = {"title": "Set the table", "emoji": "🍽", "choices": ["Mia", "Theo", "Ines"]}

    def test_rotates_by_day_of_year(self):
        first = compute_chore_assignments([self.chore], date(2026, 1, 1))
        second = compute_chore_assignments([self.chore], date(2026, 1, 2))
        assert first[0]["assigned_to"] != second[0]["assigned_to"]

    def test_is_stable_for_a_given_day(self):
        twice = [compute_chore_assignments([self.chore], date(2026, 9, 3))[0] for _ in range(2)]
        assert twice[0] == twice[1]

    def test_cycles_through_everyone(self):
        names = {
            compute_chore_assignments([self.chore], date(2026, 9, 3 + offset))[0]["assigned_to"]
            for offset in range(3)
        }
        assert names == {"Mia", "Theo", "Ines"}

    def test_skips_a_job_with_nobody_assigned(self):
        assert compute_chore_assignments([{"title": "Bins", "choices": []}], date(2026, 9, 3)) == []

    def test_handles_no_jobs_at_all(self):
        assert compute_chore_assignments(None, date(2026, 9, 3)) == []

    def test_next_turn_of_an_every_day_chore_is_today(self):
        today = date(2026, 9, 3)
        live = compute_chore_assignments([self.chore], today)[0]
        assert next_turn(self.chore, today) == {"date": today, "assigned_to": live["assigned_to"]}

    def test_next_turn_of_a_chore_with_nobody_is_none(self):
        assert next_turn({"title": "Bins", "choices": []}, date(2026, 9, 3)) is None


def due_days(chore, start, count):
    """The days `chore` is due among `count` days from `start`, with whose turn."""
    days = (date.fromordinal(start.toordinal() + offset) for offset in range(count))
    return [(day, chore_turn(chore, day)) for day in days if chore_turn(chore, day)]


class TestChoreOnCertainDays:
    """A chore limited to weekdays shows on those days and on no others."""

    people = ["Mia", "Theo", "Ines"]

    def test_shows_only_on_its_day(self):
        bins = {"title": "Bins", "choices": self.people, "days": ["mon"]}
        monday = date(2026, 11, 30)
        assert monday.weekday() == 0
        assert len(compute_chore_assignments([bins], monday)) == 1
        for offset in range(1, 7):
            other = date.fromordinal(monday.toordinal() + offset)
            assert compute_chore_assignments([bins], other) == []

    def test_the_turn_moves_on_each_time_it_is_due(self):
        bins = {"title": "Bins", "choices": self.people, "days": ["mon"]}
        turns = [who for _, who in due_days(bins, date(2026, 11, 30), 42)]
        assert len(turns) == 6
        assert turns[:3] == turns[3:]
        assert sorted(turns[:3]) == sorted(self.people)

    def test_seven_people_on_a_weekly_chore_all_get_a_turn(self):
        # Stepping by calendar day would give every Monday to the same person.
        seven = ["A", "B", "C", "D", "E", "F", "G"]
        bins = {"title": "Bins", "choices": seven, "days": ["mon"]}
        turns = [who for _, who in due_days(bins, date(2026, 11, 30), 49)]
        assert sorted(turns) == seven

    def test_several_days_take_turns_in_order_across_the_week(self):
        chore = {"title": "Hoover", "choices": ["Mia", "Theo"], "days": ["sat", "mon", "wed"]}
        due = due_days(chore, date(2026, 11, 30), 14)
        assert [day.weekday() for day, _ in due] == [0, 2, 5, 0, 2, 5]
        turns = [who for _, who in due]
        assert all(a != b for a, b in zip(turns, turns[1:]))

    def test_the_rotation_carries_over_new_year(self):
        bins = {"title": "Bins", "choices": self.people, "days": ["mon"]}
        turns = [who for _, who in due_days(bins, date(2026, 12, 14), 42)]
        assert turns[:3] == turns[3:]
        assert len(set(turns[:3])) == 3

    def test_full_day_names_and_capitals_are_read(self):
        chore = {"title": "Bins", "choices": self.people, "days": ["Monday", "WED"]}
        assert [day.weekday() for day, _ in due_days(chore, date(2026, 11, 30), 7)] == [0, 2]

    def test_a_single_day_written_as_a_string_is_read(self):
        chore = {"title": "Bins", "choices": self.people, "days": "tue"}
        assert [day.weekday() for day, _ in due_days(chore, date(2026, 11, 30), 7)] == [1]

    def test_days_that_are_not_days_leave_it_due_every_day(self):
        chore = {"title": "Bins", "choices": self.people, "days": ["funday"]}
        assert len(due_days(chore, date(2026, 11, 30), 7)) == 7

    @pytest.mark.parametrize("days", [2, True, 1.5, {"mon": True}, None, []])
    def test_days_that_are_not_a_list_leave_it_due_every_day(self, days):
        chore = {"title": "Bins", "choices": self.people, "days": days}
        assert len(due_days(chore, date(2026, 11, 30), 7)) == 7

    def test_next_turn_finds_the_coming_day(self):
        bins = {"title": "Bins", "choices": self.people, "days": ["mon"]}
        turn = next_turn(bins, date(2026, 12, 2))
        assert turn["date"] == date(2026, 12, 7)
        assert turn["assigned_to"] == chore_turn(bins, date(2026, 12, 7))


class TestChoreEveryFewDays:
    """A chore due every N days, counted from the day it starts."""

    people = ["Mia", "Theo", "Ines"]

    def chore(self, every, starting="2026-11-30"):
        return {"title": "Bath the dog", "choices": self.people,
                "every": every, "starting": starting}

    def test_every_other_day(self):
        due = due_days(self.chore(2), date(2026, 11, 30), 8)
        assert [day.day for day, _ in due] == [30, 2, 4, 6]

    def test_the_first_person_has_the_first_day_and_the_turn_moves_on(self):
        turns = [who for _, who in due_days(self.chore(4), date(2026, 11, 30), 24)]
        assert turns == self.people * 2

    def test_fortnightly_falls_on_the_same_weekday(self):
        due = due_days(self.chore(14, "2026-12-02"), date(2026, 12, 1), 60)
        assert {day.weekday() for day, _ in due} == {2}
        assert [(b - a).days for (a, _), (b, _) in zip(due, due[1:])] == [14, 14, 14, 14]

    def test_not_due_before_it_starts(self):
        assert due_days(self.chore(2, "2026-12-10"), date(2026, 11, 30), 10) == []
        assert next_turn(self.chore(2, "2026-12-10"), date(2026, 11, 30)) == {
            "date": date(2026, 12, 10), "assigned_to": "Mia"}

    def test_keeps_counting_through_a_leap_day_and_a_new_year(self):
        due = due_days(self.chore(4, "2027-12-20"), date(2027, 12, 20), 100)
        assert all((b - a).days == 4 for (a, _), (b, _) in zip(due, due[1:]))
        assert date(2028, 2, 29) > due[0][0]
        turns = [who for _, who in due]
        assert turns[:6] == self.people * 2

    def test_a_start_date_read_as_a_date_works(self):
        # ruamel hands back an unquoted date as a date, not a string.
        due = due_days(self.chore(2, date(2026, 11, 30)), date(2026, 11, 30), 4)
        assert [day.day for day, _ in due] == [30, 2]

    def test_a_missing_start_still_keeps_the_interval(self):
        chore = {"title": "Bath", "choices": self.people, "every": 3}
        due = due_days(chore, date(2026, 11, 30), 30)
        assert all((b - a).days == 3 for (a, _), (b, _) in zip(due, due[1:]))

    @pytest.mark.parametrize("every", [1, 0, -2, 366, "soon", None, True, 2.5, [2]])
    def test_an_unusable_interval_is_every_day(self, every):
        assert len(due_days(self.chore(every), date(2026, 11, 30), 7)) == 7

    def test_a_number_typed_as_text_is_read(self):
        assert len(due_days(self.chore("2"), date(2026, 11, 30), 8)) == 4

    def test_weekdays_win_when_a_file_names_both(self):
        chore = {**self.chore(2), "days": ["fri"]}
        assert [day.weekday() for day, _ in due_days(chore, date(2026, 11, 30), 7)] == [4]


class TestCountdowns:
    def test_merges_and_sorts_soonest_first(self):
        countdowns = build_countdowns(
            [{"name": "Mia", "date_of_birth": "2017-03-15"}],
            [{"title": "Christmas", "emoji": "🎄", "date": "12/25"}],
            date(2026, 9, 3),
        )
        assert [c["days"] for c in countdowns] == sorted(c["days"] for c in countdowns)
        assert countdowns[0]["title"] == "Christmas"  # 113 days vs 193

    def test_limit_takes_the_soonest(self):
        countdowns = build_countdowns(
            [{"name": "Mia", "date_of_birth": "2017-03-15"},
             {"name": "Theo", "date_of_birth": "2019-06-20"}],
            [{"title": "Christmas", "emoji": "🎄", "date": "12/25"}],
            date(2026, 9, 3), limit=2,
        )
        assert len(countdowns) == 2
        assert countdowns[0]["days"] <= countdowns[1]["days"]

    def test_empty_config_is_fine(self):
        assert build_countdowns(None, None, date(2026, 9, 3)) == []


@pytest.mark.parametrize("day", [date(2026, 1, 1), date(2026, 2, 28), date(2026, 12, 31)])
def test_rotation_never_indexes_out_of_range(day):
    chore = {"title": "Bins", "choices": ["A", "B"]}
    assert compute_chore_assignments([chore], day)[0]["assigned_to"] in {"A", "B"}
