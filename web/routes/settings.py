"""The settings UI.

Every list section — people, pets, chores, dates, calendars — is the same
shape: a list, an edit form, a delete. So they share one pair of routes driven
by the SECTIONS table below rather than five near-identical copies.

Writes go straight back to config.yaml through ruamel's round-trip mode, so the
comments in the file survive being edited from a phone.
"""

import io
import json
import logging
from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

from flask import (Blueprint, abort, current_app, flash, redirect,
                   render_template, request, url_for)

from dinkydash import accounts
from dinkydash import config as config_module
from dinkydash import lifecycle, schedule, screens
from dinkydash.calendars import FeedError, addresses, describe_feed, feed_label
from dinkydash.claude_client import GenerationError
from dinkydash.clock import CLOCKS, DEFAULT_CLOCK, clock_of, format_time
from dinkydash.context import (LONGEST_INTERVAL, WEEKDAYS, chore_interval, chore_weekdays,
                               compute_birthday_info, next_turn, parse_monthday)
from dinkydash.runner import refresh_calendars
from dinkydash.runner import run as run_generation
from web import CLOUD
from web import feedback as feedback_module
from web import manifest as manifest_module
from web import ratelimit
from web import setup as setup_module
from web.emoji import one_emoji
from web.family import (current_access, current_address, current_budget,
                        current_family_id, current_store, is_admin)
from web import session as session_module
from web.session import guard
from web.urls import absolute_url, board_path

log = logging.getLogger(__name__)

bp = Blueprint("settings", __name__)

# The one `date` field is a date of birth, so the form bounds it between this
# year and today, and `validate` refuses anything outside. A browser's date
# input accepts any year from 0001 — a flick of the year wheel on a phone, or
# a dropped keystroke, saved "0017-03-04" without complaint, and the People
# page then read "2009 years old". Nobody alive was born before 1900.
EARLIEST_BIRTH_YEAR = 1900

SCREEN_REPLACEMENT = {
    "title": "Replace the screen link?",
    "message": "Every connected screen will stop until you open the new link on it.",
    "confirm": "Replace screen link", "cancel": "Keep current link",
}

# How much feedback one family may send in an hour. Somebody with something to
# say writes once, occasionally twice; past this it is a script or a stuck
# button, and either way it is our sending reputation being spent rather than
# theirs. In this process only, like the sign-in limit beside it — a bound on
# abuse, not a quota.
MOST_FEEDBACK = 5
FEEDBACK_SECONDS = 3600


# How often one family may email itself the calendar steps. One is the whole
# use; a few more covers a typo'd spam folder. Past that it is a stuck button.
MOST_STEPS_EMAILS = 3
STEPS_EMAIL_SECONDS = 3600


@bp.record_once
def _build_the_feedback_limiter(state):
    """Give each app its own feedback limiter, as `routes/auth.py` does."""
    state.app.config.setdefault(
        "FEEDBACK_LIMITER", ratelimit.Limiter(MOST_FEEDBACK, FEEDBACK_SECONDS))
    state.app.config.setdefault(
        "STEPS_LIMITER", ratelimit.Limiter(MOST_STEPS_EMAILS, STEPS_EMAIL_SECONDS))


@bp.before_request
def _needs_a_session():
    """Cloud mode: everything under /settings is behind a magic link.

    `guard()` reads the mode off `current_app` rather than being registered
    conditionally, because this blueprint object is shared by every app built
    in a process — attaching a cloud-mode hook to it would follow the next
    single-mode app that imported it.
    """
    return guard()


# Each field is (name, label, kind, required, help). `kind` decides both the
# input rendered and how the posted value is parsed back.
SECTIONS = {
    "people": {
        "key": "people",
        "title": "People",
        "singular": "person",
        "add_label": "Add a person",
        "blurb": "Birthdays here become countdowns, and names here are who chores rotate between.",
        "fields": [
            ("name", "Name", "text", True, ""),
            ("date_of_birth", "Date of birth", "date", True, "Used for ages and the birthday countdown."),
            ("avatar_emoji", "Emoji", "emoji", False, ""),
            ("avatar_color", "Colour", "color", False, ""),
            ("interests", "Interests", "textarea", False,
             "Can shape the headline — try “dinosaurs, drawing, swimming”."),
        ],
    },
    "pets": {
        "key": "pets",
        "title": "Pets",
        "singular": "pet",
        "add_label": "Add a pet",
        "blurb": "The headline can mention them.",
        "fields": [
            ("name", "Name", "text", True, ""),
            ("type", "Kind of animal", "text", False, "Dog, cat, rabbit…"),
            ("avatar_emoji", "Emoji", "emoji", False, ""),
        ],
    },
    "recurring": {
        "key": "recurring",
        "title": "Chores",
        "singular": "chore",
        "add_label": "Add a chore",
        "blurb": "A chore shows on the days it's due, with whose turn it is. The turn moves to "
                 "the next person each time, in the order you set. Nobody ticks anything off.",
        "fields": [
            ("title", "Chore", "text", True, ""),
            ("emoji", "Emoji", "emoji", False, ""),
            ("schedule", "How often", "schedule", False, ""),
            ("choices", "Whose turn, in order", "people", True,
             "Moves to the next person each time the chore is due."),
        ],
    },
    "special_dates": {
        "key": "special_dates",
        "title": "Special dates",
        "singular": "date",
        "add_label": "Add a date",
        "blurb": "These come back every year, so there is no year to fill in. Birthdays are counted down already.",
        "fields": [
            ("title", "What is it", "text", True, ""),
            ("emoji", "Emoji", "emoji", False, ""),
            ("date", "Date", "monthday", True, "Day and month — it repeats every year."),
        ],
    },
    "calendars": {
        "key": "calendars",
        "title": "Calendars",
        "singular": "calendar",
        "add_label": "Add a calendar",
        # **The disclosure where somebody is actually about to paste a calendar
        # link**, not only in a policy nobody opens. It says what leaves and
        # what does not, in the same breath as the field that causes it.
        "blurb": "Every calendar you switch on is merged into one agenda. Titles and times are "
                 "sent to Anthropic each morning so Claude can write the daily headline; an event "
                 "kept off the dashboard by a guest list is never stored and never sent.",
        "fields": [
            ("label", "Calendar name", "text", True,
             "A name to help you recognise this calendar in settings, such as “Family” or “School”. "
             "It won't appear on the dashboard."),
            ("url", "Calendar link (iCal / ICS)", "url", True,
             "Paste the calendar's sharing link here. HTTPS and webcal:// links work."),
            ("shared_with", "Only show events shared with", "emails", False,
             "Email addresses, with commas between them. Only events with one of these people "
             "on the guest list, or organised by them, go on the dashboard — the rest of this "
             "calendar stays private. Use the address on the invitation. Leave it empty to "
             "show everything."),
            ("enabled", "Show on the dashboard", "checkbox", False, ""),
            ("show_locations", "Show where each event is", "checkbox", False,
             "Turn this off if the addresses take up too much room on the dashboard."),
        ],
    },
}

EMOJI_SUGGESTIONS = {
    "people": ["🦖", "⚽", "🎨", "☕", "🚀", "🎸", "🐙", "📚"],
    "pets": ["🐕", "🐈", "🐰", "🐠", "🐹", "🐦", "🐢", "🐴"],
    "recurring": ["🍽", "🦴", "🗑", "🧺", "🛏", "🌱", "🧹", "📦"],
    "special_dates": ["🎄", "☀️", "🚂", "🎃", "✈️", "🎆", "🥚", "🍂"],
}

# What the schedule field writes into a chore. None of them is a field of its
# own: one control decides which are present, and a chore with none is due
# every day.
SCHEDULE_KEYS = ("days", "every", "starting")

DAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")

MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]

# How often the calendars are re-fetched. A short list rather than a free
# number: the useful range is bounded at both ends, and Google's own feed is
# cached, so anything under a quarter of an hour would be a promise we cannot
# keep. The engine takes any integer — these are what the page offers.
REFRESH_CHOICES = (15, 30, 60, 360, 1440)


def current_config():
    config = current_store().load_config()
    if config_module.ensure_ids(config):
        # A config written by hand, or before ids existed. Give its items ids
        # once, so the links on this page keep meaning the same thing.
        save(config)
    return config


def save(config, *, invalidate_calendars=()):
    current_store().save_config(config, invalidate_calendars=invalidate_calendars)


def section_or_404(name):
    section = SECTIONS.get(name)
    if not section:
        abort(404)
    return section


def parse_field(field, form, existing):
    """Read one posted field back into its config value."""
    name, _label, kind, required, _help = field
    if kind == "checkbox":
        return name in form
    if kind == "people":
        values = [v for v in form.getlist(name) if v]
        return values
    if kind == "emails":
        # One text box, stored as a list: what the engine compares against.
        return addresses(form.get(name, ""))
    if kind == "monthday":
        month = form.get(f"{name}_month", "").strip()
        day = form.get(f"{name}_day", "").strip()
        try:
            return f"{int(month):02d}/{int(day):02d}"
        except ValueError:
            # Keep incomplete/malformed input for validation and redisplay.
            return f"{month}/{day}"
    value = form.get(name, "").strip()
    if kind == "date" and value:
        # <input type="date"> already gives YYYY-MM-DD.
        return value
    return value


# A message is read twice: beside its field, and alone in the summary at the
# top of the form. So each one names what is missing and where to put it.
NOBODY_CHOSEN = "Nobody is ticked for this chore. Tick at least one person under “Whose turn”."
NOBODY_TO_CHOOSE = ("There's nobody to give this chore to yet. Add someone under People, "
                    "then come back and tick them.")


def schedule_mode(chore):
    """Which of the three schedules a chore, or a draft of one, is on.

    By the keys present rather than their values, so a draft with no day
    ticked yet is still redisplayed on the days panel.
    """
    if "days" in chore:
        return "days"
    if "every" in chore:
        return "every"
    return "daily"


def apply_schedule(chore, form, today):
    """Write the posted schedule into `chore`, replacing whatever it had.

    Only the chosen schedule's keys are kept, so the file never holds a
    weekday list beside an interval. What was typed is kept as typed when it
    is wrong: `validate` names the problem and the form shows it again.
    """
    for key in SCHEDULE_KEYS:
        chore.pop(key, None)
    mode = form.get("schedule_mode")
    if mode == "days":
        ticked = form.getlist("days")
        chore["days"] = [day for day in WEEKDAYS if day in ticked]
    elif mode == "every":
        every = form.get("every", "").strip()
        try:
            chore["every"] = int(every)
        except ValueError:
            chore["every"] = every
        # An empty date is today: "every 4 days" with nothing else said means
        # starting now.
        chore["starting"] = form.get("starting", "").strip() or today.isoformat()


def schedule_problem(chore):
    """What is wrong with a chore's schedule, or None."""
    mode = schedule_mode(chore)
    if mode == "days" and not chore_weekdays(chore):
        return "No days are ticked. Tick the days this chore is due, or choose “Every day”."
    if mode == "every":
        if chore_interval(chore) is None:
            return f"Enter a number of days from 2 to {LONGEST_INTERVAL}."
        try:
            datetime.strptime(str(chore.get("starting")), "%Y-%m-%d")
        except ValueError:
            return "Choose the first day it's due."
    return None


def describe_schedule(chore):
    """A chore's schedule in a few words, or "" when it is due every day."""
    weekdays = chore_weekdays(chore)
    if len(weekdays) == 1:
        return f"{DAY_NAMES[weekdays[0]]}s"
    if weekdays:
        return ", ".join(DAY_NAMES[day][:3] for day in weekdays)
    interval = chore_interval(chore)
    if not interval:
        return ""
    every = interval[0]
    if every == 2:
        return "Every other day"
    if every == 7:
        return "Every week"
    if every % 7 == 0:
        return f"Every {every // 7} weeks"
    return f"Every {every} days"


def describe_turn(chore, today):
    """Whose turn a chore is today, or who is next and when.

    Two keys and at most one of them filled: `today` is a name, for the pill
    on the row, and `next` is a sentence for the line under it. A name and a
    date together are too long for a pill on a phone.
    """
    turn = next_turn(chore, today)
    if turn is None:
        return {"today": "", "next": ""}
    ahead = (turn["date"] - today).days
    if ahead == 0:
        return {"today": turn["assigned_to"], "next": ""}
    when = turn["date"].strftime("%a" if ahead < 7 else "%-d %b")
    return {"today": "", "next": f"Next: {turn['assigned_to']} on {when}"}


def validate(section, item, today):
    """Return field names mapped to human-readable validation errors.

    `today` is the family's own date: a date of birth after it is a typo,
    and so is one before EARLIEST_BIRTH_YEAR. The message names the year the
    form received, because the input itself can show "0017" quite quietly.
    """
    problems = {}
    for name, label, kind, required, _help in section["fields"]:
        value = item.get(name)
        if required and not value:
            problems[name] = (NOBODY_CHOSEN if kind == "people" else f"{label} is needed.")
        if kind == "date" and value:
            try:
                dob = datetime.strptime(str(value), "%Y-%m-%d").date()
            except ValueError:
                problems[name] = f"{label} should look like 2017-03-15."
            else:
                if dob.year < EARLIEST_BIRTH_YEAR:
                    problems[name] = (f"{label} has the year {dob.year:04d}. "
                                      "Check the year and try again.")
                elif dob > today:
                    problems[name] = (f"{label} is in the future. "
                                      "Check the year and try again.")
        if kind == "monthday":
            try:
                parse_monthday(value)
            except ValueError:
                problems[name] = "Choose a valid day and month. February can have up to 29 days."
        if kind == "emails":
            for address in value or []:
                if "@" not in address:
                    problems[name] = (f"“{address}” is not an email address. Use the address "
                                      "on the invitation, like sam@example.com.")
                    break
        if kind == "schedule":
            problem = schedule_problem(item)
            if problem:
                problems[name] = problem
        if kind == "emoji" and value and not one_emoji(str(value)):
            problems[name] = "Choose one emoji."
    return problems


@bp.route("/")
def home():
    config = current_config()
    today = config_module.today_for(config)
    payload = current_store().load_payload(config)

    tzinfo = config_module.tzinfo_for(config)
    clock = clock_of(config)
    # The first brief is due immediately; the next tick's timing depends on the host.
    status = {"state": "waiting",
              "detail": "No dashboard has been generated yet. The next run writes it."}
    if payload:
        generated_for = payload.get("generated_for_date")
        written = _clock(payload.get("generated_at"), tzinfo, clock)
        if generated_for == today.isoformat():
            status = {"state": "ready",
                      "detail": f"Today's dashboard is up — written {written or 'earlier'}."}
        elif generated_for:
            status = {"state": "stale", "detail": f"Showing the dashboard from {generated_for}."}
        # A refresh with no brief yet leaves a payload holding only the agenda,
        # so an unwritten dashboard stays "waiting" rather than claiming a date.
        fetched = _clock(payload.get("calendars_fetched_at"), tzinfo, clock)
        if fetched:
            status["detail"] += f" Calendars refreshed {fetched}."

    access = current_access()
    lapsed = bool(access and access.ended)
    if lapsed:
        status = {"state": "lapsed", "detail": lifecycle.ENDED_MESSAGE}

    calendars = config.get("calendars") or []
    broken = [c for c in (payload or {}).get("calendar_statuses", []) if c.get("ok") is False]
    jobs = [c for c in config.get("recurring") or [] if isinstance(c, dict)]

    counts = {
        "people": len(config.get("people") or []),
        "pets": len(config.get("pets") or []),
        "recurring": len(jobs),
        "special_dates": len(config.get("special_dates") or []),
        "calendars": len(calendars),
        # A job with nobody in its rotation is skipped on the dashboard. Say so on
        # the row rather than counting it as rotating.
        "jobs_unassigned": sum(1 for c in jobs if not c.get("choices")),
    }

    # **Two personalities.** Until the family is set up and its first dashboard
    # written, the top of the page is the checklist in `web/setup.py` and the
    # daily controls are not offered at all: "Refresh calendars" with no
    # calendar and "View dashboard" on somebody else's household are the two
    # buttons a new parent was met with. A lapsed family gets the status card
    # whatever state its config is in — the one thing it needs is the "has
    # ended" line, and the buttons that line disables.
    setup = setup_module.status(config, payload)
    setting_up = setup["in_progress"] and not lapsed
    screen = screen_for_setup() if setting_up and setup["ready"] else None

    return render_template(
        "settings/home.html", config=config, status=status, counts=counts,
        broken=broken, sections=SECTIONS, cadence=cadence_summary(config),
        setup=setup, setting_up=setting_up, screen=screen,
        calendars_on=any(c.get("enabled") for c in calendars if isinstance(c, dict)),
        board_link=board_path(),
        family_name_is_default=config_module.family_name_is_default(config),
        # Who is signed in, for the app bar. None self-hosted, where nobody is;
        # `admin` is the one place the operator's page is linked from.
        address=current_address(), admin=is_admin(),
    )


def screen_for_setup():
    """The dashboard's address, for the last step of the checklist.

    Hosted, it is the same credential the screen page shows, drawn as a QR
    code the same way; self-hosted, the local URL and no code — a Pi's kiosk
    browser has the address typed into it once.
    """
    if current_app.config["MODE"] != CLOUD:
        return {"link": url_for("board.index", _external=True), "qr": None}
    link = absolute_url(board_path())
    return {"link": link, "qr": qr_svg(link)}


@bp.route("/timezone", methods=["POST"])
def set_timezone():
    """One tap on the checklist: the zone the phone itself is set to.

    Guessing a timezone from an IP address is wrong often enough to be worse
    than asking (`config.starter_config`). The phone's own clock setting is a
    different thing, and offering it back is still asking: the page reads it
    with `Intl.DateTimeFormat` and puts it on a button, and nothing is written
    until the button is pressed. Anything that is not a zone this Python
    knows is refused, so the form cannot write nonsense into the config.
    """
    name = request.form.get("timezone", "").strip()
    known = False
    if name and len(name) <= 64:
        try:
            ZoneInfo(name)
            known = True
        except Exception:  # ZoneInfoNotFoundError, or a key that is not a key
            known = False
    if not known:
        flash("That is not a time zone this dashboard knows. Pick one under Family & system.",
              "error")
        return redirect(url_for("settings.home"))
    config = current_config()
    config["timezone"] = name
    save(config)
    flash(f"Time zone set to {name}.", "ok")
    return redirect(url_for("settings.home"))


def _clock(stamp, tzinfo, clock=None):
    """An ISO timestamp as the time on the family's own clock, or None.

    Stamps are written in UTC. The server is often not in the family's timezone
    — a Pi is frequently left on UTC, and hosted the server is nowhere near
    them — so reading the characters out of the string showed the wrong time.
    Written in whichever clock they read, so this page does not contradict the
    dashboard it is describing.
    """
    if not stamp:
        return None
    try:
        moment = datetime.fromisoformat(str(stamp))
    except (TypeError, ValueError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return format_time(moment.astimezone(tzinfo), clock or DEFAULT_CLOCK)


@bp.route("/manifest.webmanifest")
def manifest():
    """The name and icon a phone gives this page on its home screen.

    Read straight from the store rather than through `current_config`: fetching
    a manifest must not be able to write config.yaml.
    """
    config = current_store().load_config()
    family = config.get("family_name")
    return manifest_module.response(
        id=url_for("settings.home"),
        name="DinkyDash settings",
        # What fits under the icon. Not "Settings" — that is already an app.
        short_name="DinkyDash",
        description=f"Change what {family} sees on the dashboard." if family
                    else "Change what the dashboard shows.",
        start_url=url_for("settings.home"),
        background_color="#fffaf5",
        theme_color="#fffaf5",
    )


@bp.route("/generate", methods=["POST"])
def generate_now():
    """"Rewrite daily headline" — a person asking for a dashboard, and paying for it.

    **Charged against the same budget as the worker**, because it is the same
    money out of the same account (DIN-43). Without that, a signed-in parent
    holding this button down is an unbounded bill from one browser, and it was
    the one path to Anthropic with no limit on it at all.

    A refusal is an `OverBudget`, which is a `GenerationError`, so it arrives in
    the branch below that already existed and the person is told plainly.
    """
    config = current_config()
    first = not (current_store().load_payload(config) or {}).get("generated_for_date")
    try:
        payload = run_generation(config, current_store(), budget=current_budget())
    except GenerationError as exc:
        flash(str(exc), "error")
    except Exception as exc:  # a broken feed or an unreadable file shouldn't 500 the UI
        log.exception("Generation failed")
        flash(f"Generation failed: {exc}", "error")
    else:
        what = "Your first daily headline is written" if first else "Daily headline rewritten"
        flash(f"{what} — “{payload['headline']}”", "ok")
    return redirect(url_for("settings.home"))


def steps_by_email():
    """Can this parent email themselves the calendar steps?

    Hosted, with a mail key: there has to be an account address to send to and
    a way to send. A Pi has neither, and is offered nothing.
    """
    return feedback_module.enabled() and current_address() is not None


CALENDAR_STEPS_SUBJECT = "Add your calendar to DinkyDash on a computer"


def calendar_steps_text(sign_in):
    """The email: where to go on the computer, and what to copy there.

    Google shows the calendar's secret address only on its website, never in
    the app, so the parent who started on a phone needs the steps somewhere
    they will see them at a desk. Nothing of the family goes in it.
    """
    return f"""\
Here's how to add your calendar to DinkyDash from a computer.

1. Open {sign_in} and sign in with this address.
2. Choose A calendar, or Add a calendar.
3. Press Google Calendar. In its settings, pick your calendar, open
   Integrate calendar and copy the "Secret address in iCal format".
4. Paste it into DinkyDash and press Save calendar.

- DinkyDash
"""


@bp.route("/calendar-steps", methods=["POST"])
def email_calendar_steps():
    """Email the signed-in parent the calendar steps, for a computer. Hosted only.

    A 404 where `steps_by_email` says no, like the feedback form, so a route
    that cannot work is never one somebody is offered. It goes to the
    account's own address and to nobody else, so it cannot be pointed at a
    stranger; the limiter is for a stuck button.
    """
    if not steps_by_email():
        abort(404)
    back = redirect(url_for("settings.section_edit", section_name="calendars", item_id="new"))
    if not current_app.config["STEPS_LIMITER"].allow(current_family_id()):
        flash("We've already sent those. Look in your inbox, or the spam folder.", "error")
        return back

    from dinkydash import mail

    address = current_address()
    try:
        mail.send(address, CALENDAR_STEPS_SUBJECT,
                  calendar_steps_text(absolute_url(url_for("auth.login"))))
    except mail.MailError as exc:
        log.warning("The calendar steps did not go out: %s", exc)
        flash("That didn't send. Try again in a minute.", "error")
        return back
    log.info("Sent the calendar steps.")
    flash(f"Sent to {address}. Open it on your computer.", "ok")
    return back


@bp.route("/<section_name>")
def section_list(section_name):
    section = section_or_404(section_name)
    config = current_config()
    items = config.get(section["key"]) or []
    today = config_module.today_for(config)

    extras = {}
    if section_name == "people":
        extras["birthdays"] = [compute_birthday_info(p, today) for p in items]
    if section_name == "recurring":
        extras["turns"] = [describe_turn(c, today) for c in items]
        extras["schedules"] = [describe_schedule(c) for c in items]
    if section_name == "special_dates":
        extras["dates"] = []
        for item in items:
            try:
                display = parse_monthday(item.get("date")).strftime("%-d %B")
            except ValueError:
                display = "Check this date — it is not shown on the dashboard"
            extras["dates"].append(display)

    return render_template(
        "settings/list.html", section=section, section_name=section_name,
        items=items, extras=extras, config=config,
    )


@bp.route("/<section_name>/<item_id>", methods=["GET", "POST"])
def section_edit(section_name, item_id):
    section = section_or_404(section_name)
    config = current_config()
    items = config.setdefault(section["key"], [])
    today = config_module.today_for(config)

    is_new = item_id == "new"
    if is_new:
        item = {}
        if section_name == "calendars":
            item = {"enabled": True, "show_locations": True,
                    "label": suggested_calendar_label(config)}
        index = None
    else:
        index, item = config_module.find_item(items, item_id)
        if item is None:
            abort(404)
        if section_name == "calendars" and "show_locations" not in item:
            # Absent means shown, so the box starts ticked and the copy keeps
            # the file as it was until somebody saves.
            item = {**item, "show_locations": True}

    saved_item = dict(item)
    problems, checked = {}, None

    if request.method == "POST":
        submitted = dict(item)
        for field in section["fields"]:
            if field[2] == "schedule":
                apply_schedule(submitted, request.form, today)
            else:
                submitted[field[0]] = parse_field(field, request.form, item)

        if section_name == "recurring" and (request.form.get("move_choice")
                                            or request.form.get("action") == "update_choices"):
            # No-JavaScript ordering edits the submitted draft, never storage.
            direction, _, person = request.form.get("move_choice", "").partition(":")
            choices = submitted["choices"]
            if person in choices and direction in ("up", "down"):
                position = choices.index(person)
                target = position + (-1 if direction == "up" else 1)
                if 0 <= target < len(choices):
                    choices[position], choices[target] = choices[target], choices[position]
            item = submitted
        elif request.form.get("action") == "check":
            checked = check_feed(submitted, config)
            item = submitted
        else:
            problems = validate(section, submitted, today)
            if problems.get("choices") == NOBODY_CHOSEN and not config_module.people_names(config):
                problems["choices"] = NOBODY_TO_CHOOSE
            if not problems:
                # The mark `starter_config` puts on an invented person or pet.
                # Saving the form is the touch that makes the item theirs,
                # whatever they left in the boxes.
                submitted.pop(config_module.INVENTED, None)
                if is_new:
                    submitted["id"] = config_module.new_id(
                        i.get("id") for i in items if isinstance(i, dict)
                    )
                    items.append(submitted)
                else:
                    submitted["id"] = item_id
                    items[index] = submitted
                    if section_name == "people":
                        follow_a_rename(config, item.get("name"), submitted.get("name"))
                # Pressing Save explicitly refreshes this calendar even when
                # the values are unchanged. The store also detects changed or
                # removed sources and clears them in the same operation.
                save(config, invalidate_calendars=(feed_label(submitted),)
                     if section_name == "calendars" else ())
                if section_name == "calendars" and setup_module.status(
                        config, current_store().load_payload(config))["in_progress"]:
                    # Setting up there is no Refresh button to point at, and the
                    # next step is on the checklist, not on this list.
                    flash(f"Saved {feed_label(submitted)}. Its events reach the dashboard "
                          f"within a few minutes.", "ok")
                    return redirect(url_for("settings.home"))
                if section_name == "calendars":
                    flash(f"Saved {feed_label(submitted)}. The dashboard picks up the change at "
                          f"the next refresh — press Refresh calendars if you don't want to wait.",
                          "ok")
                else:
                    flash(f"Saved {submitted.get('name') or submitted.get('title') or 'it'}.", "ok")
                return redirect(url_for("settings.section_list", section_name=section_name))
            item = submitted

    selected = item.get("choices") or []
    participants = list(dict.fromkeys([*selected, *config_module.people_names(config)]))
    return render_template(
        "settings/edit.html", section=section, section_name=section_name,
        item=item, item_id=item_id, is_new=is_new, problems=problems,
        checked=checked, config=config, months=MONTHS,
        email_steps=section_name == "calendars" and steps_by_email(),
        date_min=f"{EARLIEST_BIRTH_YEAR}-01-01", date_max=today.isoformat(),
        emoji=EMOJI_SUGGESTIONS.get(section_name, []),
        # The picker's dialog is drawn once, after the form, and only where there is an
        # emoji to choose. Each section has at most one.
        emoji_field=next((f[0] for f in section["fields"] if f[2] == "emoji"), None),
        colors=config_module.AVATAR_COLORS, people=participants,
        draft_changed=any((item.get(name) or None) != (saved_item.get(name) or None)
                          for name in (*(f[0] for f in section["fields"]), *SCHEDULE_KEYS)),
        schedule_mode=schedule_mode(item), weekdays=list(zip(WEEKDAYS, DAY_NAMES)),
        chosen_days=[WEEKDAYS[day] for day in chore_weekdays(item)],
        longest_interval=LONGEST_INTERVAL, today=today.isoformat(),
        removal=removal_prompt(config, section, saved_item) if not is_new else None,
        # Where to find a link is for somebody who has not pasted one yet, or
        # whose link has just failed. A working calendar does not need it.
        link_help=section_name == "calendars" and (
            is_new or not saved_item.get("url") or "url" in problems
            or bool(checked and checked.get("link_help"))),
    )


def suggested_calendar_label(config):
    """A name for a new calendar, filled in so it need not be typed.

    The name never reaches the dashboard — it is how the settings list and the
    feed status refer to the calendar — so making somebody invent one before
    they can paste the link they came with is friction for nothing. "Family"
    for the first; after that a numbered one, because two feeds with one name
    are filed together (`calendars.feed_label`) and the second would silently
    inherit the first's events when it failed. Whatever is filled in can be
    typed over.
    """
    taken = {feed_label(c).strip().lower() for c in config.get("calendars") or []
             if isinstance(c, dict)}
    if "family" not in taken:
        return "Family"
    number = 2
    while f"calendar {number}" in taken:
        number += 1
    return f"Calendar {number}"


def follow_a_rename(config, old, new):
    """A person renamed on the form keeps their turns in every chore.

    Chores hold names as plain text, so without this the natural way to
    replace the invented Mia — open her, type your own child's name, save —
    leaves "Set the table" rotating between Mia and Theo for ever, and the
    dashboard announcing the turn of somebody who is not there. Skipped when
    another person still has the old name: then it was not a rename.
    """
    if not old or not new or old == new:
        return
    if old in config_module.people_names(config):
        return
    config_module.rename_in_chores(config, old, new)


def check_feed(item, config):
    """Fetch a pasted iCal URL and describe what came back.

    With a guest list on the form, the answer is "3 of the 24" — and a red
    "none of them" when the list matches nobody. That case is the failure the
    old global filter hid: a working link, a full calendar, and a dashboard with
    nothing on it. Red, because that is exactly what saving would give.
    """
    url = (item.get("url") or "").strip()
    if not url:
        return {"ok": False, "message": "Paste a link first."}
    wanted = addresses(item.get("shared_with"))
    try:
        current_budget().check_access()
        found = describe_feed(
            url, config_module.tzinfo_for(config),
            today=config_module.today_for(config),
            days_ahead=int(config.get("calendar_days_ahead") or 14),
            shared_with=wanted,
        )
    except FeedError as exc:
        if exc.status_code in (401, 403, 404, 410) or exc.invalid_data:
            if exc.status_code in (401, 403):
                message = "This calendar isn't allowing DinkyDash to read it."
            elif exc.status_code in (404, 410):
                message = ("We couldn't find a calendar at this link. It may be private, "
                           "out of date, or copied incorrectly.")
            else:
                message = ("This link didn't return readable calendar data. It may open "
                           "a calendar webpage or a sign-in page instead.")
            return {"ok": False, "link_help": True, "message": message,
                    "recovery": "Copy a fresh iCal / ICS sharing link from your calendar's "
                                "settings, paste it above, then test again. See the provider "
                                "instructions above for the right link."}
        return {"ok": False, "message": str(exc)}
    except GenerationError as exc:
        return {"ok": False, "message": str(exc)}
    days = found["days_ahead"]
    if not found["total"]:
        return {"ok": True, "message":
                f"That link works, but there is nothing on it in the next {days} days."}
    who = ", ".join(wanted)
    if wanted and not found["count"]:
        return {"ok": False, "message":
                f"That link works and has {found['total']} events in the next {days} days, "
                f"but none of them is shared with {who}. Check the address — it has to be "
                f"the one on the invitation."}
    if wanted:
        count = found["count"]
        lead = (f"{count} of the {found['total']} events over the next {days} days "
                f"{'is' if count == 1 else 'are'} shared with {who}.")
    else:
        lead = f"{found['count']} events over the next {days} days."
    nxt = found["next"]
    tail = ""
    if nxt:
        when = "all day" if nxt["all_day"] else format_time(
            nxt.get("start") or nxt.get("time"), clock_of(config))
        tail = f" Next up: {nxt['title']}, {nxt['date']} at {when}."
    return {"ok": True, "message": lead + tail}


def removal_prompt(config, section, item):
    """Name what will be removed, including the effects on chore assignments."""
    name = item.get("name") or item.get("title") or item.get("label") or section["singular"]
    message = "This cannot be undone."
    if section["key"] == "people" and config_module.people_names(config).count(name) == 1:
        message += f" {name} will also be removed from chore rotations."
        unassigned = [c["title"] for c in config.get("recurring") or []
                      if c.get("choices") and all(p == name for p in c["choices"])]
        if unassigned:
            message += " These chores will have nobody assigned: " + ", ".join(unassigned) + "."
    elif section["key"] == "calendars":
        message += " Stored events from this calendar will also be removed."
    return {"title": f"Remove {name}?", "message": message,
            "confirm": f"Remove {name}", "cancel": f"Keep {name}"}


def confirm_action(prompt, cancel_url, fields=None):
    """A normal confirmation page also works without JavaScript."""
    return render_template("settings/confirm.html", prompt=prompt,
                           cancel_url=cancel_url, fields=fields or {})


@bp.route("/<section_name>/<item_id>/delete", methods=["POST"])
def section_delete(section_name, item_id):
    section = section_or_404(section_name)
    config = current_config()
    items = config.get(section["key"]) or []
    index, removed = config_module.find_item(items, item_id)
    if removed is None:
        abort(404)
    if request.form.get("confirmed") != "yes":
        return confirm_action(removal_prompt(config, section, removed),
                              url_for("settings.section_edit", section_name=section_name,
                                      item_id=item_id))
    items.pop(index)
    if section_name == "people":
        # Deleting Mia means Mia is gone from the dashboard, turns included — not
        # a chore still announcing her day. Unless somebody else has the name.
        gone = removed.get("name")
        if gone and gone not in config_module.people_names(config):
            config_module.drop_from_chores(config, gone)
    save(config)
    flash(f"Removed {removed.get('name') or removed.get('title') or removed.get('label') or 'it'}.", "ok")
    return redirect(url_for("settings.section_list", section_name=section_name))


@bp.route("/<section_name>/<item_id>/move", methods=["POST"])
def section_move(section_name, item_id):
    """Reorder displayed items; this does not change a chore's participants."""
    section = section_or_404(section_name)
    config = current_config()
    items = config.get(section["key"]) or []
    index, item = config_module.find_item(items, item_id)
    if item is None:
        abort(404)
    target = index + (-1 if request.form.get("direction") == "up" else 1)
    if 0 <= target < len(items):
        items[index], items[target] = items[target], items[index]
        save(config)
    return redirect(url_for("settings.section_list", section_name=section_name))


@bp.route("/screen", methods=["GET", "POST"])
def screen():
    """Edit colours and, in cloud mode, show or rotate the screen URL."""
    config = current_config()
    if request.method == "POST":
        if request.form.get("action") == "rotate":
            return rotate_screen_token()
        theme = request.form.get("theme")
        if theme in config_module.THEMES:
            config["theme"] = theme
            save(config)
            flash(f"Dashboard set to {theme}.", "ok")
        return redirect(url_for("settings.screen"))
    link = absolute_url(board_path()) if current_app.config["MODE"] == CLOUD else None
    return render_template("settings/screen.html", config=config,
                           themes=config_module.THEMES, screen_link=link,
                           screen_qr=qr_svg(link) if link else None,
                           replacement=SCREEN_REPLACEMENT)


def qr_svg(link):
    """Draw the credential locally as inline SVG; segno is a cloud-only dependency."""
    try:
        import segno
    except ImportError:  # pragma: no cover - cloud installs it
        log.warning("segno is not installed, so the screen QR code is missing.")
        return None
    # Black on the template's white background, with a four-module quiet zone.
    out = io.BytesIO()
    segno.make(link, error="m").save(
        out, kind="svg", xmldecl=False, svgns=False, omitsize=True, border=4,
        dark="#000000", light=None, lineclass="qr")
    return out.getvalue().decode("utf-8")


def rotate_screen_token():
    """Give the dashboard a new URL, and stop the old one working.

    **This is the only revocation a screen token has.** It does not expire and
    it is not single use, so a parent who has shared a screenshot too widely
    has exactly this button. It must therefore be honest about the cost: every
    screen already showing the dashboard goes blank until somebody opens the new
    URL on it.
    """
    if current_app.config["MODE"] != CLOUD:
        abort(404)
    if request.form.get("confirmed") != "yes":
        return confirm_action(SCREEN_REPLACEMENT, url_for("settings.screen"), {"action": "rotate"})
    token = screens.rotate(current_app.config["POOL"], current_family_id())
    if token is None:
        flash("That did not work. Try again.", "error")
    else:
        flash("New screen link. Open it on every screen showing this dashboard — "
              "the old link has stopped working.", "ok")
    return redirect(url_for("settings.screen"))


def describe_minutes(minutes):
    """An interval as the page says it — "Every hour", not "60"."""
    if minutes == 1440:
        return "Once a day"
    if minutes >= 60 and minutes % 60 == 0:
        hours = minutes // 60
        return "Every hour" if hours == 1 else f"Every {hours} hours"
    return "Every minute" if minutes == 1 else f"Every {minutes} minutes"


def cadence_choices(current):
    """The offered intervals, plus whatever the file already says if it differs.

    A hand-edited `refresh_minutes: 45` is a real setting, and a select that
    could not show it would silently rewrite it the first time anyone saved.
    """
    minutes = sorted(set(REFRESH_CHOICES) | {current})
    return [(m, describe_minutes(m)) for m in minutes]


def cadence_values(config):
    """The two keys as the form wants them — an int and an "HH:MM" string.

    `brief_time` stays `HH:MM` whatever clock the family reads: it is the value
    of an `<input type="time">`, which takes that shape on the wire and draws it
    in the reader's own locale. The prose below is the part that follows the
    setting.
    """
    return {
        "refresh_minutes": int(schedule.refresh_interval(config).total_seconds() // 60),
        "brief_time": schedule.brief_time(config).strftime("%H:%M"),
    }


def cadence_summary(config):
    """The one line the settings home shows: "Calendars every hour · daily headline at 06:00"."""
    values = cadence_values(config)
    cadence = describe_minutes(values["refresh_minutes"])
    written = format_time(schedule.brief_time(config), clock_of(config))
    return (f"Calendars {cadence[:1].lower()}{cadence[1:]} · "
            f"daily headline at {written}")


@bp.route("/refresh", methods=["GET", "POST"])
def refresh():
    """The two cadences: how often the calendars are fetched, and when the brief is written."""
    config = current_config()
    stored = cadence_values(config)
    choices = cadence_choices(stored["refresh_minutes"])
    allowed = {m for m, _ in choices}
    values, problems = stored, []

    if request.method == "POST":
        # Show back what was submitted, not what is still on disk.
        values = {
            "refresh_minutes": request.form.get("refresh_minutes", "").strip(),
            "brief_time": request.form.get("brief_time", "").strip(),
        }
        minutes, brief = None, None
        try:
            minutes = int(values["refresh_minutes"])
        except ValueError:
            pass
        if minutes not in allowed:
            problems.append("Pick one of the calendar intervals offered.")
        try:
            # <input type="time"> posts "HH:MM", but "HH:MM:SS" with a step set.
            brief = time.fromisoformat(values["brief_time"]).strftime("%H:%M")
        except ValueError:
            problems.append("The time the daily headline is written should look like 06:00.")

        if not problems:
            config["refresh_minutes"] = minutes
            config["brief_time"] = config_module.quoted(brief)
            save(config)
            flash("Saved.", "ok")
            return redirect(url_for("settings.refresh"))

    return render_template(
        "settings/refresh.html", config=config, values=values,
        problems=problems, choices=choices,
    )


@bp.route("/refresh-now", methods=["POST"])
def refresh_now():
    """Fetch the calendars and nothing else — the free half of "Rewrite daily headline"."""
    config = current_config()
    try:
        payload = refresh_calendars(config, current_store(), budget=current_budget())
    except GenerationError as exc:
        flash(str(exc), "error")
        return redirect(url_for("settings.home"))
    except Exception as exc:  # a broken feed or an unwritable file shouldn't 500 the UI
        log.exception("Calendar refresh failed")
        flash(f"Could not refresh the calendars: {exc}", "error")
        return redirect(url_for("settings.home"))

    count = len(payload.get("events") or [])
    days = int(config.get("calendar_days_ahead") or 14)
    broken = [s for s in payload.get("calendar_statuses") or [] if s.get("ok") is False]
    message = f"Calendars refreshed — {count} event{'' if count == 1 else 's'} over the next {days} days."
    if broken:
        # Named, because "which one" is the first thing anybody asks. The URL
        # stays out of it: it is a password.
        message += (f" {len(broken)} didn't answer: "
                    f"{', '.join(sorted(s['label'] for s in broken))}.")
    flash(message, "error" if broken else "ok")
    return redirect(url_for("settings.home"))


@bp.route("/account", methods=["GET", "POST"])
def account():
    """Your data, and getting rid of it. Cloud mode only.

    Not registered behind a mode check but hidden behind one: a self-hoster has
    no account to delete and no export to want — their data is a YAML file and
    two JSON files they already have, in a directory they chose.
    """
    if current_app.config["MODE"] != CLOUD:
        abort(404)
    if request.method == "POST":
        return delete_account()
    return render_template(
        "settings/account.html", config=current_config(),
        address=accounts.address_for(current_app.config["POOL"],
                                     session_module.current_user_id()))


@bp.route("/account/export")
def export_account():
    """The family's settings, dashboard and retained generation history as JSON.

    **The family's own data comes from the store**, which is the only thing that
    knows what it is. Two things it deliberately cannot answer are read directly
    and named as such:

    * the plan, the trial and when the account was made, which are the
      platform's bookkeeping rather than the family's data;
    * all retained daily generations and recent rewrites. `recent_notes` returns note *text* and
      nothing else, because it exists to stop the model repeating itself — an
      export needs the date and the headline with it, and widening the store's
      operation to suit one caller would make every other caller carry it;
    * recorded screen sizes. The store writes one and does not list them.

    `Cache-Control: no-store` because this is the most concentrated copy of a
    family's data the app ever produces, and a shared cache holding it is worse
    than any single page.
    """
    if current_app.config["MODE"] != CLOUD:
        abort(404)
    store = current_store()
    config = store.load_config()
    payload = store.load_payload(config) or {}
    export = {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "family": _family_facts(),
        "settings": config,
        "board": payload,
        "generations": _generations(),
        # Recent rewrites can differ from the final brief saved for that date.
        "written_lines": _written_lines(),
        "screen_sizes": _screen_sizes(),
    }
    body = json.dumps(export, indent=2, ensure_ascii=False, default=str)
    return body, 200, {
        "Content-Type": "application/json; charset=utf-8",
        "Content-Disposition": 'attachment; filename="dinkydash-export.json"',
        "Cache-Control": "no-store",
        "X-Robots-Tag": "noindex",
    }


def _generations():
    """All retained daily briefs and their metadata, including older rows."""
    with current_app.config["POOL"].connection() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT generated_for_date, generated_at, status, brief, model,
                      input_tokens, output_tokens, error
               FROM generations WHERE family_id = %s ORDER BY generated_for_date""",
            (current_family_id(),),
        )
        keys = ("generated_for_date", "generated_at", "status", "brief", "model",
                "input_tokens", "output_tokens", "error")
        return [dict(zip(keys, row)) for row in cur.fetchall()]


def _written_lines():
    """Every retained history entry for this family, with its date.

    Read directly rather than through `store.recent_notes`, which returns note
    text alone — see `export_account`. Scoped to the session's family like
    everything else, and that id never comes from the request.
    """
    with current_app.config["POOL"].connection() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT date, headline, note, note_kind, created_at
               FROM content_history WHERE family_id = %s ORDER BY date, id""",
            (current_family_id(),),
        )
        keys = ("date", "headline", "note", "note_kind", "created_at")
        return [dict(zip(keys, row)) for row in cur.fetchall()]


def _screen_sizes():
    """Each recorded screen size for this family.

    Read directly, like the generations: the store records a size and does
    not list them. Scoped to the session's family, which never comes from
    the request. The screen token is not a column, and the family id stays
    out of the file.
    """
    with current_app.config["POOL"].connection() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT width, height, pixel_ratio, user_agent,
                      first_seen_at, last_seen_at
               FROM screen_sizes
               WHERE family_id = %s
               ORDER BY first_seen_at, width, height, pixel_ratio""",
            (current_family_id(),),
        )
        keys = ("width", "height", "pixel_ratio", "user_agent",
                "first_seen_at", "last_seen_at")
        return [dict(zip(keys, row)) for row in cur.fetchall()]


def _family_facts():
    """The platform's own bookkeeping about a family, for the export."""
    with current_app.config["POOL"].connection() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT plan, status, trial_ends_at, created_at, lapsed_at,
                      calendar_added_at, activated_at,
                      stripe_customer_id, stripe_subscription_id, subscription_status,
                      subscription_period_end, subscription_cancel_at, billing_access_until
               FROM families WHERE id = %s""",
            (current_family_id(),),
        )
        row = cur.fetchone()
    if row is None:
        return {}
    # **The screen token is not in here.** An export is a file that gets emailed
    # to somebody, saved to a downloads folder and forgotten; a live credential
    # should not ride along in one. It is on the screen page, where it can be
    # rotated in the same breath as being read.
    return dict(zip(("plan", "status", "trial_ends_at", "created_at", "lapsed_at",
                     "calendar_added_at", "activated_at",
                     "stripe_customer_id", "stripe_subscription_id", "subscription_status",
                     "subscription_period_end", "subscription_cancel_at", "billing_access_until"), row))


def delete_account():
    """Delete this family for good, if they typed their own address back.

    **The confirmation is the address on the account**, the way a repository
    host asks for the repository name. A button alone is one mis-tap from a
    family losing a dashboard they set up; typing an address they had to know is
    friction that only the right person can pass.

    The family comes from the session and from nowhere else, so there is no id
    to get wrong and no way to be handed somebody else's.
    """
    pool = current_app.config["POOL"]
    address = accounts.address_for(pool, session_module.current_user_id())
    typed = (request.form.get("confirm") or "").strip().lower()
    if not address or typed != address.lower():
        flash("Type the email address on this account to confirm.", "error")
        return redirect(url_for("settings.account"))

    from dinkydash.billing import BillingError
    try:
        accounts.delete_family(pool, current_family_id(), billing=current_app.config["BILLING"])
    except BillingError:
        flash("We could not stop your billing, so your account has been kept. Please try again later.", "error")
        return redirect(url_for("settings.account"))
    session_module.sign_out()
    flash("Your account and dashboard data have been deleted. All screen links have stopped working.", "ok")
    return redirect(url_for("auth.login", deleted=1))


@bp.route("/system", methods=["GET", "POST"])
def system():
    """The family's name, clock and whereabouts — and, self-hosted, the model.

    **Which model runs is not a hosted family's setting**, because it is not
    their API key. Self-hosted, the key is theirs and so is the bill, so the
    model is a free text box with its price beside it. Hosted, the box would
    offer a choice the platform does not honour. Cloud mode hides and ignores
    the field here; the shared generation budget also overrides saved model
    and token settings before either hosted caller reaches the API.
    """
    config = current_config()
    if request.method == "POST":
        config["family_name"] = request.form.get("family_name", "").strip()
        config["location"] = request.form.get("location", "").strip()
        timezone = request.form.get("timezone", "").strip()
        if timezone:
            config["timezone"] = timezone
        clock = request.form.get("clock", "").strip()
        if clock in CLOCKS:
            config["clock"] = clock
        model = request.form.get("claude_model", "").strip()
        if model and current_app.config["MODE"] != CLOUD:
            config["claude_model"] = model
        save(config)
        flash("Saved.", "ok")
        return redirect(url_for("settings.system"))

    try:
        from zoneinfo import available_timezones
        zones = sorted(available_timezones())
    except Exception:
        zones = [config.get("timezone", "UTC")]
    # Each choice is labelled with what the formatter actually prints, so the
    # example beside it cannot drift from the times on the wall.
    names = {"24h": "24-hour", "12h": "12-hour"}
    clocks = [(name, f"{names[name]} ({format_time(time(15, 45), name)})")
              for name in CLOCKS]
    return render_template("settings/system.html", config=config, zones=zones,
                           clocks=clocks)


# -- telling us something ---------------------------------------------------

NOTHING_WRITTEN = "Write something first, then press Send."
TOO_LONG = ("That is longer than this form sends. Trim it to {longest:,} characters, "
            "or email it to {support} instead.")
TOO_MUCH = ("That is more than this form takes in an hour. Email {support} and it "
            "will reach the same person.")
DID_NOT_GO = ("That did not send — the fault is ours, not yours. Try again in a "
              "minute, or email it to {support}.")
IT_WENT = "Thank you — that has gone to a person, and every one is read."


@bp.route("/feedback", methods=["GET", "POST"])
def feedback():
    """Tell us something: one form, one email, nothing stored (DIN-34).

    A 404 rather than a disabled page when there is nowhere to send it. The
    condition is `feedback.enabled()`, which is the same one the pill in
    `settings/base.html` is drawn behind, so a route that cannot work is never a
    route somebody is offered. It is also what keeps `dinkydash.mail` unimported
    on a machine with no mail provider.

    Behind the blueprint's own `guard()` like every other page here, so in cloud
    mode a message always has an account behind it. That is the spam control
    that matters: the open door is `/login`, and it is Turnstile's.
    """
    if not feedback_module.enabled():
        abort(404)
    if request.method == "GET":
        return _feedback_page()

    message = feedback_module.clean(request.form.get("message"))
    support = feedback_module.support_address()
    if not message:
        return _feedback_page(message, NOTHING_WRITTEN)
    if len(message) > feedback_module.LONGEST:
        return _feedback_page(message, TOO_LONG.format(
            longest=feedback_module.LONGEST, support=support))

    limiter = current_app.config["FEEDBACK_LIMITER"]
    if not limiter.allow(_who_is_writing()):
        return _feedback_page(message, TOO_MUCH.format(support=support))

    # Imported here for the reason the route is gated at all: on a machine with
    # no key, nothing on this path is ever reached, so nothing imports `mail`.
    from dinkydash.mail import MailError

    cloud_mode = current_app.config["MODE"] == CLOUD
    try:
        feedback_module.submit(
            message,
            address=current_address(),
            family_id=current_family_id() if cloud_mode else None,
        )
    except MailError as exc:
        # The exception, never the message. What somebody wrote is theirs, and
        # what failed is our mail provider.
        log.warning("A feedback message did not go out: %s", exc)
        return _feedback_page(message, DID_NOT_GO.format(support=support))

    # That one went, and nothing of what it said.
    log.info("A feedback message was sent.")
    flash(IT_WENT, "ok")
    return redirect(url_for("settings.home"))


def _feedback_page(message=None, problem=None):
    """The form, empty or holding back what somebody has already typed."""
    return render_template("settings/feedback.html", message=message,
                           problem=problem, longest=feedback_module.LONGEST,
                           support=feedback_module.support_address(),
                           address=current_address())


def _who_is_writing():
    """The rate-limit key: the family hosted, the caller's address otherwise.

    The family rather than the address, because the limit is on an account and
    a household may well have two parents and two phones. Self-hosted there is
    no account to key on and no shared reputation at stake — the caller's own
    network is the limit — so it falls back to the address `ratelimit` can see,
    which on a home network is deliberately nothing at all.
    """
    if current_app.config["MODE"] == CLOUD:
        return current_family_id()
    return ratelimit.client_ip(request)
