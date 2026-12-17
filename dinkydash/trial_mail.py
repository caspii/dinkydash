"""The four emails a hosted trial sends, and when each is owed. Cloud only.

    enqueue(cur)                      -> queue whichever of the four are now owed
    details(cur, family_id)           -> what the words depend on, read at send time
    message(kind, row, origin)        -> (subject, body), or None if no longer true (pure)
    looks_like_a_mail_token(value)    -> is this worth a query at all (pure)
    is_a_mail_token(pool, token)      -> does it name somebody
    stop(pool, token)                 -> stop their trial emails; False if it names nobody

Each one is written to where the family stopped:

    trial_setup     two days in, and no dashboard on a screen yet
    trial_check_in  four days after the dashboard reached a screen
    trial_ending    three days before the trial ends
    trial_ended     the day after it ended, never having subscribed

They ride the `billing_notifications` queue, so each is sent at most once per
family (its `notice_key` is the primary key with the family id), delivery is
retried after a failure, and `billing.deliver_notifications` is what sends
them. **Every window has a far edge as well as a near one**, so a family
whose moment passed before this existed, or while the worker was down, is
skipped rather than mailed late with words that are no longer true. And the
words are re-checked at send time: a family who put the dashboard on a screen
after the setup email was queued is not told that they have not.

A "screen" is the same thing an activation is: one at least 480 CSS pixels on
its short side (`is_a_screen_size`, migration 011), so a parent's phone does
not count as a dashboard on the wall.

**Every one ends with a link that stops the rest** (`/mail/stop?t=`, in
`web/routes/stop.py`). The link names `users.mail_token`, a random UUID that
does nothing but this, so it needs no sign-in, and a leaked one can only stop
somebody's trial emails. It rides in `?t=` because the request logs already
redact that (`auth.NoTokens`) and gunicorn's access format drops the query
string. Looking a token up is the fifth deliberately unscoped read, for the
reason `screens.py` is the third: whoever presses the link has no session.
Stopping covers these four emails and nothing else — a sign-in link is
something they asked for, and a failed payment is something they need to know.

No email carries anything from the family's config. The family's time zone is
read only to put the trial's dates on their calendar rather than ours.
"""

import uuid
from zoneinfo import ZoneInfo

KINDS = ("trial_setup", "trial_check_in", "trial_ending", "trial_ended")

SIGN_OFF = "Caspar"

# Each statement queues one kind, keyed once per family. `ON CONFLICT DO
# NOTHING` is the dedupe; the windows are what keep a late worker honest.
_ENQUEUE = (
    # Two to four days in, nothing on a screen.
    """INSERT INTO billing_notifications (family_id, notice_key, kind)
       SELECT id, 'trial-setup', 'trial_setup' FROM families
       WHERE status = 'trialing' AND activated_at IS NULL
         AND created_at <= now() - interval '2 days'
         AND created_at > now() - interval '4 days'
       ON CONFLICT DO NOTHING""",
    # Four to six days after the first screen, unless the trial-ending email
    # is about to go: two emails in one week from a stranger is one too many.
    """INSERT INTO billing_notifications (family_id, notice_key, kind)
       SELECT id, 'trial-check-in', 'trial_check_in' FROM families
       WHERE status = 'trialing'
         AND activated_at <= now() - interval '4 days'
         AND activated_at > now() - interval '6 days'
         AND trial_ends_at > now() + interval '3 days'
       ON CONFLICT DO NOTHING""",
    """INSERT INTO billing_notifications (family_id, notice_key, kind)
       SELECT id, 'trial-ending', 'trial_ending' FROM families
       WHERE status = 'trialing' AND trial_ends_at > now()
         AND trial_ends_at <= now() + interval '3 days'
       ON CONFLICT DO NOTHING""",
    # One to three days after a trial ran out. A family whose paid
    # subscription ended gets `subscription_ended` instead, so only a family
    # that never completed a subscription is in here.
    """INSERT INTO billing_notifications (family_id, notice_key, kind)
       SELECT id, 'trial-ended', 'trial_ended' FROM families
       WHERE status = 'lapsed'
         AND lapsed_at <= now() - interval '1 day'
         AND lapsed_at > now() - interval '3 days'
         AND (subscription_status IS NULL
              OR subscription_status IN ('incomplete', 'incomplete_expired'))
       ON CONFLICT DO NOTHING""",
)


def enqueue(cur):
    """Queue whichever trial emails are owed now. Safe to run on every pass."""
    for statement in _ENQUEUE:
        cur.execute(statement)


def details(cur, family_id):
    """What the four emails depend on, for one family, as of now.

    `screen_seen_at` is the last time a screen-sized display refreshed this
    family's dashboard. The time zone is the only thing read from the config.
    The person is the family's first account, the one
    `billing.deliver_notifications` sends to.
    """
    cur.execute(
        """SELECT status, trial_ends_at, lapsed_at, calendar_added_at, activated_at,
                  config->>'timezone' AS timezone,
                  u.mail_token, u.trial_mail_opt_out_at AS opted_out_at,
                  (SELECT max(s.last_seen_at) FROM screen_sizes s
                   WHERE s.family_id = f.id AND is_a_screen_size(s.width, s.height))
                      AS screen_seen_at,
                  now() AS now
           FROM families f
           LEFT JOIN LATERAL (SELECT mail_token, trial_mail_opt_out_at FROM users
                              WHERE family_id = f.id ORDER BY id LIMIT 1) u ON true
           WHERE f.id = %s""",
        (family_id,),
    )
    row = cur.fetchone()
    if row is None:
        return None
    return dict(zip((column.name for column in cur.description), row))


def _day(moment, timezone):
    try:
        zone = ZoneInfo(timezone or "UTC")
    except (ValueError, KeyError, OSError):
        zone = ZoneInfo("UTC")
    return moment.astimezone(zone).strftime("%-d %B")


def message(kind, row, origin):
    """The subject and body for `kind`, or None when it is no longer true.

    `origin` is the app's own, like `https://app.dinkydash.co`.
    """
    if row is None or row.get("opted_out_at") or not row.get("mail_token"):
        return None
    status = row["status"]
    found = None
    if kind == "trial_setup" and status == "trialing" and row["activated_at"] is None:
        found = _setup(row, origin)
    elif kind == "trial_check_in" and status in {"trialing", "active"}:
        found = _check_in()
    elif (kind == "trial_ending" and status == "trialing" and row["trial_ends_at"]
            and row["trial_ends_at"] > row["now"]):
        found = _ending(row, origin)
    elif kind == "trial_ended" and status == "lapsed" and row["lapsed_at"]:
        found = _ended(row, origin)
    if found is None:
        return None
    subject, body = found
    return subject, body + "\n\n--\n" + (
        "Don't want these emails? Stop them here:\n"
        f"{origin}/mail/stop?t={row['mail_token']}")


def looks_like_a_mail_token(value):
    """A UUID in its usual spelling, before anything asks the database."""
    if not isinstance(value, str) or len(value) != 36:
        return False
    try:
        return str(uuid.UUID(value)) == value
    except ValueError:
        return False


def is_a_mail_token(pool, token):
    """Whether `token` names somebody. Reads nothing else about them."""
    if not looks_like_a_mail_token(token):
        return False
    with pool.connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT 1 FROM users WHERE mail_token = %s", (token,))
        return cur.fetchone() is not None


def stop(pool, token):
    """Stop the trial emails for whoever `token` names.

    True if it names somebody, whether or not they had already stopped them,
    so pressing the button twice says the same thing twice. The first press's
    time is the one kept.
    """
    if not looks_like_a_mail_token(token):
        return False
    with pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
        cur.execute(
            """UPDATE users SET trial_mail_opt_out_at = coalesce(trial_mail_opt_out_at, now())
               WHERE mail_token = %s RETURNING id""",
            (token,),
        )
        return cur.fetchone() is not None


def _setup(row, origin):
    if row["calendar_added_at"] is None:
        calendar = (
            "First, add your calendar. You copy a private link from Google, iCloud "
            "or Outlook and paste it into Settings, and the page shows you where to "
            f"find it:\n{origin}/settings/calendars/new"
        )
    else:
        calendar = "Your calendar's in, so you're one step away."
    body = "\n\n".join([
        "Hi,",
        "I'm Caspar, and I made DinkyDash. I noticed your dashboard isn't on a "
        "screen yet, so here's the short version.",
        calendar,
        "On your phone, open Screen link & QR code in Settings:\n"
        f"{origin}/settings/screen\n"
        "Open that link in the browser on an old tablet, a TV or a spare laptop, or "
        "scan the QR code with the tablet's camera. It keeps itself up to date from "
        "then on.",
        "If anything gets in the way, just reply. I answer quickly, and I'd like to "
        "hear what tripped you up.",
        SIGN_OFF,
    ])
    return "Getting your dashboard onto a screen", body


def _check_in():
    body = "\n\n".join([
        "Hi,",
        "I'm Caspar, the person who made DinkyDash. Your dashboard's been on a "
        "screen for a few days now, and I'd love to know how it's going.",
        "Is something missing, or not quite right for your family? Hit reply and "
        "tell me. I read every message, I answer quickly, and I'm always glad to "
        "hear a feature idea.",
        SIGN_OFF,
    ])
    return "How's it looking?", body


def _ending(row, origin):
    day = _day(row["trial_ends_at"], row["timezone"])
    body = "\n\n".join([
        "Hi,",
        f"Your DinkyDash trial ends on {day}. To keep your dashboard updating after "
        f"that, it's $39 a year or $6 a month:\n{origin}/settings/billing",
        "If you don't choose a plan, nothing is charged. Your dashboard stays on the "
        "screen, but it stops changing: no new events, no new headline, and the "
        "chore turns stay where they are.",
        "I'm Caspar, and I made DinkyDash. If there's something that would make it "
        "worth paying for, tell me. I reply quickly, and feature ideas are very "
        "welcome.",
        SIGN_OFF,
    ])
    return f"Your trial ends on {day}", body


def _ended(row, origin):
    day = _day(row["lapsed_at"], row["timezone"])
    seen = row["screen_seen_at"]
    if seen is not None and seen > row["lapsed_at"]:
        opening = (
            f"Your trial ended on {day}. Your dashboard's still on your screen, but "
            "it's paused, so new events won't appear and the chore turns won't move "
            "on. To start it again, it's $39 a year or $6 a month, and everything "
            f"you set up is still there:\n{origin}/settings/billing"
        )
    else:
        opening = (
            f"Your trial ended on {day}. You can still sign in, and your settings "
            "are where you left them."
        )
    body = "\n\n".join([
        "Hi,",
        opening,
        "I'm Caspar, and I made DinkyDash. I'd really like to know what didn't work "
        "for you, or what was missing. Even one line in reply helps, and I answer "
        "quickly.",
        SIGN_OFF,
    ])
    return "Your trial has ended", body
