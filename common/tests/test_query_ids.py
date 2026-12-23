"""An id in the query string that is no id is refused, never a 500 (issue #442).

``str.isdigit`` is true for "²", which ``int`` then refuses, and for a run of
5,000 digits, past what ``int`` reads; a guard of ``isdigit`` before ``int``
let both through to a 500. Every route that takes an id (or a cursor or
sequence number) from the query is asked here with each, and with a number
too large for the database's integer, and must answer as it does for any
other bad value.

The hook generator and its party picker read ``?party=`` through
``ruins.pickers.chosen_party``, which the Game Master dashboard's slice
fixes (#427), so they are not listed here.
"""

from dataclasses import dataclass, field

from django.test import Client
from django.urls import reverse

from battle.services import create_battle
from common.test_helpers import BaseTestCase, mark_gate_passed
from gm.models import GMSession

#: What each route is asked with: a digit ``int`` refuses, more digits than
#: ``int`` reads, and a number past the database's integer.
NOT_IDS = {
    "superscript two": "²",
    "five thousand digits": "9" * 5000,
    "past the database's integer": "9" * 30,
    "Arabic-Indic digits": "١٢",
    "fullwidth digits": "１２",
}


@dataclass(frozen=True)
class QueryIdRoute:
    """A route, the query parameter that carries an id, and its refusal.

    ``status`` is what the route answers to an id it cannot use: a list
    left unfiltered (200), a session not found (404) or a bad value (400).
    ``other_query`` is anything else the route needs in its query.
    """

    label: str
    url_name: str
    parameter: str
    status: int
    url_arguments: tuple[str, ...] = ()
    other_query: dict[str, str] = field(default_factory=dict)


#: Every route that reads an id from its query. ``"session"`` and
#: ``"battle"`` in ``url_arguments`` stand for the test's own.
ROUTES = (
    QueryIdRoute("character list owner", "characters:list", "user", 200),
    QueryIdRoute("owner filter picker", "characters:owner_picker", "user", 200),
    QueryIdRoute("owner filter picker page", "characters:owner_picker", "page", 200),
    QueryIdRoute("attach picker session", "gm:attach_picker", "session", 404),
    QueryIdRoute(
        "session rail active",
        "gm:session_picker",
        "active",
        404,
        url_arguments=("rail",),
    ),
    QueryIdRoute(
        "play session picker character", "gm:play_session_picker", "character", 400
    ),
    QueryIdRoute("chat session", "gm:chat", "session", 404),
    QueryIdRoute("map session", "gm:map", "session", 200),
    QueryIdRoute("fight verdict session", "gm:fight_verdict", "session_id", 404),
    QueryIdRoute("review statuses", "gm:review_statuses", "ids", 200),
    QueryIdRoute(
        "history before", "gm:history_page", "before", 400, url_arguments=("session",)
    ),
    QueryIdRoute(
        "history since", "gm:history_page", "since", 400, url_arguments=("session",)
    ),
    QueryIdRoute(
        "campaign resolved from",
        "gm:campaign_panel",
        "resolved_from",
        400,
        url_arguments=("session",),
    ),
    QueryIdRoute("battle state after", "battle:state", "after", 400, ("battle",)),
)


class AnIdInTheQueryThatIsNoIdIsRefusedTest(BaseTestCase):
    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        self.client = Client(raise_request_exception=False)
        mark_gate_passed(self.client)
        self.login_as(self.dm)
        self.stand_ins = {
            "session": str(GMSession.objects.create(user=self.dm, name="S").pk),
            "battle": str(create_battle(self.dm, name="Probe", count=2, seed=1).pk),
        }

    def test_each_route_refuses_each_value_as_bad_input(self):
        for route in ROUTES:
            arguments = [
                self.stand_ins.get(argument, argument)
                for argument in route.url_arguments
            ]
            path = reverse(route.url_name, args=arguments)
            for label, value in NOT_IDS.items():
                with self.subTest(route.label, value=label):
                    response = self.client.get(
                        path, {**route.other_query, route.parameter: value}
                    )
                    self.assertEqual(response.status_code, route.status)
