"""First-touch attribution: what first brought a browser here.

Pure parsing and sanitising, shared by the marketing site's cookie and the
app's signup pages. Nothing here reads a request or a session -- `web/attribution.py`
is where those live -- so the shape of a value can be tested without Flask.

Two kinds of value are kept. Campaign parameters are on the address of a paid
or tagged link. The landing page and the referring site are what tell an
organic visit apart: a search result carries no campaign parameters, so
without them every family who found a page through Google looks the same.
"""

import json
import re
from urllib.parse import unquote

# Campaign parameters: what the cookie script and the app's query string may carry.
CAMPAIGN_FIELDS = ("utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
                   "gclid", "gbraid", "wbraid")

# Set only by the cookie script on the marketing site, never read from a query
# string, and each held to a shape: the path of a public page with no query
# string, and a bare host name. Neither can carry an address, a token or a
# search term, because neither has room for one.
SHAPES = {
    "landing_page": re.compile(r"/[A-Za-z0-9._~/-]{0,199}"),
    "referrer": re.compile(r"[a-z0-9.-]{1,200}"),
}

# Everything the marketing site's cookie may carry.
FIELDS = CAMPAIGN_FIELDS + tuple(SHAPES)

# The marketing site's first-touch cookie.
COOKIE_NAME = "dd_ft"

LONGEST_VALUE = 200


def _clean(value):
    if not isinstance(value, str):
        return None
    value = value.strip()[:LONGEST_VALUE]
    return value or None


def from_mapping(mapping, fields=CAMPAIGN_FIELDS):
    """Keep only `fields` from `mapping`, trimmed and length-limited.

    `mapping` is anything with `.get` -- a plain dict, parsed cookie JSON, or
    Werkzeug's immutable query-string dict. Everything else in it is dropped,
    and so is a value for a field in `SHAPES` that does not fit its shape.
    The default is the campaign fields alone, which is all a query string
    may set; the cookie passes `FIELDS`.
    """
    if not mapping:
        return {}
    result = {}
    for field in fields:
        value = _clean(mapping.get(field))
        if value and field in SHAPES and not SHAPES[field].fullmatch(value):
            value = None
        if value:
            result[field] = value
    return result


def from_cookie(raw):
    """Parse the first-touch cookie the marketing site sets, or `{}` if unusable.

    The browser stores it `encodeURIComponent`-escaped, because a cookie value
    cannot hold `{`, `"` or a space unquoted; `unquote` undoes exactly that
    and is a no-op on anything that was not escaped in the first place.
    """
    if not raw:
        return {}
    try:
        decoded = json.loads(unquote(raw))
    except (TypeError, ValueError):
        return {}
    if not isinstance(decoded, dict):
        return {}
    return from_mapping(decoded, FIELDS)
