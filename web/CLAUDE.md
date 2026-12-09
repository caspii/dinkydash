# The dashboard and the settings UI

Guidance for `web/`. The root `CLAUDE.md` holds the rules that apply to every change; this
file holds the ones that only bite here. Sizing conventions are in the root under
**Conventions** — this is the reasoning behind them and the traps in measuring them.

## Adding to the settings UI

**Adding a field to a settings section.** Add a tuple to the section's `fields` list in
`web/routes/settings.py` — `(name, label, kind, required, help)`. The list template and the edit
form both render from it, and `parse_field` reads it back. `kind` is one of `text`, `url`, `date`,
`monthday`, `textarea`, `checkbox`, `emoji`, `color`, `people`, `emails`, `schedule`. A new `kind` needs a
branch in `parse_field` and a branch in `web/templates/settings/edit.html`; nothing else.

**Validation errors belong to fields.** `validate` maps field names to messages. The editor links
an error summary to each control or fieldset, focuses the summary, and connects inline errors
with `aria-describedby` and `aria-invalid`. Grouped controls use legends; date parts and colour
choices also have individual names. Annual dates validate through `context.parse_monthday`,
which accepts 29 February but rejects impossible combinations. Invalid stored dates remain
editable in settings and are omitted from countdowns until repaired.

**A chore owns its participant order.** Render saved choices before unselected people and submit
them in that order. Reordering People or chores must not change it. The rotation picker moves
checked inputs in the DOM; without JavaScript, its update/move buttons redisplay the submitted
draft. Only Save persists it. Keep an initial hidden Save button so Enter still saves.

**The `schedule` kind writes three keys and is a field of none of them.** A chore is due every
day, on certain weekdays (`days`), or every few days (`every` with `starting`), and
`settings/_schedule.html` offers the three as one choice. `apply_schedule` replaces `parse_field`
for it: it removes all of `SCHEDULE_KEYS` and writes back only the chosen schedule's, so a stored
chore never holds a weekday list beside an interval and "Every day" leaves no key at all. A wrong
value is kept as typed for `validate`, whose message hangs on the field's own name. Every panel is
in the markup and a script hides the two not chosen, so the form works without one. Whether a
chore is due, and whose turn it is, is `context.chore_turn` and nothing in `web/` decides it.

**`date` means a date of birth, and it is bounded.** The input carries `min` and `max` of
1900-01-01 and today, and `validate` refuses anything outside them, naming the year it received.
Both halves are needed: a phone's year wheel scrolls down to the year 1, and without the server
check a mistyped year would show up on the People page as somebody 2,009 years old. A `date`
field that is not a birthday needs a kind of its own rather than a looser bound on this one.

**The `emoji` kind is a row of quick picks, None, and a dialog with the rest.** The row is
plain radios; the dialog is `settings/_emoji_picker.html` plus `web/static/emoji-picker.js`,
drawn once after the form (so Enter in its search box cannot press Save, and nothing in it
carries a `name`) and filled on first open from `web/static/emoji.json`. That list is
hand-maintained: nine groups, each entry `[emoji, Unicode's short name, search words]`, the
search words being British spellings and what a family calls things ("football", "biscuit",
"bins", "bonfire night"), and **nothing newer than Emoji 13.1**, so a Pi's Noto Color Emoji
draws all of it. `tests/test_emoji_picker.py` checks the shape, that nothing is in twice and
that every quick pick is in it. A choice lands in the field's `-own` radio — always in the
markup, hidden while empty — or ticks the quick pick it matches, ignoring the variation
selector, so "🍽️" from the list saves as the "🍽" the quick pick already had. The search box
also takes an emoji typed on the phone's own keyboard, which is how anything not on the list
gets in. Without the script, "More…" stays `hidden` and the row is what it always was. Server
side, `web/emoji.py` checks the *shape* of one emoji — a pictograph from Unicode's
`Extended_Pictographic` ranges (reserved space included, so next year's emoji pass), with an
optional variation selector and skin tone or tag flag, or a keycap, or a two-letter flag,
joined by zero-width joiners, ten code points at most — and `validate` answers anything
else, "🐶🐱" and "!!!" and "日本語" included, with "Choose one emoji." The standard library
cannot split graphemes, which is why the grammar is written out rather than counted. The
browser applies the same grammar before offering what was typed (`looksLikeEmoji` in
`emoji-picker.js`), so the dialog never offers what Save would refuse: change one, change
the other, and `tests/test_emoji_picker.py::TestOneEmoji` is the table to keep them honest
against.

**Adding a whole settings section.** Add an entry to `SECTIONS` and a row to
`web/templates/settings/home.html`. The list, edit, delete and reorder routes are generic and need
no changes.

**Edits stay protected until Save.** Mark editable forms with `data-dirty-guard` for the shared
`settings.js` navigation warning. Set it to `changed` when redisplaying an unsaved draft after
a calendar test or validation error. Only dirty forms attach `beforeunload`, so unchanged pages
remain eligible for Firefox's history cache. Custom controls that change submitted values must
emit a bubbling `input` or `change` event, including chore reordering.
Destructive forms use a named `data-confirm` prompt and
an empty `confirmed` field; the server must also require `confirmed=yes` and otherwise render
`settings/confirm.html`, so confirmation works without JavaScript. Home actions use `data-pending`
for the shared waiting dialog; keep their submit buttons unnamed so disabling them preserves the
POST body. The operator page overrides the interactions block to remain script-free.

**Every control has a hover, a press and a keyboard state, and a new one needs all three.** They
live at the foot of the shared sheet in `settings/base.html`. Hover rules sit behind
`@media (hover: hover)` — on a phone a hover is a tap that never ends, left glowing on the row
you just came back from — while `:active` and `:focus-visible` apply everywhere. The cue is one
the mockups set with `a:hover`: filled things darken, bare things get `--warm` or `--tint` behind
them, links underline, and nothing changes size. **An inline `style` on a button beats every one
of those rules**, which is why "Not now" and "Delete my account" became `.btn.quiet` and
`.btn.danger.fill` rather than keeping theirs; a new look for a button is a variant, not an
attribute. Two more things a pointer expects: `.btn:disabled` looks disabled and refuses the
cursor, and on a list page the link stretches over the whole row (`a.row-main::after`), so the
avatar and the pill open the item the way the home page's rows already did; anything that must
stay its own target inside a row sits above it the way `.move` does.

**The feedback pill is drawn on every page of the signed-in area, and its condition is
"is there anywhere to send it".** `settings/_feedback.html` is a link to `/settings/feedback`
docked to the foot of the shell, dismissible for good in `localStorage` — so the settings home
also carries a row to the same page, because an offer that can be waved away has to exist
somewhere it cannot be lost. Three kinds of page drop the `{% block feedback %}`: the sign-in
pages, which have no session for the page it leads to; `/admin`, which carries no script of any
kind; and the feedback page itself. The dashboard is outside the shell and could never have it.
**Not a mode check** — `web.feedback.enabled()` asks whether a mail key is set, so a Pi with no
mail provider is offered nothing rather than a button that fails, and the same function gates the
route, which 404s. Nothing is stored: `web/feedback.py` composes one email to
`feedback.recipient()` with the family's own address as the reply-to, carrying the words, that
address and the family id and nothing from the dashboard. **Where it lands is movable and the
address the app prints is not**: `DINKYDASH_FEEDBACK_TO` routes messages to a mailbox somebody
actually reads, while `mail.support_address()` stays the reply-to on our own mail, the contact in
the legal pages and what the form offers when a send fails. The privacy policy describes the
mailbox a message arrives in, so moving one means reading the other. **What somebody wrote is
never logged**, on the way out or on the way to a failure. `tests/test_feedback.py` holds each of those.

**A route gets its store from `web.family.current_store()`, never from `app.config`.** In single
mode that is the one `FileStore` the process was built with. In cloud mode it is a `PostgresStore`
built for this request from the family on the session, cached on `g`, over the process-wide pool.
A route that reads `app.config["STORE"]` directly works in single mode and serves `None` in cloud
mode, which is the failure that looks like a bug in something else.

**Poking at cloud mode locally: `dev.py` serves a session cookie without `Secure`; anything else
serves it with, and every client disagrees about what that means over `http://localhost`.** Cloud
mode is https-only, so `create_app` marks the cookie `Secure`. `dev.py` clears that flag on its own
dashboard process, which binds to loopback, so every client below signs in there — Safari
included — and its `/login` page has a **DEV ONLY** sign-in box that needs no email. A cloud
app started any other way keeps the flag, and gets four different answers:

| Client | Sends a `Secure` cookie to `http://localhost`? |
|---|---|
| Chrome (89+), Firefox (75+) | Yes — loopback is treated as a secure context |
| **Safari** | **No.** There is no loopback exception, so the preview cannot sign in at all |
| `curl` | Sometimes, depending on version |
| `requests` | Never |

The failure looks identical in all the failing cases and looks nothing like a cookie problem: GETs
redirect to `/login` and POSTs come back 400 from the CSRF check, because there is no session to
hold a token. **Run the preview through `dev.py`**, and drive `app.test_client()` in
process for anything scripted — it has no cookie policy and exercises the same code. An hour went
into the `requests` half of that.

**A route that touches a store needs `session.guard`**, and the dashboard blueprint's `before_request`
is where that is decided. `board.healthz` is the one exemption and it is load-bearing: App
Platform's health check arrives with no cookie, and a 302 there fails it three times and rolls the
release back. It is also the only route that reads nothing, so it needs no family.

**`web/routes/screen.py` is the other exemption, and it is a separate blueprint for that reason.**
`/s/<token>` has no session by design — a wall panel cannot sign in — so it is not behind `guard()`
and never should be. What replaces the session is the token, resolved by `family.store_for_token`;
what replaces the guard is that the two routes there are GETs that reach a dashboard. The board
GET also records a screen size when a refresh sends `X-Viewport` (DIN-149); the manifest stays a read.
Registered only in cloud mode, like `auth`. **In cloud mode `/` is a redirect**, so anything that
links to a dashboard — the "View dashboard" button, `/preview`'s
iframes — uses `web.urls.board_path()`. Build absolute credential URLs with
`web.urls.absolute_url(path)`: it uses HTTPS and the configured `DINKYDASH_APP_HOST`, with the
request host as a development fallback. The login-link CLI shares the origin policy and accepts
an explicit local `--base-url`. QR codes are drawn by `settings/_screen_link.html`, included by
`/settings/screen` and by the last step of the set-up checklist, and nowhere else.

**`web/routes/admin.py` is the third blueprint only cloud mode registers, and its gate is a list.**
`/admin` (DIN-37) shows signups and activations by week, how many families have an active paid
subscription, and the newest accounts to the operator and
to nobody else: `guard()` first, so a signed-out visitor is sent to `/login` like everywhere else,
then `family.is_admin()`, which compares the signed-in account's address with
`DINKYDASH_ADMIN_EMAILS` and answers a miss with a 404 — never a 403, and an unset list is nobody.
Everything on it comes from `dinkydash/growth.py`: signup and activation counts that read no
family row, a paying count that aggregates lifecycle status, Stripe subscription status and the
stored plan interval, and a roster
that reads the address, the bookkeeping columns and the sizes that family's screens have reported,
and never the config — `tests/test_admin.py` puts a
named child and a labelled calendar on a family and asserts neither reaches the page. The chart is
inline SVG drawn from numbers the route works out (`admin.chart`), because arithmetic in a
template is arithmetic nobody tests. Its
two series colours are the shell's own `--accent` and `--purple`, checked as a pair on the card's
white with the dataviz palette validator (CVD ΔE 24.7, both above 3:1); a third series means
running it again, not picking a colour. `tests/test_admin.py` covers the gate, the bounds on
`?weeks=` and the drawing.

**Three more panels hold the same bound** (DIN-71): a daily total of calls charged against the
breaker (`growth.spend_by_day`, `global_model_spend`, no family id) beside today's count against
the ceiling `PostgresBudget.allow` is currently enforcing (`budget.today_status`); counts of
families trialling, lapsing within `growth.LAPSING_SOON_DAYS` days and already lapsed
(`growth.trial_health`, from `families.status` and `trial_ends_at`); and `calendar_health` rows
counted by `last_fetch_status` (`growth.calendar_health`), with the worst current run of
consecutive failures shown only once something has counted one above zero — until then the panel
is the last result per feed as aggregate counts, nothing about duration. None of the three takes
or renders a family id, a calendar id, or a calendar's URL.

**The settings home's app bar says who is signed in, and is the one place `/admin` is linked
from.** Under the title sits the account's address — hosted only, there is nobody signed in on a
Pi — and for an address on `DINKYDASH_ADMIN_EMAILS` a "View admin" action beside "Dashboard".
Both come from `family.current_address()`, which reads the account's row at most once per
request and answers None in single mode without touching a pool, so a self-hoster with the
variable set still gets a page. `is_admin()` compares that address and takes no argument, so
nothing a request carries can reach the comparison; `tests/test_admin.py` asserts the link is
shown to the listed address and to nobody else, in either mode.

**The app bar lives in `settings/base.html`.** Pages set `back_href` and `back_label` for
the back link; the heading reuses the `title` block. Settings home and sign-in pages override
`appbar` for their branded headers. Save belongs at the end of the form. Keep an initial
hidden Save button before "Test calendar link" so Enter saves.

**Every form that writes needs one hidden field.** `<input type="hidden" name="csrf_token"
value="{{ csrf_token() }}">`, right inside the `<form>`. `csrf_token()` is a Jinja global set up by
`web/session.py`, so no route has to remember to pass anything — but a form without the field is a
400, in both modes, and `tests/test_auth.py` walks the templates and fails on one. There is
deliberately no switch to turn the check off; the test client in `tests/conftest.py` fills the field
in the way a browser does.

**The settings home has two personalities**, decided by `web/setup.py`. Until the family is set up
and its first dashboard written, the top of the page is a checklist — who lives here, time zone, a
calendar, the screen — and the daily controls (Refresh calendars, View dashboard, Rewrite daily headline) are not
offered at all; after that it is the day's status card. A hosted family is created with an invented
household in it so the dashboard has something to show (DIN-41), each person and pet marked
`invented: true`, and step one names what is still marked. Saving the item from the edit form
clears the mark; renaming a person follows into the chores that name them, and removing one drops
them from those rotations. **The signal is the config, not the mode** — a freshly cloned Pi running
the untouched example file is in the same state — so there is no `cloud` branch in it, and it
leaves on its own. Nothing to dismiss and nothing remembered. The engine asks the same question
(`config.is_set_up`) before writing a brief, so the page and the tick cannot disagree. The time
zone step reads the phone's own zone with `Intl.DateTimeFormat` and offers it as one tap to
`POST /settings/timezone`, which refuses any name `zoneinfo` does not know.

**Two chromes, one base.** `settings/base.html` is the phone-shaped shell for everything a person
signs into — the settings pages and, in cloud mode, `auth/login.html` and `auth/sent.html`. The
manifest link in its `<head>` is a `{% block manifest %}` so the login page can drop it: the
manifest route is behind the login, and asking for it from outside would only ever be a redirect.

**Fathom is not part of the shell.** `web/templates/_fathom.html` is included by the three
public sign-in pages and by the one-shot page that counts a new account. `FATHOM_SITE_ID`
unset draws nothing. The settings pages, billing, `/admin` and the dashboard do not include
it, and a new page under the shell must not either — the counter stops at the door.

**`cloud` is the template global for the mode**, not Flask's `config`. The settings pages pass the
*family's* config dict under that name and shadow the app's, which is why `create_app` sets a
separate `cloud` boolean — the Sign out button on the settings home is the first thing to use it.

Hosted refreshes and feed checks take the same account-access check as generation. Hiding a
button is not enforcement. `current_access()` supplies the settings status; the token route
resolves access for its own family and passes it to `render_board`. Lapsed dashboards hold the last
brief's date for 30 days, then show only the ended message, with the same no-store headers and
reload timer. Export, deletion and settings remain accessible. Exports include both all retained
`generations` and the separate recent `content_history`; the latter alone omits older briefs.

## The dashboard's layout

**Changing the dashboard layout.** Everything is sized in `rem` off one root value, so check all three
sizes at `/preview` rather than just the one you are looking at.

That root value is *measured*, not guessed. The script at the foot of `board.html` binary-
searches the largest `html { font-size }` whose content still fits the viewport, capped at
`min(120px, innerHeight / 9)`. A quiet day therefore grows until it fills the screen. A busy
day shrinks only as far as a readable floor (13px). If it still overflows there, the script
hides one thing at a time — locations (`.tight`), then tomorrow (`.drop-tomorrow`), then
the furthest countdown, then the last of today's events — and searches again afterwards so
the type can grow back. **A step is kept only if the page comes out shorter.** In two
columns the taller column sets the height, so a row taken from the shorter one frees
nothing and only leaves a gap: today's events are never hidden to make room for the side
card. The first event and the nearest countdown always stay. Today's hidden events are
removed whole and counted on a `+N more` line. When no step helps, the type goes below
the floor instead. Labels never go below 12px (`max(0.82rem, 12px)`). On a panel shorter
than 520px, tomorrow's addresses are hidden even when the day otherwise fits, because a
wrapped address is what pushes a short panel over. The CSS `clamp()` is the no-JS fallback
and is deliberately smaller. Because `body` is `height:100vh;overflow:hidden`, nothing ever
reports an overflow — so the script lets the page lay out freely for one measurement
(`height:auto`) and puts it straight back.

**The same script is what refreshes the dashboard, and it never reloads the page** (DIN-60). Every
`view.reload_seconds` it fetches `location.href`, parses the copy, and swaps the `<body>` in — then
re-fits, because the content changed. A copy that does not arrive (the fetch fails, times out at
30 s, comes back 5xx, or is not a dashboard at all) leaves the last good one on the wall, shows the
`.offline` badge — "Reconnecting · Last updated 08:20", or "Showing Thursday's dashboard" once the
day in `data-today` is over in the family's `data-timezone` — and tries again in a minute. A 4xx or
a redirect is a deliberate answer (the link was rotated, a session ended) and gets a real reload, so
the server's own page shows the way it always did. **A swap keeps the `<head>`**, and with it the CSS,
the fonts and the script itself, so the body carries `assets.board_version()` — a hash of the
dashboard's templates and font files — and a copy whose version differs is a deploy and gets a real
reload too, at the one moment that is safe: a copy has just arrived. The 30 s deadline is a promise
raced against the attempt, not only an abort, because older WebKit cannot abort a fetch and a
request that stalls would otherwise hold the in-flight guard for ever; the guard is time-based for
the same reason. The `<meta http-equiv="refresh">` survives only
inside `<noscript>`: a browser running the script must never see it, or the two race and the tag's
reload lands the error page the script exists to avoid. `tests/test_board_refresh.py` pins that
contract; the swap and the badge themselves are checked in a browser, below. The same fetch
sends `X-Viewport` (CSS width, height and `devicePixelRatio`) unless the page is framed, and
`/s/<token>` stores it; the first navigation sends no header. What this does *not*
cover is a reboot while offline — the browser then has nothing to show, and only a service worker
would change that, which DIN-60 keeps open.

**Nunito is served from `web/static/fonts/`, not from Google**, as one variable font per subset
(`nunito-latin.woff2`, `nunito-latin-ext.woff2`, covering weights 200-1000 so every weight the dashboard
asks for comes out of one download). `web/templates/_fonts.html` holds the `@font-face` rules and the
reasoning, inline in every page's head with a preload of the Latin file — a stylesheet cost each page
one more round trip before the font could start; `website/static/` has its own copy plus the italic
pair the marketing site uses. Editing
either means editing both — they are separate deployables on purpose, and `website/` never runs on
the dashboard. The files are byte-for-byte what Google was serving, so the metrics did not change; what
changed is that a screen at `/s/<token>` no longer tells Google that URL, and a Pi with no internet
renders the same dashboard rather than falling back to a system font.

**Inter sets the headlines**, from the same folder and preloaded the same way:
`inter-latin.woff2` and `inter-latin-ext.woff2`, cut down from the published variable font to
weights 500-800 with the optical-size axis kept, so a large heading draws Inter's tighter display
cut. It is the dashboard's headline and waiting screen; in settings, the app bar title,
`.card-title` and dialog headings. Large Inter wants negative tracking (about -0.03em at headline
sizes, less as it gets smaller). The `DinkyDash` wordmark stays in Nunito (`h1.wordmark`), as the
site's nav does. Body text, times, chores and countdowns are Nunito. Cutting it again needs
`fonttools`, which is a tool run once on a laptop, not a dependency:
`instantiateVariableFont(font, {"wght": (500, 800)})`.

**Depth is gradients and shadows, never blur, on the dashboard.** The page is a faint radial
gradient, the side column and the empty-day box are raised cards (`--card`, `--card-edge`,
`--card-lift`), and the chore pills carry a sheen and an inset edge. Every one of them is a token
with a dark value beside the light one. A Pi paints a gradient or a shadow once and leaves it;
`backdrop-filter` it repaints, which is why only the settings app bar and the site's nav use it.

It re-fits on `document.fonts.ready` as well as on resize, and that is not optional. Nunito and Inter arrive
after the first paint and sets taller lines than the system fallback, so a size measured before it
lands can overflow once it swaps in — measured at 557px of content in a 480px panel. The dashboard only
looks right because it re-measures when the font arrives.

**The agenda's time column is a token, because a family can choose a 12-hour clock.** It does not
shrink, so it is sized for the widest time that clock can write — `--time-column`, 5.2rem for
`12:00` and 7.35rem for `12:00` plus a smaller `pm`, selected by `data-clock` on `<html>` beside
`data-theme`. The suffix is a `<span class="meridiem">` at 0.65em; at full size it is wider than
the column and wraps under the digits, which is the gap beside the title. Twelve-hour times are
right-aligned in that column, so a one-digit hour ends on the same edge as `12:00`. Tomorrow's
type is 1.28rem against today's 1.9rem, and its column is `calc(var(--time-column) * 1.28 / 1.9)`,
so the footnote does not keep a gap sized for the larger row. **`data-clock` is on `<html>`, which a refresh keeps**, so `swap()` carries it across by
hand the way it already did the theme; forget that and a family who changes the setting gets the new
times in the old column until something forces a real reload. The times themselves are written in
`dinkydash/clock.py` — see the root `CLAUDE.md`. The span is added in the dashboard template only.

**The header's clock is the script's, and the server writes no time into it.** `.clock` sits
beside the date in `.when` and arrives empty; `drawClock()` fills it once a minute, on the
minute, with the hour and minute in the family's `data-timezone` and the shape `data-clock`
asks for — the two shapes of `dinkydash/clock.py`, with the same smaller `meridiem` span the
agenda uses. Empty is the no-script state on purpose (`.clock:empty` takes no room): a time that
stands still is worse than none. The hour and minute are read out of an `Intl` formatted string
rather than `formatToParts`, which older tablets lack, and a browser with no `Intl`, or one that
does not know the zone, falls back to the device's own clock. **A swap brings a new, empty
clock**, so `swap()` draws it before it fits. **A time earlier than the last one drawn is
midnight**, and the script fetches the next copy two seconds later instead of waiting for the
refresh timer, so the date, the turns and the agenda change with the clock. A frozen dashboard
has no clock, because its date is paused. It is the date's size and weight, 1.1rem, in `--text` where the date is muted, so it
adds no height to the header; `tests/test_board_clock.py` pins the contract, and the ticking is checked
in a browser with `page.clock`.

**The agenda's row budget.** `MAX_EVENTS = 5` is the budget for the whole agenda, not today's cap.
Today fills it first; tomorrow tops up whatever is left, capped again at `MAX_TOMORROW = 3` so it
stays a footnote even on an empty day. A five-event day therefore renders exactly as it did before
tomorrow existed. This is what "if there is space" means in code — a fixed row count, decided by a
pure function, rather than a layout measurement. The fit script may still hide tomorrow, or the
tail of today, when a short panel cannot hold the rows that budget already allowed.

What those rows cost depends on which column is taller, so measure against a real config rather
than `config.example.yaml`. In two-column mode the side column (chores plus countdowns) usually
sets the page height, and the agenda grows into slack it was already wasting. On a config with
three chores and four birthdays the 800x480 root moves 14.23px -> 14.10px on a three-event day —
under 1% — and 14.23px -> 13.32px on a quiet one. The two-chore example config has a shorter side
column, so there the agenda *is* the constraint and the same change costs 8% and 13%. The stacked
single-column layout (an iPad in portrait) has no side column to hide behind and always pays the
full price, around 13-18%. Everything fits at all three sizes in every case. Raising either
constant spends more type size, so measure at `/preview` before you do.

**There is no waiting screen.** Before the first brief the view is in state `first`: the
dashboard itself, with turns, countdowns and agenda worked out from the config, under a headline
worked out from the day, and no banner because no line is late. That holds while the family is
still setting up, which is what lets the settings home preview the dashboard from the first second.
It refreshes every minute rather than five, so the model's line reaches the wall soon after
[Two cadences, one tick](../dinkydash/CLAUDE.md#two-cadences-one-tick) writes it. The only
full-screen message is the ended-access one.

In two-column mode the body is a grid of agenda and side column, and both stretch to the
height left under the headline. The breakpoint is `min-aspect-ratio: 5/4` and `min-width:
640px`, so a 4:3 landscape tablet stays in two columns and a portrait tablet stacks the
side column under the agenda. An empty today puts `day-empty` on `.body` — a class, because
`:has()` is not in the oldest browser this page still lays out in — and that row gives the
side column the wider share (`1fr` / `1.8fr`), which is what keeps a countdown on one line
inside the side card's padding. The columns are `1.8rem` apart rather than wider because the
card's own edge separates them.
The empty box is `flex: 0 0 auto`, the height of its words, so tomorrow sits under it. Stacked, each column's flex basis is its content height and
leftover space is shared — a zero basis would split that page by ratio and let the side
column shrink shorter than its text. There is no note on the dashboard. Long event titles,
chore pills and countdowns wrap (`overflow-wrap: break-word`, `min-width: 0` on the flex item).

## Home screens and manifests

**Saving a page to a home screen.** `/` and `/settings/` each serve their own web app manifest
(`web/manifest.py` holds what they share), so a saved link gets the mark and a name instead of a
URL — the dashboard full screen for a tablet used as the panel, the settings UI standalone on a phone.
They must keep **different `id`s**: share one and the phone treats them as a single app, so saving
the dashboard would replace the settings icon. iOS reads none of the manifest; its icon and label come
from the `apple-touch-icon` link and `apple-mobile-web-app-title` in the page head, which is why
both are set on both pages. The PNGs in `web/static/` are drawn by `website/generate_favicon.py`,
which renders the same mark as the favicon at every size the site and the app need — the outputs
are committed, so Pillow stays out of `requirements.txt` (it is declared in `requirements-dev.txt`).
**Editing `favicon.svg` means re-running that script**, or the `.ico` and the PNGs keep serving the
old mark: `website/static/favicon.ico` sat two weeks behind its own SVG that way. The settings page offers this once and
remembers a "Not now" in `localStorage`; it hides itself when already running from a home screen.
Note that Chrome's own install prompt needs https, so on a home network it never fires and the
written steps are what people see.

**"View dashboard" opens the dashboard in its own tab, and so does the "Dashboard" link beside it.** The dashboard
is the wall panel: full screen, no link out, and it reloads itself for years. Opened in the same tab
from a settings page saved to a phone's home screen it was a dead end — a saved web app has no
address bar and, on an iPhone, no Back button, so the way out was to force-quit the app; and in a
Safari tab every self-reload adds a history entry, so Back needed one tap per reload spent looking.
Its own tab is a way back the dashboard never has to draw: a tab to close, an in-app sheet with Done on
iOS, a custom tab with an X on Android. **Do not answer this with a Settings control on the dashboard.**
A tablet set up in the same tab would keep it on the wall, because the reload keeps the URL; and
hosted, a tap on it from a panel with no session lands on `/login`, which has no reload timer, so
the wall stays there. `tests/test_settings.py` asserts the tab and the dashboard's lack of a way back.

**Copy and Share beside the screen link are the browser's own** — `navigator.clipboard` and
`navigator.share`, in `settings/_screen_link.html`. Nothing is fetched and nothing leaves the page
except by the person's hand. Share needs https, so a Pi on plain http gets Copy alone, by way of
the selection; without JavaScript neither button is drawn and the text is still one tap to select.
Hosted, the daily card also carries a **Screen link & QR code** button to `/settings/screen`: the
link is the finish line of the product, and as the ninth row down it was not found.

## Static files, and moving between pages

**Every static URL goes through `static_url()`, never `url_for('static', ...)`**.
`web/assets.py` puts the file's content version on the URL — `?v=` and twelve hex digits of its
SHA-256 — and answers a request carrying the
current version with a year of `Cache-Control` and `immutable`. A bare URL, or one with the version
from before a deploy, keeps Flask's `no-cache`. That is the whole difference between a tap that
draws at once and one that asks the server about the font first: Flask's default made every
navigation pay for the stylesheet and then the font again, one after the other, after the page.

**A static response carries no session.** `web/session.py` skips `save_session` for the static
endpoint, because Flask re-signs a permanent session on every response and marks the response
`Vary: Cookie` — and a font that varies on a cookie whose value changes with every page is one no
cache can ever match. Put a cookie on a static response and the year silently stops working.

**The settings shell crossfades between pages and renders the next one early.** Both live in
`settings/base.html`, and browsers that do not know them ignore them. `@view-transition
{ navigation: auto }` turns the cut into a 150 ms fade (Chrome 126+, Safari 18.2+). The
`speculationrules` block has Chrome (121+) fetch and render whichever `/settings/` link the pointer
hovers or a finger touches down on, so the tap lands on a page that is already there. **Every page
under `/settings/` is a read on GET, and has to stay one**: a prerender runs the page. The data
export is the one link that is not a page, and it is excluded by name — a new link that downloads,
charges or writes on GET goes in the same `not` clause. Forms are not links and are never
speculated. The dashboard is outside the pattern on purpose: it reloads itself, and `/preview` renders
it three times over.

## Measuring the dashboard

Everything below is about *checking* a layout change, and every line of it was learned the
hard way.

- **Headless Chrome lies about the viewport.** `--window-size=800,480` renders into 800x393 — 87px
  short — while `--screenshot` still writes an 800x480 PNG, so the bottom fifth looks empty when it
  is simply not there. Add 87 to the height you want (`--window-size=800,567` gives a true 480), and
  confirm it by reading `window.innerHeight` out of the page rather than trusting the flag. Chrome
  also reuses a running instance unless each run gets its own `--user-data-dir`, which silently
  makes every size in a loop return the first one's numbers.
- **Do not trust `--window-size` for layout work at all.** Even with the +87 correction it has been
  seen to ignore the flag and report a 756x469 viewport, which silently puts the dashboard on the wrong
  side of the `3/2` media query. Size the page with an **iframe of exactly the target dimensions**
  instead, the way `/preview` already does, and read the numbers out of `iframe.contentWindow`. That
  is deterministic; the flag is not.
- **Headless Chrome's `--screenshot` and `--dump-dom` hang until the timeout**, though they do
  write their output first. This used to be blamed on the dashboard's `<meta http-equiv="refresh">`;
  that tag now sits inside `<noscript>`, and on 11 September 2026 the Playwright-cached Chromium
  build hung just the same on `/healthz`, a page with no script and no tag. So it is the tool, not
  the page: always wrap the call in `timeout`, and prefer a driven browser (below) for anything that
  has to wait for something.
- **Checking the refresh needs a browser and a clock you control.** The script's timer is five
  minutes; Playwright's `page.clock.install()` and `fastForward()` fire it on demand, and
  `page.route()` can refuse, 503 or 404 the fetch to walk every branch — the memory note on
  scripted Playwright checks has the cached Chromium and the `NODE_PATH` to use.
- The honest check is `scrot` over SSH on the Pi itself: a real 800x480 panel, a real kiosk browser,
  no capture artifacts. The dashboard refreshes itself every 5 minutes on a default config, so a
  change takes one refresh to appear — check `refresh_minutes` before concluding it did not work.
