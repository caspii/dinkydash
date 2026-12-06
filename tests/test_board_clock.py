"""The time of day in the dashboard's header.

The server cannot tick, so the clock is an empty element the page's own script
fills in and keeps to the minute. The ticking needs a browser and is checked
there — see "Measuring the dashboard" in `web/CLAUDE.md`. What pytest can pin
is the contract between the template and that script: the element it fills,
the two values it reads, and the one dashboard that must not have a clock.
"""

import json
from datetime import date

from flask import render_template

from dinkydash import board
from dinkydash.store import FileStore
from tests.conftest import client_for
from web import create_app

CLOCK = '<div class="clock"></div>'


def app_for(tmp_path, config, payload=None):
    path = tmp_path / "config.yaml"
    path.write_text(config)
    if payload is not None:
        (tmp_path / "dashboard_data.json").write_text(json.dumps(payload))
    return create_app(FileStore(path))


def page_for(tmp_path, config):
    return client_for(app_for(tmp_path, config)).get("/").get_data(as_text=True)


class TestTheClockIsTheScriptsToFill:
    def test_the_header_has_an_empty_clock_beside_the_date(self, tmp_path):
        page = page_for(tmp_path, 'family_name: "The Wilsons"\n')
        assert page.count(CLOCK) == 1
        assert page.index('class="date"') < page.index(CLOCK)

    def test_no_time_is_written_by_the_server(self, tmp_path):
        """A page with scripting off shows no clock rather than a stopped one."""
        page = page_for(tmp_path, 'family_name: "The Wilsons"\n')
        assert ".clock:empty { display: none; }" in page

    def test_the_script_is_told_the_zone_and_which_clock(self, tmp_path):
        page = page_for(tmp_path, 'timezone: "Pacific/Auckland"\nclock: "12h"\n')
        assert 'data-timezone="Pacific/Auckland"' in page
        assert 'data-clock="12h"' in page
        assert 'getAttribute("data-timezone")' in page
        assert 'getAttribute("data-clock") === "12h"' in page

    def test_a_refresh_draws_the_clock_again(self, tmp_path):
        """The body a refresh swaps in arrives with the clock empty."""
        page = page_for(tmp_path, 'family_name: "The Wilsons"\n')
        swap = page[page.index("function swap(next)"):]
        swap = swap[:swap.index("function offline()")]
        assert swap.index("replaceChild") < swap.index("drawClock()") < swap.index("fit()")


class TestAPausedDashboardHasNoClock:
    def test_a_frozen_dashboard_keeps_its_date_and_shows_no_time(self, tmp_path):
        config = {"family_name": "The Wilsons", "timezone": "Europe/Berlin"}
        payload = {"generated_for_date": "2026-03-02", "headline": "Hi", "events": []}
        view = board.build_lapsed_view(config, payload, show_last_board=True)
        assert view["state"] == "frozen"
        app = app_for(tmp_path, 'family_name: "The Wilsons"\n')
        with app.test_request_context("/"):
            page = render_template("board.html", view=view, manifest_url="/m")
        assert date(2026, 3, 2).strftime("%A, %-d %B") in page
        assert CLOCK not in page
