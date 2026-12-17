"""The four trial emails: their words, their windows, and that each goes once.

`message` is pure and tested on plain dicts. The windows and the delivery run
against the scratch database, and skip without one. No test sends an email.
"""

import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from dinkydash import billing, mail, trial_mail
from tests.conftest import client_for
from web import create_app

ORIGIN = "https://app.example.com"
NOW = datetime(2026, 12, 17, 9, 0, tzinfo=timezone.utc)
# Built rather than written out: a literal 36-character token reads to a secret
# scanner like a real one, and this one is invented.
TOKEN = str(uuid.UUID(int=0xA11CEB0B))


def row(**changes):
    base = {
        "status": "trialing", "trial_ends_at": NOW + timedelta(days=10), "lapsed_at": None,
        "calendar_added_at": None, "activated_at": None, "timezone": "Europe/London",
        "screen_seen_at": None, "now": NOW, "mail_token": TOKEN, "opted_out_at": None,
    }
    base.update(changes)
    return base


def every_message():
    lapsed = NOW - timedelta(days=1)
    return [
        trial_mail.message("trial_setup", row(), ORIGIN),
        trial_mail.message("trial_check_in", row(activated_at=NOW - timedelta(days=4)), ORIGIN),
        trial_mail.message("trial_ending", row(trial_ends_at=NOW + timedelta(days=3)), ORIGIN),
        trial_mail.message("trial_ended", row(status="lapsed", lapsed_at=lapsed), ORIGIN),
        trial_mail.message("trial_ended", row(status="lapsed", lapsed_at=lapsed,
                                              screen_seen_at=NOW), ORIGIN),
    ]


class TestTheWords:
    def test_every_email_says_who_wrote_it_and_that_replies_are_answered(self):
        for subject, body in every_message():
            assert "made DinkyDash" in body and "Caspar" in body, subject
            assert "quickly" in body, subject
            assert f"\n\nCaspar\n\n--\n" in body, subject
            assert body.endswith(f"{ORIGIN}/mail/stop?t={TOKEN}"), subject

    def test_nothing_is_sent_to_somebody_who_stopped_them(self):
        assert trial_mail.message("trial_setup", row(opted_out_at=NOW), ORIGIN) is None
        assert trial_mail.message(
            "trial_ending", row(trial_ends_at=NOW + timedelta(days=3), opted_out_at=NOW),
            ORIGIN) is None

    def test_nothing_is_sent_without_a_link_to_stop_it(self):
        assert trial_mail.message("trial_setup", row(mail_token=None), ORIGIN) is None

    @pytest.mark.parametrize("value, ok", [
        (TOKEN, True), (TOKEN.upper(), False), (TOKEN.replace("-", ""), False),
        ("", False), (None, False), ("not-a-token", False), (TOKEN + "x", False),
    ])
    def test_only_a_uuid_is_worth_a_query(self, value, ok):
        assert trial_mail.looks_like_a_mail_token(value) is ok

    def test_setup_without_a_calendar_starts_with_the_calendar(self):
        _, body = trial_mail.message("trial_setup", row(), ORIGIN)
        assert f"{ORIGIN}/settings/calendars/new" in body
        assert f"{ORIGIN}/settings/screen" in body

    def test_setup_with_a_calendar_skips_to_the_screen(self):
        _, body = trial_mail.message("trial_setup", row(calendar_added_at=NOW), ORIGIN)
        assert "one step away" in body
        assert "/settings/calendars" not in body
        assert f"{ORIGIN}/settings/screen" in body

    def test_setup_is_not_sent_once_a_screen_has_the_dashboard(self):
        assert trial_mail.message("trial_setup", row(activated_at=NOW), ORIGIN) is None

    def test_the_ending_date_is_on_the_family_s_calendar(self):
        """Late on the 20th in London is already the 21st in Auckland."""
        ends = datetime(2026, 12, 20, 23, 30, tzinfo=timezone.utc)
        subject, body = trial_mail.message(
            "trial_ending", row(trial_ends_at=ends, timezone="Pacific/Auckland"), ORIGIN)
        assert subject == "Your trial ends on 21 December"
        assert "$39 a year or $6 a month" in body
        assert f"{ORIGIN}/settings/billing" in body
        assert "nothing is charged" in body

    def test_an_unknown_time_zone_falls_back_to_utc(self):
        ends = datetime(2026, 12, 20, 23, 30, tzinfo=timezone.utc)
        subject, _ = trial_mail.message(
            "trial_ending", row(trial_ends_at=ends, timezone="Not/AZone"), ORIGIN)
        assert subject == "Your trial ends on 20 December"

    def test_ending_is_not_sent_after_subscribing_or_after_the_end(self):
        assert trial_mail.message("trial_ending", row(status="active"), ORIGIN) is None
        assert trial_mail.message(
            "trial_ending", row(trial_ends_at=NOW - timedelta(minutes=1)), ORIGIN) is None

    def test_ended_with_the_dashboard_still_up_offers_a_restart(self):
        lapsed = NOW - timedelta(days=1)
        _, body = trial_mail.message(
            "trial_ended", row(status="lapsed", lapsed_at=lapsed, screen_seen_at=NOW), ORIGIN)
        assert "still on your screen" in body
        assert f"{ORIGIN}/settings/billing" in body

    def test_ended_with_no_screen_since_only_asks(self):
        lapsed = NOW - timedelta(days=1)
        _, body = trial_mail.message(
            "trial_ended", row(status="lapsed", lapsed_at=lapsed,
                               screen_seen_at=lapsed - timedelta(days=2)), ORIGIN)
        assert "still on your screen" not in body
        assert "/settings/billing" not in body
        assert "what didn't work" in body

    def test_ended_is_not_sent_once_they_have_come_back(self):
        assert trial_mail.message(
            "trial_ended", row(status="active", lapsed_at=NOW), ORIGIN) is None

    def test_a_family_that_no_longer_exists_gets_nothing(self):
        assert trial_mail.message("trial_setup", None, ORIGIN) is None


# --- Against the database -------------------------------------------------

def sql(pool, statement, args=()):
    with pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
        cur.execute(statement, args)
        return cur.fetchall() if cur.description else None


def queued(pool, family_id):
    return {r[0] for r in sql(pool, "SELECT kind FROM billing_notifications WHERE family_id = %s",
                              (family_id,))}


def enqueue(pool):
    with pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
        trial_mail.enqueue(cur)


@pytest.fixture
def parent(pg_pool, pg_family):
    sql(pg_pool, "INSERT INTO users (family_id, email) VALUES (%s, 'trial-parent@example.com')",
        (pg_family,))
    sql(pg_pool, """UPDATE families SET config = '{"timezone": "Europe/London",
                       "people": [{"name": "Wilhelmina"}]}'::jsonb WHERE id = %s""", (pg_family,))
    return pg_family


def started(pool, family_id, days_ago):
    sql(pool, """UPDATE families SET created_at = now() - %s,
                     trial_ends_at = now() - %s + interval '14 days' WHERE id = %s""",
        (timedelta(days=days_ago), timedelta(days=days_ago), family_id))


def on_a_screen(pool, family_id, days_ago, width=1024, height=768):
    seen = datetime.now(timezone.utc) - timedelta(days=days_ago)
    sql(pool, """INSERT INTO screen_sizes (family_id, width, height, pixel_ratio, user_agent,
                                             first_seen_at, last_seen_at)
                 VALUES (%s, %s, %s, 1, 'test', %s, %s)""",
        (family_id, width, height, seen, seen))


def lapse(pool, family_id, days_ago, subscription_status=None):
    sql(pool, """UPDATE families SET status = 'lapsed', trial_ends_at = now() - %s,
                     lapsed_at = now() - %s, subscription_status = %s WHERE id = %s""",
        (timedelta(days=days_ago), timedelta(days=days_ago), subscription_status, family_id))


class TestTheWindows:
    @pytest.mark.parametrize("days, owed", [(1, False), (3, True), (5, False)])
    def test_setup_is_owed_two_to_four_days_in(self, pg_pool, parent, days, owed):
        started(pg_pool, parent, days)
        enqueue(pg_pool)
        assert ("trial_setup" in queued(pg_pool, parent)) is owed

    def test_a_phone_is_not_a_screen(self, pg_pool, parent):
        started(pg_pool, parent, 3)
        on_a_screen(pg_pool, parent, 1, width=390, height=844)
        enqueue(pg_pool)
        assert "trial_setup" in queued(pg_pool, parent)

    def test_setup_is_not_owed_once_a_screen_has_it(self, pg_pool, parent):
        started(pg_pool, parent, 3)
        on_a_screen(pg_pool, parent, 1)
        enqueue(pg_pool)
        assert "trial_setup" not in queued(pg_pool, parent)

    @pytest.mark.parametrize("days, owed", [(3, False), (5, True), (7, False)])
    def test_check_in_is_owed_four_to_six_days_after_the_screen(self, pg_pool, parent, days, owed):
        started(pg_pool, parent, days + 1)
        on_a_screen(pg_pool, parent, days)
        enqueue(pg_pool)
        assert ("trial_check_in" in queued(pg_pool, parent)) is owed

    def test_check_in_gives_way_to_the_ending_email(self, pg_pool, parent):
        started(pg_pool, parent, 12)
        on_a_screen(pg_pool, parent, 5)
        enqueue(pg_pool)
        assert queued(pg_pool, parent) == {"trial_ending"}

    @pytest.mark.parametrize("days, owed", [(0.5, False), (2, True), (10, False)])
    def test_ended_is_owed_one_to_three_days_after(self, pg_pool, parent, days, owed):
        lapse(pg_pool, parent, days)
        enqueue(pg_pool)
        assert ("trial_ended" in queued(pg_pool, parent)) is owed

    def test_an_ended_subscription_is_not_a_trial_that_ended(self, pg_pool, parent):
        lapse(pg_pool, parent, 2, subscription_status="canceled")
        enqueue(pg_pool)
        assert "trial_ended" not in queued(pg_pool, parent)


class TestDelivery:
    def test_each_email_goes_once_and_carries_nothing_from_the_config(
            self, pg_pool, parent, monkeypatch):
        sender = Mock()
        monkeypatch.setattr(mail, "send", sender)
        started(pg_pool, parent, 3)
        for _ in range(2):
            enqueue(pg_pool)
            billing.deliver_notifications(pg_pool, ORIGIN)
        assert sender.call_count == 1
        to, subject, body = sender.call_args.args
        assert to == "trial-parent@example.com"
        assert subject == "Getting your dashboard onto a screen"
        assert "Wilhelmina" not in body

    def test_ended_reads_the_screen_at_send_time(self, pg_pool, parent, monkeypatch):
        sender = Mock()
        monkeypatch.setattr(mail, "send", sender)
        lapse(pg_pool, parent, 2)
        on_a_screen(pg_pool, parent, 0)
        enqueue(pg_pool)
        billing.deliver_notifications(pg_pool, ORIGIN)
        assert "still on your screen" in sender.call_args.args[2]

    def test_a_stale_email_is_dropped_not_sent(self, pg_pool, parent, monkeypatch):
        """Queued while not on a screen; on one by the time it would go."""
        sender = Mock()
        monkeypatch.setattr(mail, "send", sender)
        started(pg_pool, parent, 3)
        enqueue(pg_pool)
        on_a_screen(pg_pool, parent, 0)
        billing.deliver_notifications(pg_pool, ORIGIN)
        sender.assert_not_called()


def mail_token(pool, family_id):
    return str(sql(pool, "SELECT mail_token FROM users WHERE family_id = %s", (family_id,))[0][0])


def stopped_at(pool, family_id):
    return sql(pool, "SELECT trial_mail_opt_out_at FROM users WHERE family_id = %s",
               (family_id,))[0][0]


class TestStopping:
    def test_every_person_gets_their_own_token(self, pg_pool, parent):
        sql(pg_pool, "INSERT INTO users (family_id, email) VALUES (%s, 'second@example.com')",
            (parent,))
        tokens = sql(pg_pool, "SELECT mail_token FROM users WHERE family_id = %s", (parent,))
        assert len({t[0] for t in tokens}) == 2

    def test_the_email_links_to_the_person_it_is_sent_to(self, pg_pool, parent, monkeypatch):
        sender = Mock()
        monkeypatch.setattr(mail, "send", sender)
        started(pg_pool, parent, 3)
        enqueue(pg_pool)
        billing.deliver_notifications(pg_pool, ORIGIN)
        assert sender.call_args.args[2].endswith(
            f"{ORIGIN}/mail/stop?t={mail_token(pg_pool, parent)}")

    def test_stop_is_kept_and_a_second_press_keeps_the_first_time(self, pg_pool, parent):
        token = mail_token(pg_pool, parent)
        assert trial_mail.stop(pg_pool, token)
        first = stopped_at(pg_pool, parent)
        assert first is not None
        assert trial_mail.stop(pg_pool, token)
        assert stopped_at(pg_pool, parent) == first

    def test_a_token_nobody_has_stops_nothing(self, pg_pool, parent):
        assert not trial_mail.stop(pg_pool, TOKEN)
        assert not trial_mail.stop(pg_pool, "nonsense")
        assert stopped_at(pg_pool, parent) is None

    def test_a_queued_email_is_not_sent_after_stopping(self, pg_pool, parent, monkeypatch):
        sender = Mock()
        monkeypatch.setattr(mail, "send", sender)
        started(pg_pool, parent, 3)
        enqueue(pg_pool)
        trial_mail.stop(pg_pool, mail_token(pg_pool, parent))
        billing.deliver_notifications(pg_pool, ORIGIN)
        sender.assert_not_called()

    def test_stopping_leaves_subscription_notices_alone(self, pg_pool, parent, monkeypatch):
        sender = Mock()
        monkeypatch.setattr(mail, "send", sender)
        trial_mail.stop(pg_pool, mail_token(pg_pool, parent))
        sql(pg_pool, """UPDATE families SET subscription_status = 'past_due', status = 'past_due'
                        WHERE id = %s""", (parent,))
        with pg_pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
            billing.notice(cur, parent, "failed:test", "payment_failed")
        billing.deliver_notifications(pg_pool, ORIGIN)
        assert sender.call_count == 1


@pytest.fixture
def client(pg_pool, monkeypatch):
    monkeypatch.setenv("DINKYDASH_MODE", "cloud")
    monkeypatch.setenv("DINKYDASH_SECRET_KEY", "a-real-one")
    return client_for(create_app(pool=pg_pool))


class TestTheStopPage:
    def test_opening_the_link_only_shows_a_button(self, client, pg_pool, parent):
        token = mail_token(pg_pool, parent)
        page = client.get(f"/mail/stop?t={token}")
        assert page.status_code == 200
        assert b"Stop these emails" in page.data
        assert "no-store" in page.headers["Cache-Control"]
        assert "noindex" in page.headers["X-Robots-Tag"]
        assert b"<script" not in page.data
        assert stopped_at(pg_pool, parent) is None

    def test_pressing_the_button_stops_them(self, client, pg_pool, parent):
        token = mail_token(pg_pool, parent)
        client.get(f"/mail/stop?t={token}")
        done = client.post("/mail/stop", data={"t": token})
        assert done.status_code == 200
        assert b"You won't get any more emails about your trial" in done.data
        assert token.encode() not in done.data
        assert stopped_at(pg_pool, parent) is not None

    @pytest.mark.parametrize("token", [TOKEN, "nonsense", ""])
    def test_a_wrong_token_is_a_404_either_way(self, client, pg_pool, parent, token):
        assert client.get(f"/mail/stop?t={token}").status_code == 404
        assert client.post("/mail/stop", data={"t": token}).status_code == 404
        assert stopped_at(pg_pool, parent) is None
