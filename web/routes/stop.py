"""/mail/stop — the link at the foot of every trial email. Cloud mode only.

GET shows a button and changes nothing; only the POST stops the emails. A mail
security gateway fetches every link in a message before the person sees it,
and a link that acted on GET would stop the emails for everybody whose
employer scans their mail, without them ever pressing anything. The same
reasoning, and the same split, as `/login/link`.

The token is `users.mail_token`, looked up by `dinkydash.trial_mail`. A wrong
one is a 404 and never a hint, and wrong ones are counted per caller like the
screen route's, so a scan is not free. The page is not cached or indexed and
carries no script.
"""

import logging

from flask import Blueprint, abort, current_app, render_template, request

from dinkydash import trial_mail
from web import ratelimit

log = logging.getLogger(__name__)

bp = Blueprint("stop", __name__)

MOST_MISSES = 30
PER_SECONDS = 3600

UNCACHED = {"Cache-Control": "no-store, private", "X-Robots-Tag": "noindex, nofollow"}


@bp.record_once
def _build_the_limiter(state):
    state.app.config.setdefault("STOP_LIMITER", ratelimit.Limiter(MOST_MISSES, PER_SECONDS))


def _missed():
    """Count a wrong token against the caller, then answer 404 either way."""
    limiter = current_app.config["STOP_LIMITER"]
    caller = ratelimit.client_ip(request)
    if not limiter.allow(caller):
        log.warning("Email opt-out lookups from %s are over the limit.",
                    caller or "an unknown caller")
    abort(404)


@bp.route("/mail/stop", methods=["GET", "POST"])
def stop():
    pool = current_app.config["POOL"]
    if request.method == "GET":
        token = request.args.get("t", "")
        if not trial_mail.is_a_mail_token(pool, token):
            _missed()
        return render_template("auth/stop.html", token=token, stopped=False), 200, UNCACHED
    if not trial_mail.stop(pool, request.form.get("t", "")):
        _missed()
    log.info("Somebody stopped their trial emails.")
    return render_template("auth/stop.html", token="", stopped=True), 200, UNCACHED
